"""The control socket (#274) and `talktype-ctl`.

A running TalkType listens on `talktype.sock` in `$XDG_RUNTIME_DIR` (next to
the instance lock, #120; mode 0600, the user's own) for one request per
connection: a line of JSON, answered by a line of JSON.

    {"cmd": "start", "emacs": true, "emacs_socket": "/run/user/1000/emacs/server"}
    {"cmd": "stop"}   {"cmd": "toggle"}   {"cmd": "status"}

Only these fields exist. Text, paths to read or commands are never taken:
`emacs_socket` is a name TalkType compares with the Emacs servers it finds
itself, never something it runs. The server also refuses a peer whose user
isn't the daemon's, and the client a socket that is not its user's or is
open to others.

No app, pynput, sounddevice or X11 imports, so `talktype-ctl` runs beside a
running TalkType, on Wayland too (`tests/test_package_imports.py`).

    talktype-ctl start [--emacs [SOCKET]]
    talktype-ctl stop | toggle | status
"""

import argparse
import json
import os
import socket
import stat
import struct
import sys
import threading
from pathlib import Path

SOCKET_NAME = "talktype.sock"
COMMANDS = ("start", "stop", "toggle", "status")
FIELDS = {"cmd", "emacs", "emacs_socket"}
MAX_LINE = 4096
MAX_SOCKET_CHARS = 1024
TIMEOUT_S = 5.0
START_TIMEOUT_S = 30.0  # a start may wait for a cloud engine's connection


class ControlError(Exception):
    """The control channel can't be used; str() is the one-line reason."""


