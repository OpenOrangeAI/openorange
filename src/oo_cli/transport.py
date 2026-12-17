r"""Bounded stdlib transport for the native ``oo api request`` client.

``oo api request`` is the primary generic backend client: it calls one
existing origin-relative route on a single configured origin with an explicit
method, query, protocol headers and body, and writes JSON, text, binary or
bounded SSE output. The backend API lives under ``/api/``; other origin-relative
routes (for example ``/health``) are transport-reachable too. Transport support
is not authorization; the target route remains responsible for verifying the
principal and granting access. WebSocket upgrades and CONNECT tunnels are not
implemented and report their exact unsupported transport.

Design constraints enforced here (the runtime ``api tool`` envelope does not
receive this surface):

* one origin only; the path is origin-relative, begins with ``/`` and may not
  smuggle an absolute URL, authority form, userinfo, dot segments, encoded
  separators, fragments or credentials;
* ambient proxies are ignored and redirects are never followed;
* the caller supplies an origin-bound individual credential;
* credential, host and hop-by-hop headers are rejected from argv and header
  files; non-credential protocol headers may be supplied inline or from a file;
* detected reflected bearer bytes are not emitted; streaming aborts without
  recalling earlier output, covering literal bytes and normal JSON-escaped forms
  ``\/`` and ``\uXXXX`` (best-effort JSON-string detection; exotic encodings
  are not claimed);
* while the Sunport's API restarts (an update recreates it), a request it never
  answered goes out again for about 30 seconds: on 502 or 504, on the 503 nginx
  or the closing API answers for it, or on a refused or dropped connection.
  Only a read, or a write the API answers once per idempotency key
  (``Request.idempotent``), is sent again; other mutations never are;
* one invocation keeps a connection per origin for its next read, only once a
  response was read to its end; a read whose kept connection the server had
  closed is sent again on a new one, and a mutation always opens a new one;
* output, request-body and streaming limits are explicit, configurable and
  hard-bounded; exceeding a limit is an error, never a silent truncation;
* ``run_buffered`` returns the response bytes to an internal caller instead of
  writing them; it applies the same origin, redirect/proxy, reflection and
  limit rules but never touches stdout or an output file, so the caller can
  validate the payload before anything is published;
* ``--max-time`` is a main-thread POSIX SIGALRM wall-clock deadline covering
  connection, header, body and error-body reads; DNS resolution remains bounded
  only by the system resolver because CPython cannot preempt a blocking
  getaddrinfo without threads or processes;
* binary or control-character output requires an explicit output file;
* existing output files are only replaced with ``--overwrite``.

This module is stdlib-only and is bound to argparse by OO CLI.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
import base64
import codecs
import http.client
import json
import math
import os
import re
import signal
import ssl
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import managed, portable

# HTTP request/response methods, including every method in the backend's
# Fastify registrations. CONNECT requires tunnel semantics, not this transport.
_REQUEST_METHODS = (
    "ACL",
    "BIND",
    "CHECKOUT",
    "COPY",
    "DELETE",
    "GET",
    "HEAD",
    "LINK",
    "LOCK",
    "M-SEARCH",
    "MERGE",
    "MKACTIVITY",
    "MKCALENDAR",
    "MKCOL",
    "MOVE",
    "NOTIFY",
    "OPTIONS",
    "PATCH",
    "POST",
    "PROPFIND",
    "PROPPATCH",
    "PURGE",
    "PUT",
    "QUERY",
    "REBIND",
    "REPORT",
    "SEARCH",
    "SOURCE",
    "SUBSCRIBE",
    "TRACE",
    "UNBIND",
    "UNLINK",
    "UNLOCK",
    "UNSUBSCRIBE",
)

DEFAULT_TIMEOUT_SECONDS = 15
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 300
DEFAULT_MAX_TIME_SECONDS = 300
MIN_MAX_TIME_SECONDS = 1
MAX_MAX_TIME_SECONDS = 3600
DEFAULT_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024 * 1024
DEFAULT_MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_BODY_BYTES = 256 * 1024 * 1024
_HEADER_VALUE_LIMIT = 64 * 1024
_ERROR_BODY_LIMIT = 64 * 1024
# A turn receipt as the Sunport signs it (payload.mac, base64url): anything else is never sent on.
_RECEIPT = re.compile(r"[A-Za-z0-9_-]{1,1600}\.[A-Za-z0-9_-]{1,400}")
_TARGET_LIMIT = 8192
_CHUNK_BYTES = 16 * 1024
_PERCENT_ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
_JSON_ESCAPE = re.compile(rb"\\u([0-9A-Fa-f]{4})|\\/")
_TOKEN_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# Credentials go only as oo sends them: arguments and header files can't set these headers, nor any whose name ends as
# a credential's does. Ordinary protocol IDs such as x-openorange-id or x-request-id stay allowed.
_CREDENTIAL_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "cookie2",
    "set-cookie",
    "www-authenticate",
    "proxy-authenticate",
})
_CREDENTIAL_SUFFIXES = ("-token", "-key", "-secret", "-credential")
_FRAMING_HEADERS = frozenset({
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "proxy-connection",
    "upgrade",
    "te",
    "trailer",
    "expect",
    "via",
})


class RequestFailure(Exception):
    """A deliberately non-sensitive transport error code with safe details."""

    def __init__(self, code: str, *, details: dict[str, Any] | None = None) -> None:
        self.code = code
        self.details = details or {}
        super().__init__(code)


class OriginError(ValueError):
    """A static, non-echoing origin rejection reason."""


class TransportUnsupportedError(ValueError):
    """A transport this client does not implement, named exactly."""

    def __init__(self, transport: str) -> None:
        self.transport = transport
        super().__init__(transport)


@dataclass(frozen=True)
class Request:
    """One native HTTP request bound in ``cli/api.py``."""

    method: str
    path: str
    base_url: str
    token: str | None = None
    credential_header: str | None = None
    queries: Sequence[str] = field(default_factory=tuple)
    headers: Sequence[str] = field(default_factory=tuple)
    json_value: Any = None
    # Bytes oo holds itself, sent as they are, such as a part of a Megabrain upload.
    raw_value: bytes | None = None
    json_source: str | None = None
    body_source: str | None = None
    content_type: str | None = None
    form: Sequence[str] = field(default_factory=tuple)
    files: Sequence[str] = field(default_factory=tuple)
    output_path: str | None = None
    overwrite: bool = False
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_time_seconds: int = DEFAULT_MAX_TIME_SECONDS
    max_response_bytes: int | None = DEFAULT_MAX_RESPONSE_BYTES
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    stream: bool = False
    # The body carries an idempotency key, so the API answers a resend as it
    # answered the first: the request may go out again like a read.
    idempotent: bool = False
    include_turn_receipt: bool = True


# Where Linux distributions and macOS keep their trusted CA bundle, as Go's crypto/x509 looks for it.
SYSTEM_CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",                 # Debian, Ubuntu, Alpine, Arch
    "/etc/pki/tls/certs/ca-bundle.crt",                   # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",                             # openSUSE
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # RHEL, CentOS
    "/etc/ssl/cert.pem",                                  # Alpine, macOS
)


def trust_system_certificates(compiled: bool | None = None) -> None:
    """Let a compiled oo verify HTTPS with this machine's CA bundle.

    The executable carries the OpenSSL of the machine that built it, whose
    default CA location may not exist here. Python and SSL_CERT_FILE or
    SSL_CERT_DIR set by the person keep working as they always did.
    """
    if not (("__compiled__" in globals()) if compiled is None else compiled):
        return
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    import ssl
    defaults = ssl.get_default_verify_paths()
    if (defaults.cafile and os.path.isfile(defaults.cafile)) or (defaults.capath and os.path.isdir(defaults.capath)):
        return
    for bundle in SYSTEM_CA_BUNDLES:
        if os.path.isfile(bundle):
            os.environ["SSL_CERT_FILE"] = bundle
            return


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def build_opener() -> urllib.request.OpenerDirector:
    """Open with redirects never followed and connections reused.

    urllib's own proxy handling stays off: an HTTPS request tunnels through the
    environment's HTTPS_PROXY in ``_open_reused`` instead, and HTTP never uses a proxy.
    """
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirectHandler(), _ReusedHTTPHandler(), _ReusedHTTPSHandler(),
    )


# One invocation reuses its connection to the Sunport, so a job wait's reads
# cost a round trip each instead of a new TCP and TLS handshake. A connection
# is reused only after its response was read to the end, only within this many
# idle seconds, well inside the keep-alive time of nginx and Node, and only for
# a read: a mutation on a connection the server just closed could not be sent
# again safely.
_REUSE_IDLE_SECONDS = 4.0
_READS = frozenset({"GET", "HEAD"})
_idle_connections: dict[tuple[str, str], tuple[http.client.HTTPConnection, float]] = {}
_idle_lock = threading.Lock()


class _ReusedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return _open_reused(http.client.HTTPConnection, req)


class _ReusedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return _open_reused(http.client.HTTPSConnection, req)


def _https_tunnel(host: str) -> tuple[str, dict[str, str]] | None:
    """The HTTPS_PROXY this environment sets for host, as its address and CONNECT headers, or None.

    Sandboxed agents (hosted assistants' computers, CI) often reach the internet only through such a
    proxy. Only a CONNECT tunnel goes through it: TLS still runs end to end with the Sunport and its
    certificate is checked as before, so the proxy sees the host name, never a key. NO_PROXY applies.
    """
    proxy = urllib.request.getproxies_environment().get("https")
    if not proxy or urllib.request.proxy_bypass_environment(host):
        return None
    parsed = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}")
    if parsed.scheme != "http" or not parsed.hostname:
        raise urllib.error.URLError("HTTPS_PROXY must be an http:// proxy address")
    headers = {}
    if parsed.username is not None:
        user = urllib.parse.unquote(parsed.username) + ":" + urllib.parse.unquote(parsed.password or "")
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(user.encode()).decode()
    port = parsed.port or 80
    address = f"[{parsed.hostname}]:{port}" if ":" in parsed.hostname else f"{parsed.hostname}:{port}"
    return address, headers


def _open_reused(
    connection_class: type[http.client.HTTPConnection],
    req: urllib.request.Request,
    *,
    fresh: bool = False,
) -> http.client.HTTPResponse:
    """``AbstractHTTPHandler.do_open`` without ``Connection: close``."""
    key = (req.type, req.host)
    method = req.get_method()
    with _idle_lock:
        idle = None if fresh or method not in _READS else _idle_connections.pop(key, None)
    connection = None
    if idle is not None:
        if time.monotonic() - idle[1] < _REUSE_IDLE_SECONDS:
            connection = idle[0]
            connection.timeout = req.timeout
            if connection.sock is not None:
                connection.sock.settimeout(req.timeout)
        else:
            idle[0].close()
    reused = connection is not None
    if connection is None:
        tunnel = _https_tunnel(req.host) if req.type == "https" else None
        connection = connection_class(tunnel[0] if tunnel else req.host, timeout=req.timeout)
        if tunnel:
            connection.set_tunnel(req.host, headers=tunnel[1])
            _connect_through(connection, tunnel[0], req.host)
    headers = dict(req.unredirected_hdrs)
    headers.update({name: value for name, value in req.headers.items() if name not in headers})
    headers = {name.title(): value for name, value in headers.items()}
    try:
        connection.request(method, req.selector, req.data, headers,
                           encode_chunked=req.has_header("Transfer-encoding"))
        response = connection.getresponse()
    except ConnectionError:
        connection.close()
        # The Sunport closed the idle connection as this read went out.
        if reused:
            return _open_reused(connection_class, req, fresh=True)
        raise
    except BaseException:
        connection.close()
        raise
    response.url = req.get_full_url()
    response.msg = response.reason
    _keep_after_reading(response, connection, key)
    return response


def _connect_through(connection: http.client.HTTPConnection, proxy: str, host: str) -> None:
    """Connect through the HTTPS_PROXY tunnel before the request goes out, so a proxy that fails is told apart from
    the Sunport: nothing was sent then. The proxy is named by its address alone, never with its credentials."""
    try:
        connection.connect()
    except (OSError, http.client.HTTPException, _WallClockDeadline) as exc:
        answered = re.match(r"Tunnel connection failed: (\d{3})", str(exc))
        # Past a tunnel the proxy opened (Python 3.12 keeps its answer), it was the Sunport's side that failed.
        tunneled = getattr(connection, "get_proxy_response_headers", lambda: None)() is not None
        connection.close()
        if isinstance(exc, ssl.SSLError) or (tunneled and not answered):
            raise
        if answered:
            message = f"The proxy {proxy} (HTTPS_PROXY) refused to connect to {host}: it answered {answered.group(1)}."
        elif isinstance(exc, (TimeoutError, _WallClockDeadline)):
            message = f"Connecting to {host} through the proxy {proxy} (HTTPS_PROXY) timed out."
        else:
            message = f"Connecting to {host} through the proxy {proxy} (HTTPS_PROXY) failed: the connection was refused or dropped."
        failure = RequestFailure("api_proxy_failed", details={"proxy": proxy, "message": f"{message} {host} was not "
                                 "reached: check the proxy, or let NO_PROXY bypass it for this host."})
        # As for a connection to the Sunport (_connection_failed): a refused or dropped one may go out again.
        failure.unanswered = isinstance(exc, ConnectionError)  # type: ignore[attr-defined]
        raise failure from None


def _keep_after_reading(
    response: http.client.HTTPResponse,
    connection: http.client.HTTPConnection,
    key: tuple[str, str],
) -> None:
    close = response.close

    def close_and_keep() -> None:
        # Once: a later close, or the collector's, must not return a
        # connection another request has taken since.
        response.close = close  # type: ignore[method-assign]
        # http.client lets go of a response read to its end. One closed before
        # that, or after a timeout or an interrupt, leaves bytes unread on the
        # connection, so the connection goes with it.
        read = response.fp is None
        close()
        if not read or response.will_close:
            connection.close()
            return
        with _idle_lock:
            replaced = _idle_connections.get(key)
            _idle_connections[key] = (connection, time.monotonic())
        if replaced is not None and replaced[0] is not connection:
            replaced[0].close()

    response.close = close_and_keep  # type: ignore[method-assign]


class _WallClockDeadline(Exception):
    """Raised from the SIGALRM handler at the total request deadline."""


def _raise_wall_clock_deadline(signum: int, frame: Any) -> None:
    raise _WallClockDeadline()


@contextmanager
def _wall_clock_deadline(seconds: float) -> Iterator[None]:
    """Hard main-thread POSIX wall-clock bound for the enclosed network work.

    SIGALRM interrupts blocking connection, status/header, body and error-body
    reads. The caller's previous SIGALRM handler and timer are restored on exit
    (a pre-existing timer is re-armed with its remaining time). Where SIGALRM
    is unavailable or this is not the main thread, the cooperative per-read
    bounds in ``_arm_read_deadline`` still apply.
    """
    if not hasattr(signal, "setitimer"):
        yield
        return
    try:
        previous_handler = signal.getsignal(signal.SIGALRM)
        previous_timer = signal.getitimer(signal.ITIMER_REAL)
        signal.signal(signal.SIGALRM, _raise_wall_clock_deadline)
    except (AttributeError, OSError, ValueError):
        yield
        return
    started = time.monotonic()
    try:
        signal.setitimer(signal.ITIMER_REAL, max(0.001, seconds))
        yield
    finally:
        try:
            # Ignore any pending alarm while cancelling, then restore exactly.
            signal.signal(signal.SIGALRM, signal.SIG_IGN)
            signal.setitimer(signal.ITIMER_REAL, 0.0)
        finally:
            signal.signal(signal.SIGALRM, previous_handler)
            if previous_timer[0] > 0:
                remaining = previous_timer[0] - (time.monotonic() - started)
                if remaining > 0:
                    try:
                        signal.setitimer(signal.ITIMER_REAL, remaining, previous_timer[1])
                    except OSError:
                        pass


def normalize_origin(value: str) -> str:
    """Validate one HTTP(S) origin, raising non-echoing origin errors."""
    if not value or any(ord(character) < 0x21 or ord(character) > 0x7E for character in value):
        raise OriginError("origin_not_printable_ascii")
    if "?" in value or "#" in value or "\\" in value:
        raise OriginError("origin_contains_delimiter")
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError as exc:
        raise OriginError("origin_not_parsable") from exc
    if parsed.scheme in {"ws", "wss"}:
        raise TransportUnsupportedError("websocket")
    if parsed.scheme not in {"http", "https"}:
        raise OriginError("origin_scheme_not_http")
    if (
        not parsed.netloc
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or "%" in parsed.netloc
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
    ):
        raise OriginError("origin_must_be_a_root_origin")
    if parsed.scheme == "http" and not _is_loopback(hostname):
        raise OriginError("plain_http_requires_loopback")
    return f"{parsed.scheme}://{parsed.netloc}"


def _is_loopback(hostname: str) -> bool:
    import ipaddress

    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def decode_json(raw: bytes) -> Any:
    """Decode JSON while rejecting non-finite numbers."""

    def reject_constant(_value: str) -> None:
        raise ValueError("non-finite JSON number")

    def finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("non-finite JSON number")
        return parsed

    return json.loads(raw.decode("utf-8"), parse_constant=reject_constant, parse_float=finite_float)


def http_error_code(status: int) -> str:
    """Map a real HTTP status to a stable non-sensitive CLI code."""
    known = {
        400: "api_bad_request",
        401: "api_unauthorized",
        403: "api_forbidden",
        404: "api_not_found",
        409: "api_conflict",
        413: "api_request_too_large",
        422: "api_validation_failed",
        429: "api_rate_limited",
    }
    if status in known:
        return known[status]
    if 500 <= status < 600:
        return "api_server_error"
    return "api_http_error"


def contains_secret(raw: bytes, token: str | None) -> bool:
    r"""Detect the delegated bearer literally or as usual JSON string escapes.

    Covers ``\/`` and ``\\uXXXX`` (either hex case), including mixed forms.
    This is a bounded detection heuristic, not a full JSON parser; exotic or
    non-JSON encodings are deliberately not claimed. Fail-closed false
    positives are acceptable for a credential-reflection guard.
    """
    if token is None or not token:
        return False
    encoded = token.encode("utf-8")
    return encoded in raw or encoded in _json_unescape_ascii(raw)


def _json_unescape_ascii(raw: bytes) -> bytes:
    r"""Replace JSON ``\uXXXX``/``\/`` escapes so an escaped bearer matches.

    Only ASCII code points can form part of the bearer (the credential loader
    validates the bearer pattern); other escapes become a NUL placeholder that
    cannot match.
    """

    def replace(match: Any) -> bytes:
        hexadecimal = match.group(1)
        if hexadecimal is None:
            return b"/"
        value = int(hexadecimal, 16)
        return bytes([value]) if 0x20 <= value <= 0x7E else b"\x00"

    return _JSON_ESCAPE.sub(replace, raw)


def run_request(request: Request) -> int:
    """Perform one bounded native request and return the CLI exit status."""
    method, url, headers, body = _bind_request(request)
    output = _OutputTarget(request.output_path, request.overwrite)
    committed = False
    try:
        _perform(request, method, url, headers, body, output)
        output.commit()
        committed = True
    finally:
        if not committed:
            output.abort()
    return 0


def run_buffered(request: Request) -> bytes:
    """Perform one bounded request and return the response body unread.

    The caller owns every display decision and must validate the returned bytes
    before publishing them. Origin, redirect/proxy, body, response-limit and
    reflected-bearer rules are identical to :func:`run_request`; nothing is
    written to stdout or to ``output_path`` (the field is ignored).
    """
    return run_buffered_notice(request)[0]


def run_buffered_notice(request: Request) -> tuple[bytes, str | None]:
    """:func:`run_buffered`, with the response's OpenOrange-Notice header: what the Sunport says beside the body, such
    as that nothing wakes the agent a message went to, each line percent-encoded since a name may be in any script, and
    several as a comma-separated list. Its lines, one to a line; None without one; control characters are dropped."""
    method, url, headers, body = _bind_request(request)
    sink = _BufferSink()
    _perform(request, method, url, headers, body, sink)
    lines = ("".join(ch for ch in urllib.parse.unquote(part) if ch.isprintable()).strip()
             for part in (sink.notice or "").split(","))
    notice = "\n".join(line for line in lines if line)
    return sink.payload, notice or None


def run_streamed(request: Request, write: Callable[[bytes], None]) -> None:
    """Perform one bounded request and hand its body to ``write`` chunk by chunk as it arrives, under
    :func:`run_buffered`'s rules, so a body too large to hold (a compiled oo) never sits in memory whole: it is read
    as a stream, as --stream reads one, whatever its type."""
    request = replace(request, stream=True)
    method, url, headers, body = _bind_request(request)
    _perform(request, method, url, headers, body, _CallbackSink(write))


def _bind_request(request: Request) -> tuple[str, str, dict[str, str], bytes | None]:
    """Validate a request and bind it to one origin-relative target URL."""
    method = _normalize_method(request.method)
    target = _validate_target(request.path, request.queries)
    _validate_limits(request)
    origin = _request_origin(request.base_url)
    headers = _build_headers(request)
    if request.json_value is not None or request.raw_value is not None:
        if (request.json_value is not None and request.raw_value is not None) or request.json_source or request.body_source \
                or request.form or request.files:
            raise RequestFailure("api_body_conflict")
        if request.raw_value is not None:
            body, content_type = request.raw_value, "application/octet-stream"
        else:
            body = json.dumps(request.json_value, allow_nan=False, separators=(",", ":")).encode("utf-8")
            content_type = "application/json"
        if len(body) > request.max_body_bytes:
            raise RequestFailure("api_body_too_large")
    else:
        body, content_type = _read_body(request)
    if content_type is not None:
        headers["Content-Type"] = content_type
    return method, origin + target, headers, body


class _ResponseSink(Protocol):
    """Minimal write interface shared by the stdout/file and in-memory paths."""

    is_stdout: bool

    def write(self, data: bytes) -> None: ...


class _BufferSink:
    """In-memory response sink for :func:`run_buffered`; never displays bytes."""

    is_stdout = False

    def __init__(self) -> None:
        self._chunks: list[bytes] = []
        self.notice: str | None = None

    @property
    def payload(self) -> bytes:
        return b"".join(self._chunks)

    def take_headers(self, headers: Any) -> None:
        self.notice = headers.get("OpenOrange-Notice")

    def write(self, data: bytes) -> None:
        self._chunks.append(data)


class _CallbackSink:
    """Response sink for :func:`run_streamed`: each chunk goes to the caller; never displays bytes."""

    is_stdout = False

    def __init__(self, write: Callable[[bytes], None]) -> None:
        self.write = write


def _normalize_method(method: str) -> str:
    if method == "CONNECT":
        raise RequestFailure("api_transport_unsupported", details={"transport": "connect"})
    if method not in _REQUEST_METHODS:
        raise RequestFailure("api_method_invalid", details={"supported": list(_REQUEST_METHODS)})
    return method


def _request_origin(value: str) -> str:
    try:
        return normalize_origin(value)
    except TransportUnsupportedError as exc:
        raise RequestFailure("api_transport_unsupported", details={"transport": exc.transport}) from exc
    except OriginError as exc:
        raise RequestFailure("api_base_url_invalid", details={"reason": str(exc)}) from exc


def _validate_limits(request: Request) -> None:
    _require_limit(request.timeout_seconds, option="--timeout", minimum=MIN_TIMEOUT_SECONDS, maximum=MAX_TIMEOUT_SECONDS)
    _require_limit(request.max_time_seconds, option="--max-time", minimum=MIN_MAX_TIME_SECONDS, maximum=MAX_MAX_TIME_SECONDS)
    if not (request.max_response_bytes is None and request.stream and request.output_path is not None):
        _require_limit(request.max_response_bytes, option="--max-bytes", minimum=1, maximum=MAX_RESPONSE_BYTES)
    _require_limit(request.max_body_bytes, option="--max-body", minimum=1, maximum=MAX_BODY_BYTES)


def _require_limit(value: Any, *, option: str, minimum: int, maximum: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum or value > maximum:
        raise RequestFailure(
            "api_limit_invalid",
            details={"option": option, "minimum": minimum, "maximum": maximum},
        )


def _validate_target(path: str, queries: Sequence[str]) -> str:
    if not isinstance(path, str) or not path:
        raise RequestFailure("api_path_invalid")
    if "?" in path:
        path_part, _, query_part = path.partition("?")
    else:
        path_part, query_part = path, ""
    _validate_path_part(path_part)
    _validate_query_part(query_part)
    combined = [part for part in (query_part, *(_encode_query_pair(item) for item in queries)) if part]
    target = path_part + ("?" + "&".join(combined) if combined else "")
    if len(target.encode("utf-8")) > _TARGET_LIMIT:
        raise RequestFailure("api_path_invalid")
    return target


def _validate_path_part(path: str) -> None:
    # Origin-relative only: the backend API lives under /api/, but /health and
    # any other existing route on the same origin is transport-reachable. The
    # path can never change the configured origin because an authority form
    # (//host), scheme, userinfo or fragment is rejected below.
    if not path.startswith("/") or path.startswith("//"):
        raise RequestFailure("api_path_invalid")
    if any(ord(character) < 0x21 or ord(character) > 0x7E for character in path):
        raise RequestFailure("api_path_invalid")
    if "#" in path or "\\" in path or "//" in path:
        raise RequestFailure("api_path_invalid")
    decoded = _decode_percent(path, "api_path_invalid")
    if not decoded.startswith("/") or decoded.startswith("//") or "\\" in decoded or "#" in decoded or "?" in decoded or "//" in decoded:
        raise RequestFailure("api_path_invalid")
    if _contains_control(decoded):
        raise RequestFailure("api_path_invalid")
    if any(segment in {".", ".."} for segment in decoded.split("/")):
        raise RequestFailure("api_path_invalid")


def _validate_query_part(query: str) -> None:
    if not query:
        return
    if any(ord(character) < 0x21 or ord(character) > 0x7E for character in query):
        raise RequestFailure("api_query_invalid")
    if "#" in query or "\\" in query:
        raise RequestFailure("api_query_invalid")
    decoded = _decode_percent(query, "api_query_invalid")
    if _contains_control(decoded) or "\\" in decoded:
        raise RequestFailure("api_query_invalid")


def _contains_control(value: str) -> bool:
    return any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)


def _decode_percent(value: str, code: str) -> str:
    """Fully decode percent escapes so encoded separators cannot hide."""
    decoded_any = False
    current = value
    for _ in range(6):
        if _PERCENT_ESCAPE.search(current) is None:
            if not decoded_any and "%" in current:
                raise RequestFailure(code)
            return current
        try:
            current = urllib.parse.unquote(current, errors="strict")
        except UnicodeDecodeError as exc:
            raise RequestFailure(code) from exc
        decoded_any = True
    raise RequestFailure(code)


def _encode_query_pair(item: str) -> str:
    if not isinstance(item, str) or "=" not in item:
        raise RequestFailure("api_query_invalid")
    name, value = item.split("=", 1)
    if not name:
        raise RequestFailure("api_query_invalid")
    if _contains_control(name) or _contains_control(value):
        raise RequestFailure("api_query_invalid")
    return urllib.parse.urlencode([(name, value)], quote_via=urllib.parse.quote)


# The runtime gives a chat turn's commands the receipt the Sunport signed for that turn. Sent with each
# call to the Sunport, it lets the API tell who asked Clem, so Clem may act for them.
TURN_RECEIPT_ENV = "OPENORANGE_JOB_CONVERSATION_RECEIPT"
TURN_RECEIPT_HEADER = "X-OpenOrange-Conversation-Receipt"


def _build_headers(request: Request) -> dict[str, str]:
    headers = {"Accept": "*/*", "User-Agent": "oo-cli"}
    if request.token is not None:
        if request.credential_header is None:
            headers["Authorization"] = f"Bearer {request.token}"
        else:
            headers[request.credential_header] = request.token
        # Only with a credential the runtime gave, which is bound to its Sunport (credentials.py).
        receipt = os.environ.get(TURN_RECEIPT_ENV, "")
        if request.include_turn_receipt and receipt and managed.supplied() and _RECEIPT.fullmatch(receipt):
            headers[TURN_RECEIPT_HEADER] = receipt
    for item in request.headers:
        name, value = _parse_header(item)
        headers[name] = value
    return headers


def _parse_header(item: str) -> tuple[str, str]:
    if not isinstance(item, str) or not item:
        raise RequestFailure("api_header_invalid")
    separators = [index for index in (item.find(":"), item.find("=")) if index >= 0]
    if not separators:
        raise RequestFailure("api_header_invalid")
    index = min(separators)
    name = item[:index].strip()
    value = item[index + 1:].strip()
    if not name or _TOKEN_NAME.fullmatch(name) is None:
        raise RequestFailure("api_header_invalid")
    if value.startswith("@") and len(value) > 1:
        value = _read_header_value(value[1:])
    if any(character != "\t" and (ord(character) < 0x20 or ord(character) > 0x7E) for character in value):
        raise RequestFailure("api_header_invalid")
    lowered = name.lower()
    if lowered == "upgrade" and value.lower().startswith("websocket"):
        raise RequestFailure("api_transport_unsupported", details={"transport": "websocket"})
    if lowered == "content-type":
        raise RequestFailure(
            "api_header_denied",
            details={"header": lowered, "reason": "use_content_type_option"},
        )
    if lowered in _CREDENTIAL_HEADERS or lowered.endswith(_CREDENTIAL_SUFFIXES):
        raise RequestFailure(
            "api_header_denied",
            details={"header": lowered, "reason": "credential_header_auth_deferred"},
        )
    if lowered in _FRAMING_HEADERS:
        raise RequestFailure(
            "api_header_denied",
            details={"header": lowered, "reason": "framing_or_host_header"},
        )
    return name, value


def _read_header_value(path: str) -> str:
    try:
        with open(path, "rb") as header_file:
            raw = header_file.read(_HEADER_VALUE_LIMIT + 1)
    except OSError as exc:
        raise RequestFailure("api_header_unreadable") from exc
    if len(raw) > _HEADER_VALUE_LIMIT:
        raise RequestFailure("api_header_too_large", details={"limit": _HEADER_VALUE_LIMIT})
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RequestFailure("api_header_invalid") from exc
    return value.rstrip("\n").rstrip("\r")


def _read_body(request: Request) -> tuple[bytes | None, str | None]:
    multipart = bool(request.form) or bool(request.files)
    active = sum((request.json_source is not None, request.body_source is not None, multipart))
    if active > 1:
        raise RequestFailure("api_body_conflict")
    if request.content_type is not None:
        _validate_content_type(request.content_type)
        if request.json_source is not None or multipart:
            raise RequestFailure("api_content_type_conflict")
        if request.body_source is None:
            raise RequestFailure("api_content_type_unexpected")
    if request.json_source is not None:
        raw = _read_source(request.json_source, request.max_body_bytes)
        try:
            decode_json(raw)
        except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
            raise RequestFailure("api_body_invalid") from exc
        return raw, "application/json"
    if request.body_source is not None:
        raw = _read_source(request.body_source, request.max_body_bytes)
        return raw, request.content_type or "application/octet-stream"
    if multipart:
        return _build_multipart(request.form, request.files, request.max_body_bytes)
    return None, None


def read_json(source: str, limit: int = DEFAULT_MAX_BODY_BYTES) -> Any:
    """The JSON body a --json @FILE or @- names, as a request would send it."""
    try:
        return decode_json(_read_source(source, limit))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise RequestFailure("api_body_invalid") from exc


def _validate_content_type(value: str) -> None:
    if not value or any(ord(character) < 0x20 or ord(character) > 0x7E for character in value):
        raise RequestFailure("api_content_type_invalid")


def _read_source(source: str, limit: int) -> bytes:
    if not isinstance(source, str) or not source.startswith("@") or len(source) == 1:
        raise RequestFailure("api_body_source_invalid")
    if source == "@-":
        try:
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            raw = stream.read(limit + 1)
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise RequestFailure("api_body_unreadable") from exc
    else:
        try:
            with open(source[1:], "rb") as payload:
                raw = payload.read(limit + 1)
        except OSError as exc:
            raise RequestFailure("api_body_unreadable") from exc
    if len(raw) > limit:
        raise RequestFailure("api_body_too_large", details={"limit": limit})
    return raw


def _build_multipart(form: Sequence[str], files: Sequence[str], limit: int) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    pieces: list[bytes] = []
    size = 0
    for item in form:
        if "=" not in item:
            raise RequestFailure("api_form_invalid")
        name, value = item.split("=", 1)
        _validate_part_name(name, "api_form_invalid")
        piece = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
        ).encode("utf-8") + value.encode("utf-8") + b"\r\n"
        size += len(piece)
        if size > limit:
            raise RequestFailure("api_body_too_large", details={"limit": limit})
        pieces.append(piece)
    for item in files:
        if "=" not in item:
            raise RequestFailure("api_file_invalid")
        name, source = item.split("=", 1)
        _validate_part_name(name, "api_file_invalid")
        if not source.startswith("@") or len(source) == 1:
            raise RequestFailure("api_file_invalid")
        data, filename = _read_file_part(source[1:], remaining=limit - size, total=limit)
        piece = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + data + b"\r\n"
        size += len(piece)
        if size > limit:
            raise RequestFailure("api_body_too_large", details={"limit": limit})
        pieces.append(piece)
    pieces.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(pieces), f"multipart/form-data; boundary={boundary}"


def _validate_part_name(name: str, code: str) -> None:
    if not name or any(ord(character) < 0x20 or ord(character) > 0x7E or character in {'"', "\\"} for character in name):
        raise RequestFailure(code)


def _read_file_part(source: str, *, remaining: int, total: int) -> tuple[bytes, str]:
    if remaining < 0:
        raise RequestFailure("api_body_too_large", details={"limit": total})
    if source == "-":
        try:
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            data = stream.read(remaining + 1)
            if isinstance(data, str):
                data = data.encode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise RequestFailure("api_file_unreadable") from exc
        filename = "stdin"
    else:
        try:
            with open(source, "rb") as source_file:
                data = source_file.read(remaining + 1)
        except OSError as exc:
            raise RequestFailure("api_file_unreadable") from exc
        filename = _sanitize_filename(source)
    if len(data) > remaining:
        raise RequestFailure("api_body_too_large", details={"limit": total})
    return data, filename


def _sanitize_filename(source: str) -> str:
    basename = os.path.basename(source.replace("\\", "/"))
    cleaned = "".join(
        character if 0x20 <= ord(character) <= 0x7E and character not in {'"', "\\"} else "_"
        for character in basename
    )
    return cleaned or "upload"


def _perform(
    request: Request,
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    output: _ResponseSink,
) -> None:
    deadline = time.monotonic() + request.max_time_seconds
    resend_until = min(deadline, time.monotonic() + _RESEND_SECONDS)
    waits = iter(_RESEND_WAITS)
    try:
        with _wall_clock_deadline(float(request.max_time_seconds)):
            while True:
                try:
                    _perform_request(request, method, url, headers, body, output, deadline)
                    _heard(request, 200)
                    return
                except RequestFailure as failure:
                    if isinstance(failure.details.get("status"), int):
                        _heard(request, failure.details["status"])
                    wait = next(waits, _RESEND_WAITS[-1])
                    if not _may_resend(failure, request, method) or time.monotonic() + wait > resend_until:
                        raise
                    time.sleep(wait)
    except _WallClockDeadline as exc:
        raise RequestFailure("api_request_timeout") from exc


# Hears the HTTP status of each answer to a request that carried a credential: credentials sets it to settle a login it
# saved unverified by the first answer to it.
answered: Callable[[str, int], None] | None = None


def _heard(request: Request, status: int) -> None:
    if answered is not None and request.token:
        answered(request.token, status)


# While an update recreates the Sunport's API, nginx answers for it with a 503
# that names it, an older nginx or an
# edge with a bare 502, the API with 503 while it closes, and a call on the host
# finds nothing listening. A request it never answered goes out again for this long.
_RESEND_SECONDS = 30.0
_RESEND_WAITS = (1.0, 2.0, 3.0, 5.0)
_RESTARTING_CODES = frozenset({"updating", "sunport_unavailable", "Service Unavailable"})


def _may_resend(failure: RequestFailure, request: Request, method: str) -> bool:
    """A read, or a keyed write, that the restarting API never answered."""
    if method not in _READS and not request.idempotent:
        return False
    if failure.code in {"api_connection_failed", "api_proxy_failed"}:
        return getattr(failure, "unanswered", False)
    return restarting(failure)


def restarting(failure: RequestFailure) -> bool:
    """A 502, 503 or 504 from nginx or an edge, not from the API.

    A bare 502 is an older nginx's or an edge's. A 502, 503 or 504 the API gives
    itself names its cause (runtime_unavailable): that is its answer, and stays an error.
    """
    body = failure.details.get("body")
    return (failure.details.get("status") in (502, 503, 504)
            and (not isinstance(body, dict) or body.get("error") in _RESTARTING_CODES))


def _perform_request(
    request: Request,
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    output: _ResponseSink,
    deadline: float,
) -> None:
    http_request = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = build_opener()
    try:
        response = opener.open(http_request, timeout=_deadline_timeout(request, deadline))
    except urllib.error.HTTPError as exc:
        _raise_http_error(exc, request, deadline)
        return
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise RequestFailure("api_request_timeout") from exc
        raise _connection_failed(exc.reason) from exc
    except TimeoutError as exc:
        raise RequestFailure("api_request_timeout") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise _connection_failed(exc) from exc
    try:
        with response:
            _consume_response(response, request, deadline, output)
    except RequestFailure:
        raise
    except TimeoutError as exc:
        raise RequestFailure("api_request_timeout") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise RequestFailure("api_connection_failed") from exc


def _connection_failed(cause: object) -> RequestFailure:
    """No answer came: nothing listened, or the server closed the connection first."""
    failure = RequestFailure("api_connection_failed")
    # Not a detail: details are shown, and this only steers _may_resend.
    failure.unanswered = isinstance(cause, ConnectionError)  # type: ignore[attr-defined]
    return failure


def _deadline_timeout(request: Request, deadline: float) -> float:
    """Remaining total time, never longer than the per-socket timeout."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RequestFailure("api_request_timeout")
    return min(float(request.timeout_seconds), remaining)


def _response_socket(response: Any) -> Any:
    try:
        socket_object = response.fp.raw._sock
    except AttributeError:
        return None
    return socket_object if hasattr(socket_object, "settimeout") else None


def _arm_read_deadline(response: Any, request: Request, deadline: float) -> None:
    """Bind the next blocking read to the remaining total deadline."""
    timeout = _deadline_timeout(request, deadline)
    socket_object = _response_socket(response)
    if socket_object is not None:
        try:
            socket_object.settimeout(timeout)
        except OSError:
            pass


def _redirect_origin(location: str | None, base: str) -> str | None:
    """The origin a redirect's Location names, resolved against the request's URL, or None."""
    if not location:
        return None
    try:
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(base, location))
        return normalize_origin(f"{parts.scheme}://{parts.netloc}")
    except ValueError:
        return None


