"""What oo does differently on Windows than on Linux and macOS, in one place: opening, checking and locking its
private files, and the terminal."""

from __future__ import annotations

import errno
import os
from typing import IO

try:
    import fcntl
except ImportError:  # Windows, which locks files through msvcrt
    fcntl = None

# Flags Windows' os.open doesn't have, which add nothing there.
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)
# Where a person's answers are read: the terminal itself, so a question works when stdin is a pipe (curl | sh). On
# Windows that is the console's input.
TERMINAL = "CONIN$" if os.name == "nt" else "/dev/tty"
WINDOWS = os.name == "nt"
# Whether ssh can share one connection between commands (ControlMaster, over a Unix socket). Windows' OpenSSH can't,
# so there each command opens its own session. Known by the system, not probed: telling needs a live connection.
SSH_MULTIPLEXING = not WINDOWS


def open_terminal(binary: bool = False) -> IO:
    """The terminal, open for reading a person's answers (BINARY for a command that reads them itself, as ssh -t's
    stdin); OSError when there is none (an agent running oo)."""
    return open(TERMINAL, "rb") if binary else open(TERMINAL, encoding="utf-8")


def private(info: os.stat_result, *, mask: int = 0o077, root: bool = False) -> bool:
    """Whether a file oo keeps is the user's own: owned by them (or by root, with ROOT) and with none of MASK's mode
    bits (0 checks only the owner). Always so on Windows, which has no POSIX owners or modes: there a file under the
    user's profile is protected by the profile's ACL."""
    if not hasattr(os, "getuid"):
        return True
    return (info.st_uid == os.getuid() or root and info.st_uid == 0) and not info.st_mode & mask


def is_root() -> bool:
    """Whether oo runs as root, as it does on a VM OpenOrange made for an agent. Never on Windows, which has no POSIX
    users."""
    return hasattr(os, "geteuid") and os.geteuid() == 0


def lock(descriptor: int, *, wait: bool = True) -> None:
    """Hold an exclusive lock on an open file until it is closed. Without WAIT, BlockingIOError when another holds it."""
    if fcntl:
        fcntl.flock(descriptor, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    import msvcrt

    # Windows locks bytes from the file's position, and its first byte stands for the file. A waiting lock gives up
    # after about 10 seconds (EDEADLK), so it is asked again; one that doesn't wait fails at once (EACCES).
    os.lseek(descriptor, 0, os.SEEK_SET)
    while True:
        try:
            msvcrt.locking(descriptor, msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EDEADLK):
                raise
            if not wait:
                raise BlockingIOError(errno.EAGAIN, "Another process holds the lock.") from None
