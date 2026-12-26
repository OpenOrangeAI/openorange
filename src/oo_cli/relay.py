"""Interactive sessions over the API's relays: an environment's terminal, forwarded ports and SSH for IDEs, and an
administrator's terminal and SSH on a VM (oo vm shell, oo vm ssh-config).

Each session is one WebSocket to an /api/v1 relay route of the Sunport, sent with the credential's
bearer header and never through an ambient proxy. Binary frames carry the bytes both ways; a terminal
also sends its size as a JSON text frame. The relay rechecks access while a session lasts and closes it
at the environment's deadline. Every oo a Sunport serves carries the websockets package, the single file
too (oo_cli.distribution); an oo installed without it refuses these commands before it prints, listens or connects.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
from urllib.parse import quote, urlencode

from .arguments import bounded_number
from . import auth, portable, service, transport
from .errors import CliError

COMMANDS = {"shell", "port-forward", "ssh-config", "ssh-proxy"}
CHUNK_BYTES = 64 * 1024
# A host an SSH config names: an agent's, a VM's or an environment's ID, never one starting with - or holding a space,
# a line break, a pattern (* ? !) or a token SSH expands (%).
SSH_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")


def add_parsers(commands, connection) -> None:
    shell = commands.add_parser("shell", parents=[connection], help="open a terminal on a running environment", description=(
        "Open a terminal on a running environment, in this terminal: keys go to the machine as typed and its size "
        "follows this window. It ends when the machine's shell exits, the environment stops or reaches its "
        "deadline, or your access ends; oo then exits 0 if the session ended normally, 1 otherwise."))
    _environment(shell)
    forward = commands.add_parser("port-forward", parents=[connection], help="reach a port on a running environment from this computer",
                                  description=(
        "Listen on LOCAL on this computer (127.0.0.1 only) and carry each connection to REMOTE on the machine, "
        "through the Sunport. It prints the address it listens on and runs until interrupted; 0 as LOCAL picks "
        "a free port."), epilog="examples:\n  oo env port-forward ENV_ID 8080:3000\n  oo env port-forward ENV_ID 5432")
    _environment(forward)
    forward.add_argument("ports", type=_ports, metavar="LOCAL:REMOTE", help="the local and the machine's port, or one port for both")
    config = commands.add_parser("ssh-config", parents=[connection], help="print SSH settings for an IDE, such as VS Code Remote-SSH",
                                 description=(
        "Print a Host block for your SSH config. Its ProxyCommand runs this oo, which carries SSH through the "
        "Sunport's relay with your credential; the machine's own keys never leave the Sunport. Append it to "
        "~/.ssh/config, then connect your IDE to the host named ENV_ID."), epilog="example:\n  oo env ssh-config ENV_ID >> ~/.ssh/config")
    _environment(config)
    proxy = commands.add_parser("ssh-proxy", parents=[connection], help="carry SSH over standard input and output (ssh-config uses it)")
    _environment(proxy)


def _environment(parser) -> None:
    parser.add_argument("env_id", metavar="ENV_ID", help="environment ID from oo env list")


def _ports(value: str) -> tuple[int, int]:
    local, _, remote = value.partition(":")
    local_port = bounded_number(0, 65535, integer=True)(local)
    return local_port, bounded_number(1, 65535, integer=True)(remote or local)


def run(args, credential) -> int:
    _require_websockets()
    path = "/api/v1/environments/" + quote(args.env_id, safe="")
    if args.env_command == "ssh-config":
        return _ssh_config(args, credential, path)
    if args.env_command == "shell":
        return shell(credential, path)
    if args.env_command == "ssh-proxy":
        with _connect(credential, path + "/ssh") as session:
            _pump(session, lambda: os.read(sys.stdin.fileno(), CHUNK_BYTES), _stdout)
        return 0
    return _port_forward(credential, path, *args.ports)


def _require_websockets() -> None:
    """Refuse up front where this oo can't carry a relay session, rather than print SSH settings or listen for nothing."""
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        raise CliError("websockets_unavailable", "This oo was installed without the websockets package, so it can't "
                                                 "carry SSH, a terminal or a forwarded port. Every oo a Sunport serves "
                                                 "has it, the single file too: install oo again as oo skill shows.") from None