def _raise_http_error(exc: urllib.error.HTTPError, request: Request, deadline: float) -> None:
    status = int(exc.code)
    if status == 304:
        exc.close()
        return
    if 300 <= status < 400:
        # Where it points, as an origin only (a path or query may carry a secret): a renamed Sunport's old address
        # redirects to its new one.
        moved = _redirect_origin(exc.headers.get("Location") if exc.headers else None, exc.geturl() or "")
        exc.close()
        raise RequestFailure("api_redirect_denied", details={"status": status, **({"location": moved} if moved else {})})
    try:
        raw = _read_error_body(exc, request, deadline)
    finally:
        exc.close()
    details: dict[str, Any] = {"status": status}
    if 0 < len(raw) <= _ERROR_BODY_LIMIT:
        if contains_secret(raw, request.token):
            raise RequestFailure("api_secret_output_rejected")
        body = _safe_error_body(raw)
        if body is not None:
            details["body"] = body
    raise RequestFailure(http_error_code(status), details=details)


def _read_error_body(exc: urllib.error.HTTPError, request: Request, deadline: float) -> bytes:
    """Read an optional error body without letting a trickle outlive the deadline."""
    collected = bytearray()
    while len(collected) <= _ERROR_BODY_LIMIT:
        _arm_read_deadline(exc, request, deadline)
        limit = min(_CHUNK_BYTES, _ERROR_BODY_LIMIT + 1 - len(collected))
        reader = getattr(exc, "read1", None)
        try:
            chunk = reader(limit) if callable(reader) else exc.read(limit)
        except TimeoutError as timeout_exc:
            raise RequestFailure("api_request_timeout") from timeout_exc
        except (OSError, ValueError, http.client.HTTPException):
            break
        if time.monotonic() > deadline:
            raise RequestFailure("api_request_timeout")
        if not chunk:
            break
        collected.extend(chunk)
    return bytes(collected)


