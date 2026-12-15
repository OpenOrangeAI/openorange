"""Optional native credential stores. Secrets never appear in process argv."""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys

from . import old_names
from .errors import CliError


# Security.framework's answers when this shell reaches no keychain, as an agent tool's (Claude Code, Codex) where
# nobody can answer: errSecInteractionNotAllowed, errSecNotAvailable, and errSecNoDefaultKeychain. A person's Cancel or Deny, or
# a dismissed unlock, stays an error.
UNREACHABLE = (-25308, -25291, -25307)
# errSecItemNotFound: no item under that name, as when another oo removed it. Read as a failure, it sent agents away
# from oo; the caller says how to sign in again.
NOT_FOUND = -25300


def _unavailable() -> CliError:
    return CliError("keychain_unavailable", "The OS keychain cancelled, denied or failed this request.")


def _unreachable() -> CliError:
    return CliError("keychain_unreachable", "No OS keychain can be reached from this shell.")


def _failure(status: int) -> CliError:
    return _unreachable() if status in UNREACHABLE else _unavailable()


class Keychain:
    def __init__(self) -> None:
        self.platform = "macos" if sys.platform == "darwin" else "secret-service"
        if self.platform != "macos" and not shutil.which("secret-tool"):
            raise _unreachable()

    def get(self, origin: str) -> str:
        if self.platform == "macos":
            return _macos("get", origin)
        try:
            value = self._linux(["lookup", "service", "oo-cli", "sunport", origin])
        except CliError:
            value = ""
        # A login an older oo saved stays readable under its old attribute.
        return value or self._linux(["lookup", "service", "oo-cli", old_names.KEYCHAIN_ATTRIBUTE, origin])

    def set(self, origin: str, token: str) -> None:
        if self.platform == "macos":
            _macos("set", origin, token)
        else:
            self._linux(["store", "--label=OpenOrange CLI", "service", "oo-cli", "sunport", origin], token)
            # The new entry is stored, so an older oo's copy goes; one left behind is never read first.
            try:
                self._linux(["clear", "service", "oo-cli", old_names.KEYCHAIN_ATTRIBUTE, origin])
            except CliError:
                pass

    def delete(self, origin: str) -> None:
        if self.platform == "macos":
            _macos("delete", origin)
        else:
            for attribute in ("sunport", old_names.KEYCHAIN_ATTRIBUTE):
                self._linux(["clear", "service", "oo-cli", attribute, origin])

    @staticmethod
    def _linux(arguments: list[str], token: str | None = None) -> str:
        try:
            result = subprocess.run(["secret-tool", *arguments], input=token.encode("utf-8") if token is not None else None,
                                    capture_output=True, timeout=20, check=True)
            return result.stdout.decode("utf-8")
        except OSError:
            raise _unreachable() from None
        except (subprocess.SubprocessError, UnicodeError):
            raise _unavailable() from None


def _macos(operation: str, origin: str, token: str | None = None) -> str:
    """Use Security.framework directly so passwords never enter shell/argv."""
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    pointer = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [pointer, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = pointer
    cf.CFDictionaryCreateMutable.argtypes = [pointer, ctypes.c_long, pointer, pointer]
    cf.CFDictionaryCreateMutable.restype = pointer
    cf.CFDictionarySetValue.argtypes = [pointer, pointer, pointer]
    cf.CFDataCreate.argtypes = [pointer, ctypes.c_char_p, ctypes.c_long]
    cf.CFDataCreate.restype = pointer
    cf.CFDataGetLength.argtypes = [pointer]
    cf.CFDataGetLength.restype = ctypes.c_long
    cf.CFDataGetBytePtr.argtypes = [pointer]
    cf.CFDataGetBytePtr.restype = pointer
    cf.CFRelease.argtypes = [pointer]
    security.SecItemCopyMatching.argtypes = [pointer, ctypes.POINTER(pointer)]
    security.SecItemAdd.argtypes = [pointer, ctypes.POINTER(pointer)]
    security.SecItemUpdate.argtypes = [pointer, pointer]
    security.SecItemDelete.argtypes = [pointer]
    security.SecKeychainCopyDefault.argtypes = [ctypes.POINTER(pointer)]
    security.SecKeychainCopyDefault.restype = ctypes.c_int32
    owned: list[int] = []

    def constant(name: str) -> int:
        return pointer.in_dll(security, name).value

    def string(value: str) -> int:
        result = cf.CFStringCreateWithCString(None, value.encode(), 0x08000100)
        owned.append(result)
        return result

    def dictionary() -> int:
        result = cf.CFDictionaryCreateMutable(None, 0, None, None)
        owned.append(result)
        return result

    def set_value(target: int, key: str, value: int) -> None:
        cf.CFDictionarySetValue(target, constant(key), value)

    try:
        # Item operations can open a modal "Keychain Not Found" dialog without a default.
        default = pointer()
        status = security.SecKeychainCopyDefault(ctypes.byref(default))
        owned.append(default.value)
        if status:
            raise _failure(status)
        query = dictionary()
        set_value(query, "kSecClass", constant("kSecClassGenericPassword"))
        set_value(query, "kSecAttrService", string("oo-cli"))
        set_value(query, "kSecAttrAccount", string(origin))
        if operation == "delete":
            status = security.SecItemDelete(query)
            if status not in (0, NOT_FOUND):
                raise _failure(status)
            return ""
        if operation == "set":
            encoded = (token or "").encode()
            data = cf.CFDataCreate(None, encoded, len(encoded))
            owned.append(data)
            attributes = dictionary()
            set_value(attributes, "kSecValueData", data)
            status = security.SecItemUpdate(query, attributes)
            if status == NOT_FOUND:
                set_value(query, "kSecValueData", data)
                status = security.SecItemAdd(query, None)
            if status:
                raise _failure(status)
            return ""
        set_value(query, "kSecReturnData", pointer.in_dll(cf, "kCFBooleanTrue").value)
        set_value(query, "kSecMatchLimit", constant("kSecMatchLimitOne"))
        result = pointer()
        status = security.SecItemCopyMatching(query, ctypes.byref(result))
        if status == NOT_FOUND:
            raise CliError("keychain_item_missing", "The OS keychain keeps no such item.")
        if status:
            raise _failure(status)
        owned.append(result.value)
        return ctypes.string_at(cf.CFDataGetBytePtr(result), cf.CFDataGetLength(result)).decode("utf-8")
    except (OSError, ValueError, UnicodeError):
        raise _unavailable() from None
    finally:
        for value in reversed(owned):
            if value:
                cf.CFRelease(value)