def _connect(credential, path: str, query: dict | None = None):
    """One relay session, or the API's refusal as any other command reports it."""
    _require_websockets()
    from websockets.exceptions import InvalidHandshake, InvalidStatus
    from websockets.sync.client import connect
    url = "ws" + credential.origin.removeprefix("http") + path + ("?" + urlencode(query) if query else "")
    try:
        return connect(url, additional_headers={"Authorization": f"Bearer {credential.token}"}, proxy=None,
                       open_timeout=transport.DEFAULT_TIMEOUT_SECONDS)
    except InvalidStatus as refused:
        status, raw = refused.response.status_code, refused.response.body or b""
        if transport.contains_secret(raw, credential.token):
            raise transport.RequestFailure("api_secret_output_rejected") from None
        details: dict = {"status": status}
        try:
            details["body"] = transport.decode_json(raw)
        except (ValueError, UnicodeError):
            pass
        raise transport.RequestFailure(transport.http_error_code(status), details=details) from None
    except TimeoutError:
        raise transport.RequestFailure("api_request_timeout") from None
    except (OSError, InvalidHandshake):
        raise transport.RequestFailure("api_connection_failed") from None


def _pump(session, read, write) -> None:
    """Carries bytes both ways until either side ends: read() gives local bytes, b"" at the end; write() takes the relay's."""
    from websockets.exceptions import ConnectionClosed

    ended = threading.Event()

    def outward():
        try:
            while data := read():
                session.send(data)
        except (ConnectionClosed, OSError):
            pass
        ended.set()

    def inward():
        try:
            for message in session:
                if isinstance(message, bytes):
                    write(message)
        except (ConnectionClosed, OSError):
            pass
        ended.set()

    # Daemons: a read blocked on this side never holds the process once the other side ended.
    for direction in (outward, inward):
        threading.Thread(target=direction, daemon=True).start()
    ended.wait()
    session.close()


