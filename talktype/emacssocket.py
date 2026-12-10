"""Which Emacs server sockets TalkType tries, and in which order.

An Emacs started as `emacs --daemon=NAME` (or `--fg-daemon=NAME`) listens
on a socket called NAME, not on emacsclient's default "server". A shell
may know it from EMACS_SOCKET_NAME, but a systemd user service doesn't
(#151): emacsclient then reached no server, and auto typed into the Emacs
frame, where keys are commands. So without `emacs_socket` in the config
TalkType tries EMACS_SOCKET_NAME and then every socket in the directories
Emacs puts them in, and the caller keeps the one whose server is the Emacs
the window shows.

No subprocess, X11 or Emacs here; `sockets_in` and `resolve` only look at
the file system.
"""

import os
import stat

DEFAULT = "server"  # emacsclient's socket name without -s


def socket_dirs(environ, uid: int) -> list[str]:
    """Where Emacs puts its sockets, in the order emacsclient looks:
    $XDG_RUNTIME_DIR/emacs, then $TMPDIR/emacs<uid> (/tmp without TMPDIR)."""
    dirs = []
    runtime = environ.get("XDG_RUNTIME_DIR")
    if runtime:
        dirs.append(os.path.join(runtime, "emacs"))
    dirs.append(os.path.join(environ.get("TMPDIR") or "/tmp", f"emacs{uid}"))
    return dirs


def sockets_in(directory: str, uid: int) -> list[str]:
    """The user's Unix sockets in directory, as paths: "server" first, then
    by name.

    As emacsclient checks for a socket name: a directory that isn't the
    user's (uid), or that others may enter, has none. Anyone can create
    /tmp/emacs<uid> before the user does, and a socket there would get
    every dictation. Nor does a socket of another user count. A missing or
    unreadable directory has none.
    """
    try:
        info = os.stat(directory)
        entries = list(os.scandir(directory))
    except OSError:
        return []
    if info.st_uid != uid or info.st_mode & 0o077:
        return []
    found = []
    for entry in entries:
        try:
            socket = entry.stat()
        except OSError:
            continue
        if stat.S_ISSOCK(socket.st_mode) and socket.st_uid == uid:
            found.append(entry.name)
    found.sort(key=lambda n: (n != DEFAULT, n))
    return [os.path.join(directory, n) for n in found]


def name(socket: str | None) -> str:
    """A socket as TalkType names it in logs: its last part.

    None, emacsclient without -s, is "server".
    """
    return os.path.basename(socket) if socket else DEFAULT


def resolve(socket: str | None, dirs: list[str]) -> str:
    """The socket file `emacsclient -s socket` connects to.

    A path (with "/") is that file. A name is looked up in dirs, the first
    that has it; else it would be in the first. None is "server".
    """
    socket = socket or DEFAULT
    if "/" in socket:
        return os.path.realpath(socket)
    for directory in dirs:
        path = os.path.join(directory, socket)
        if os.path.exists(path):
            return os.path.realpath(path)
    return os.path.realpath(os.path.join(dirs[0], socket)) if dirs else socket


def candidates(
    configured: str | None, env_name: str | None, found: list[str], dirs: list[str]
) -> list[str | None]:
    """The sockets to try, in order, each socket file once.

    The configured socket alone, if there is one: the user said which.
    Else EMACS_SOCKET_NAME, then the sockets found in socket_dirs (dirs).
    Two sockets of the same name in two directories are two servers, and
    both are tried; EMACS_SOCKET_NAME and the found socket it names are one
    (resolve). With none of these, [None]: emacsclient's own default.
    """
    if configured:
        return [configured]
    order: list[str | None] = []
    seen = set()
    for socket in ([env_name] if env_name else []) + list(found):
        if resolve(socket, dirs) not in seen:
            seen.add(resolve(socket, dirs))
            order.append(socket)
    return order or [None]


def client_dirs(environ: dict, uid: int, own: list[str]) -> list[str]:
    """The socket directories an emacsclient with environ looks in; own,
    TalkType's, if its environment couldn't be read."""
    return socket_dirs(environ, uid) if environ else own


def client_path(socket: str, cwd: str | None) -> str:
    """A relative socket path an emacsclient was given, from its own cwd."""
    if "/" in socket and not os.path.isabs(socket) and cwd:
        return os.path.join(cwd, socket)
    return socket


def client_socket(cmdline: list[str], environ=None) -> str:
    """The socket an emacsclient command line connects to, as given there.

    -s / --socket-name win; without them the process's own
    EMACS_SOCKET_NAME (environ, from /proc), else "server". A TCP server
    file (-f, or EMACS_SERVER_FILE without -s) never matches a socket: "".
    Compare it with resolve().
    """
    args = iter(cmdline[1:])
    for arg in args:
        if arg in ("-s", "--socket-name"):
            return next(args, None) or DEFAULT
        if arg.startswith("--socket-name="):
            return arg.split("=", 1)[1] or DEFAULT
        if arg.startswith("-s"):
            return arg[2:] or DEFAULT
        if arg == "--server-file" or arg.startswith(("-f", "--server-file=")):
            return ""
    environ = environ or {}
    if environ.get("EMACS_SOCKET_NAME"):
        return environ["EMACS_SOCKET_NAME"]
    if environ.get("EMACS_SERVER_FILE"):
        return ""
    return DEFAULT