def _safe_error_body(raw: bytes) -> Any:
    """Return the real validation body when it is non-secret and displayable."""
    try:
        return decode_json(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        pass
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(
        character != "\t" and (ord(character) < 0x20 or ord(character) == 0x7F or 0x80 <= ord(character) <= 0x9F)
        for character in text
    ):
        return None
    return text


def _consume_response(
    response: Any,
    request: Request,
    deadline: float,
    output: _ResponseSink,
) -> None:
    declared = response.headers.get("Content-Length")
    if declared is not None and request.method != "HEAD":
        try:
            length = int(declared)
        except ValueError:
            length = None
        if length is not None and request.max_response_bytes is not None and length > request.max_response_bytes:
            raise RequestFailure("api_response_too_large", details={"limit": request.max_response_bytes})
    take_headers = getattr(output, "take_headers", None)
    if take_headers is not None:
        take_headers(response.headers)
    content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
    stream = request.stream or content_type == "text/event-stream"
    if stream:
        _emit_stream(response, request, deadline, output)
    else:
        _emit_buffered(response, request, deadline, output)


def _read_chunk(response: Any, request: Request, deadline: float, total: int) -> bytes:
    _arm_read_deadline(response, request, deadline)
    # ``read1`` returns whatever the socket already has instead of blocking for
    # a full chunk, which is what keeps SSE frames live.
    reader = getattr(response, "read1", None)
    chunk = reader(_CHUNK_BYTES) if callable(reader) else response.read(_CHUNK_BYTES)
    if time.monotonic() > deadline:
        raise RequestFailure("api_request_timeout")
    if not chunk:
        # Where a body stops before its Content-Length, a sized read returns nothing instead of raising IncompleteRead
        # as a chunked one does. ``length`` is what http.client still expects: None for a chunked or undeclared body.
        if getattr(response, "length", None):
            raise RequestFailure("api_connection_failed")
        return b""
    if request.max_response_bytes is not None and total + len(chunk) > request.max_response_bytes:
        raise RequestFailure("api_response_too_large", details={"limit": request.max_response_bytes})
    return chunk


def _emit_buffered(response: Any, request: Request, deadline: float, output: _ResponseSink) -> None:
    collected = bytearray()
    while True:
        chunk = _read_chunk(response, request, deadline, len(collected))
        if not chunk:
            break
        collected.extend(chunk)
    raw = bytes(collected)
    if contains_secret(raw, request.token):
        raise RequestFailure("api_secret_output_rejected")
    _raise_if_waiting_for_approval(response, raw)
    if output.is_stdout:
        _validate_display_text(raw)
    output.write(raw)


def _raise_if_waiting_for_approval(response: Any, raw: bytes) -> None:
    """A change Clem asked for that waits for a person's one click (202 approvalRequired)."""
    if getattr(response, "status", None) != 202 or len(raw) > _ERROR_BODY_LIMIT:
        return
    try:
        body = decode_json(raw)
    except (ValueError, UnicodeError):
        return
    if isinstance(body, dict) and body.get("approvalRequired") is True:
        raise RequestFailure("approval_required", details={
            "status": 202, "message": body.get("message"), "approval": body.get("approval"), "url": body.get("url"),
            **({"link": body["link"]} if isinstance(body.get("link"), str) else {})})
    if isinstance(body, dict) and body.get("checking") is True:
        raise RequestFailure("request_checking", details={"status": 202, **{
            key: body.get(key) for key in ("checking", "requestId", "statusUrl", "message", "followUp")}})


def _emit_stream(response: Any, request: Request, deadline: float, output: _ResponseSink) -> None:
    token_bytes = request.token.encode("utf-8") if request.token else None
    # Hold back the longest normal JSON-escaped form (every character written
    # as ``\uXXXX``) so an escaped bearer cannot cross a chunk boundary before
    # it is checked.
    keep = 6 * len(token_bytes) - 1 if token_bytes else 0
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict") if output.is_stdout else None
    pending = b""
    total = 0
    while True:
        chunk = _read_chunk(response, request, deadline, total)
        if not chunk:
            break
        total += len(chunk)
        data = pending + chunk
        if request.token is not None and contains_secret(data, request.token):
            raise RequestFailure("api_secret_output_rejected")
        if keep:
            # A bearer, as it is or JSON-escaped, holds no line break (credentials.TOKEN_PATTERN), so none
            # crosses the last one in what was just checked: everything up to it goes out now, as a server-sent
            # event ends there, and only the rest of that line waits for the next chunk.
            cut = max(len(data) - keep, data.rfind(b"\n") + 1)
            emit, pending = data[:cut], data[cut:]
        else:
            emit = data
            pending = b""
        if emit and decoder is not None:
            try:
                text = decoder.decode(emit, final=False)
            except UnicodeDecodeError as exc:
                raise RequestFailure("api_response_binary_requires_output") from exc
            _reject_controls(text)
        if emit:
            output.write(emit)
    if decoder is not None:
        try:
            tail = decoder.decode(pending, final=True)
        except UnicodeDecodeError as exc:
            raise RequestFailure("api_response_binary_requires_output") from exc
        _reject_controls(tail)
    if request.token is not None and contains_secret(pending, request.token):
        raise RequestFailure("api_secret_output_rejected")
    if pending:
        output.write(pending)


def _validate_display_text(raw: bytes) -> None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RequestFailure("api_response_binary_requires_output") from exc
    _reject_controls(text)


def _reject_controls(text: str) -> None:
    for character in text:
        code = ord(character)
        if code in (0x09, 0x0A, 0x0D):
            continue
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            raise RequestFailure("api_response_binary_requires_output")


class _OutputTarget:
    """Stdout or an explicit-file writer with atomic, non-clobbering commit."""

    def __init__(self, path: str | None, overwrite: bool) -> None:
        self._path = path
        self._overwrite = overwrite
        self.is_stdout = path is None
        self._temp_path: str | None = None
        self._handle: Any = None
        if path is None:
            return
        if not isinstance(path, str) or not path or path == "-":
            raise RequestFailure("api_output_invalid")
        self._preflight(path, overwrite)
        directory = os.path.dirname(os.path.abspath(path)) or "."
        try:
            descriptor, temp_path = tempfile.mkstemp(prefix=".oo-cli-", dir=directory)
        except OSError as exc:
            raise RequestFailure("api_output_unwritable") from exc
        try:
            if hasattr(os, "fchmod"):  # Unavailable on Windows before Python 3.13.
                os.fchmod(descriptor, 0o600)
        except OSError as exc:
            os.close(descriptor)
            os.unlink(temp_path)
            raise RequestFailure("api_output_unwritable") from exc
        self._temp_path = temp_path
        self._handle = os.fdopen(descriptor, "wb")

    @staticmethod
    def _preflight(path: str, overwrite: bool) -> None:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise RequestFailure("api_output_unwritable") from exc
        if stat.S_ISLNK(info.st_mode):
            raise RequestFailure("api_output_insecure")
        if not stat.S_ISREG(info.st_mode):
            raise RequestFailure("api_output_invalid")
        if not portable.private(info, mask=0):
            raise RequestFailure("api_output_insecure")
        if not overwrite:
            raise RequestFailure("api_output_exists")

    def write(self, data: bytes) -> None:
        if self.is_stdout:
            stream = getattr(sys.stdout, "buffer", None)
            if stream is None:
                sys.stdout.write(data.decode("utf-8", "replace"))
                sys.stdout.flush()
                return
            stream.write(data)
            stream.flush()
            return
        self._handle.write(data)
        self._handle.flush()

    def commit(self) -> None:
        if self.is_stdout:
            return
        try:
            self._handle.flush()
            self._handle.close()
        except OSError as exc:
            raise RequestFailure("api_output_unwritable") from exc
        self._handle = None
        assert self._temp_path is not None
        try:
            if self._overwrite:
                os.replace(self._temp_path, self._path)
            else:
                os.link(self._temp_path, self._path)
                os.unlink(self._temp_path)
        except FileExistsError as exc:
            raise RequestFailure("api_output_exists") from exc
        except OSError as exc:
            raise RequestFailure("api_output_unwritable") from exc
        self._temp_path = None

    def keep_temporary_file(self) -> str:
        """Hand back the protected file after its contents were written but could not be moved into place."""
        assert self._temp_path is not None
        if self._handle is not None:
            self._handle.close()
            self._handle = None
        path, self._temp_path = self._temp_path, None
        return path

    def abort(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None
        if self._temp_path is not None:
            try:
                os.unlink(self._temp_path)
            except OSError:
                pass
            self._temp_path = None