def _stdout(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _closed(session, code: str, *, ssh: bool = False) -> int:
    """0 when the relay ended the session normally; otherwise why it ended, on stderr, as CODE. A close with no code
    (1005) or none at all (1006) is a dropped connection: a restarting Sunport's API closed every session with no code."""
    if session.close_code in (None, 1000):
        return 0
    error = {"code": code, "closeCode": session.close_code, "message": session.close_reason
             or "The connection to the Sunport dropped: it may be updating. Try again in a minute."}
    if ssh and (refusal := {4403: "vm_access_ended", 4409: "job_in_flight", 4429: "vm_terminal_busy"}.get(session.close_code)):
        error["refusalCode"] = refusal
    print(json.dumps({"error": error}), file=sys.stderr)
    return 1


def shell(credential, path: str, closed_as: str = "environment_session_closed") -> int:
    """The terminal at PATH/terminal in this terminal; CLOSED_AS is the error code when the relay ends it otherwise than normally."""
    import select
    import signal
    import termios
    import tty

    stdin = sys.stdin.fileno()
    terminal = os.isatty(stdin)
    columns, rows = _size()
    with _connect(credential, path + "/terminal", {"columns": columns, "rows": rows}) as session:
        # The relay's end and this window's size changes wake the loop through this pipe; nothing sends from a handler.
        wake_read, wake_write = os.pipe()
        ended = threading.Event()

        def inward():
            from websockets.exceptions import ConnectionClosed
            try:
                for message in session:
                    if isinstance(message, bytes):
                        _stdout(message)
            except (ConnectionClosed, OSError):
                pass
            ended.set()
            os.write(wake_write, b".")

        reader = threading.Thread(target=inward, daemon=True)
        reader.start()
        if terminal:
            saved = termios.tcgetattr(stdin)
            resized = signal.signal(signal.SIGWINCH, lambda *_: os.write(wake_write, b"r"))
            tty.setraw(stdin)
        try:
            while not ended.is_set():
                ready = select.select([stdin, wake_read], [], [])[0]
                if wake_read in ready and b"r" in os.read(wake_read, 64) and not ended.is_set():
                    columns, rows = _size()
                    session.send(json.dumps({"type": "resize", "columns": columns, "rows": rows}))
                if stdin in ready and not ended.is_set():
                    data = os.read(stdin, CHUNK_BYTES)
                    if not data:
                        break
                    session.send(data)
        except OSError:
            pass
        finally:
            if terminal:
                termios.tcsetattr(stdin, termios.TCSADRAIN, saved)
                signal.signal(signal.SIGWINCH, resized)
            session.close()
            # The reader's last wake-up lands before the pipe closes, never in a reused descriptor.
            reader.join()
            os.close(wake_read)
            os.close(wake_write)
    return _closed(session, closed_as)


def _size() -> tuple[int, int]:
    """This terminal's columns and rows, within what the relay accepts."""
    size = shutil.get_terminal_size()
    return min(max(size.columns, 2), 500), min(max(size.lines, 1), 300)


def _port_forward(credential, path: str, local: int, remote: int) -> int:
    with socket.create_server(("127.0.0.1", local)) as server:
        print(json.dumps({"forwarding": {"local": f"127.0.0.1:{server.getsockname()[1]}", "remote": remote}}), flush=True)
        try:
            while True:
                client, _ = server.accept()
                threading.Thread(target=_forward, args=(credential, f"{path}/ports/{remote}/forward", client), daemon=True).start()
        except KeyboardInterrupt:
            return 0


def _forward(credential, path: str, client: socket.socket) -> None:
    """One local connection, carried to the machine's port; a refusal is reported and only this connection ends."""
    with client:
        try:
            with _connect(credential, path) as session:
                _pump(session, lambda: client.recv(CHUNK_BYTES), client.sendall)
            # Wakes this connection's reader, which closing the socket alone does not.
            client.shutdown(socket.SHUT_RDWR)
        except (CliError, transport.RequestFailure) as failure:
            result = failure.result if isinstance(failure, CliError) else {"error": {"code": failure.code, **failure.details}}
            print(json.dumps(result), file=sys.stderr, flush=True)
        except OSError:
            pass


def _ssh_config(args, credential, path: str) -> int:
    environment = auth.request(credential.origin, "GET", path, token=credential.token).get("environment") or {}
    if environment.get("id") != args.env_id:
        raise CliError("invalid_response", "The API returned an unexpected environment.")
    return ssh_config(args, credential, args.env_id, ["env", "ssh-proxy", args.env_id])


def ssh_config(args, credential, host: str, proxy: list[str]) -> int:
    # A login asked for by its name is asked for by it there too: at the address alone a connected agent acts.
    named = credential.profile in (getattr(args, "sunport", None), os.environ.get("OPENORANGE_API_URL"))
    print(host_block(args, credential, host, proxy, sunport=credential.profile if named else None))
    return 0


def host_block(args, credential, host: str, proxy: list[str], *, sunport: str | None = None,
               proxy_stderr: str | None = None) -> str:
    """A Host block for HOST whose ProxyCommand runs this oo, with the same Sunport and key file, and PROXY. SUNPORT is
    what its --sunport names: a profile's name also pins whose login it uses, where this computer keeps more than one.

    HOST is one plain name, and no part of the command breaks a line: SSH reads its config a line at a time, so a line
    break or a leading - from a host the Sunport named would add settings of its own, such as a Match exec command."""
    _require_websockets()
    command = [*service.oo_command(), "--sunport", sunport or credential.origin]
    if getattr(args, "token_file", None):
        command += ["--token-file", os.path.abspath(args.token_file)]
    # Windows' OpenSSH starts it with no POSIX shell, so there its words are quoted as Windows reads them.
    proxy_command = (subprocess.list2cmdline if portable.WINDOWS else shlex.join)([*command, *proxy])
    if proxy_stderr is not None:
        proxy_command += f" 2>>{shlex.quote(proxy_stderr)}"
    # A lone % starts one of ssh's own tokens, such as %h.
    proxy_command = proxy_command.replace("%", "%%")
    if not SSH_HOST.fullmatch(host) or any(character in proxy_command for character in "\r\n\0"):
        raise CliError("invalid_ssh_host", "oo won't write SSH settings for that host: its name or command isn't one plain "
                                           "line.")
    return (f"Host {host}\n"
            f"  HostName {host}\n"
            f"  ProxyCommand {proxy_command}\n"
            "  # The relay's TLS connection to the Sunport authenticates this host.\n"
            "  StrictHostKeyChecking accept-new")


def ssh_proxy(credential, path: str, query: dict | None, closed_as: str) -> int:
    """SSH over standard input and output, through the relay at PATH; CLOSED_AS as for shell."""
    with _connect(credential, path, query) as session:
        _pump(session, lambda: os.read(sys.stdin.fileno(), CHUNK_BYTES), _stdout)
    return _closed(session, closed_as, ssh=True)