def socket_path() -> Path | None:
    """talktype.sock in $XDG_RUNTIME_DIR; None without an absolute one."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_absolute():
        return None
    return Path(runtime) / SOCKET_NAME


def validate(request) -> dict:
    """request if it is a well-formed control request, else ValueError."""
    if not isinstance(request, dict):
        raise ValueError("a request is a JSON object")
    unknown = set(request) - FIELDS
    if unknown:
        raise ValueError("unknown field: " + ", ".join(sorted(map(str, unknown))))
    if request.get("cmd") not in COMMANDS:
        raise ValueError("cmd must be one of " + ", ".join(COMMANDS))
    if "emacs" in request and not isinstance(request["emacs"], bool):
        raise ValueError("emacs must be true or false")
    name = request.get("emacs_socket")
    if name is not None:
        if not isinstance(name, str) or not name or "\0" in name or len(name) > MAX_SOCKET_CHARS:
            raise ValueError("emacs_socket must be a socket name or path")
        if not request.get("emacs"):
            raise ValueError("emacs_socket needs emacs: true")
    return request


def peer_uid(conn: socket.socket) -> int | None:
    """The user ID of the process on the other end (Linux, SO_PEERCRED)."""
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", creds)[1]
    except (AttributeError, OSError):
        return None


def check_socket(path) -> None:
    """ControlError unless path is a socket of this user that is closed to
    others, in a directory that is too (as emacsclient checks Emacs')."""
    path = Path(path)
    try:
        parent = os.stat(path.parent)
        info = os.lstat(path)
    except FileNotFoundError:
        raise ControlError("TalkType is not running (no control socket)") from None
    except OSError as error:
        raise ControlError(f"control socket unusable: {error.strerror}") from None
    uid = os.getuid()
    if parent.st_mode & 0o022:
        raise ControlError(f"{path.parent} is open to others; not used")
    if not stat.S_ISSOCK(info.st_mode):
        raise ControlError(f"{path} is not a socket")
    if info.st_uid != uid:
        raise ControlError(f"{path} is not yours; not used")
    if info.st_mode & 0o077:
        raise ControlError(f"{path} is open to others; not used")


def send(path, request: dict, timeout: float = TIMEOUT_S) -> dict:
    """Send one request to the socket at path and return the answer."""
    if path is None:
        raise ControlError("no $XDG_RUNTIME_DIR: no control socket")
    check_socket(path)
    if request.get("cmd") == "start":
        timeout = max(timeout, START_TIMEOUT_S)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(str(path))
            conn.sendall(json.dumps(request).encode() + b"\n")
            conn.shutdown(socket.SHUT_WR)
            data = b""
            while not data.endswith(b"\n"):
                piece = conn.recv(4096)
                if not piece:
                    break
                data += piece
                if len(data) > 65536:
                    raise ControlError("answer too long")
    except (ConnectionRefusedError, FileNotFoundError):
        raise ControlError("TalkType is not running (control socket refused)") from None
    except socket.timeout:
        raise ControlError("TalkType did not answer in time") from None
    except OSError as error:
        raise ControlError(f"control socket: {error.strerror or error}") from None
    try:
        answer = json.loads(data.decode())
    except ValueError:
        raise ControlError("TalkType gave no valid answer") from None
    if not isinstance(answer, dict):
        raise ControlError("TalkType gave no valid answer")
    return answer


def _alive(path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            probe.connect(str(path))
        return True
    except OSError:
        return False


class Server:
    """Listens on path and answers each request with handler(request) -> dict.

    Each connection is served on a thread of its own, so a slow start never
    blocks a status. A handler's exception becomes {"ok": false} with a
    fixed text, never its message.
    """

    def __init__(self, path, handler):
        self.path = Path(path)
        self.handler = handler
        self.uid = os.getuid()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(self.path):
            if not stat.S_ISSOCK(os.lstat(self.path).st_mode):
                raise ControlError(f"{self.path} exists and is not a socket")
            if _alive(self.path):
                raise ControlError(f"{self.path} is in use by another TalkType")
            self.path.unlink()  # left by a crashed one
        old = os.umask(0o177)
        try:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(str(self.path))
        except OSError as error:
            raise ControlError(f"cannot listen on {self.path}: {error.strerror}") from None
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        self.sock.listen(8)
        self.closed = False
        self.thread = threading.Thread(target=self._accept, name="control-socket", daemon=True)
        self.thread.start()

    def _accept(self):
        while not self.closed:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                conn.settimeout(TIMEOUT_S)
                answer = self._answer(conn)
                conn.sendall(json.dumps(answer).encode() + b"\n")
            except OSError:
                pass

    def _answer(self, conn) -> dict:
        uid = peer_uid(conn)
        if uid is not None and uid != self.uid:
            return {"ok": False, "error": "not your socket"}
        data = b""
        while b"\n" not in data:
            if len(data) > MAX_LINE:
                return {"ok": False, "error": "request too long"}
            try:
                piece = conn.recv(1024)
            except OSError:
                return {"ok": False, "error": "no request"}
            if not piece:
                break
            data += piece
        line = data.split(b"\n", 1)[0]
        if len(line) > MAX_LINE:
            return {"ok": False, "error": "request too long"}
        try:
            request = validate(json.loads(line.decode()))
        except (ValueError, UnicodeDecodeError) as error:
            return {"ok": False, "error": f"bad request: {error}"}
        try:
            return self.handler(request)
        except Exception:
            return {"ok": False, "error": "internal error"}

    def close(self):
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            self.path.unlink()
        except OSError:
            pass


def request_from(args: argparse.Namespace) -> dict:
    request: dict = {"cmd": args.cmd}
    if args.cmd in ("start", "toggle") and args.emacs is not None:
        request["emacs"] = True
        if args.emacs:
            request["emacs_socket"] = args.emacs
    return request


def main(argv=None) -> int:
    """`talktype-ctl`: 0 if TalkType answered ok, 1 otherwise."""
    parser = argparse.ArgumentParser(
        prog="talktype-ctl", description="Control a running TalkType (start, stop, toggle, status)."
    )
    parser.add_argument("cmd", choices=COMMANDS)
    parser.add_argument(
        "--emacs", nargs="?", const="", default=None, metavar="SOCKET",
        help="start into the Emacs whose server socket is SOCKET (default: the one found)",
    )
    args = parser.parse_args(argv)
    try:
        answer = send(socket_path(), request_from(args))
    except ControlError as error:
        print(f"talktype-ctl: {error}", file=sys.stderr)
        return 1
    print(json.dumps(answer))
    return 0 if answer.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
