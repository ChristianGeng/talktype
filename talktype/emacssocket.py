"""Which Emacs server sockets TalkType tries, and in which order.

An Emacs started as `emacs --daemon=NAME` (or `--fg-daemon=NAME`) listens
on a socket called NAME, not on emacsclient's default "server". A shell
may know it from EMACS_SOCKET_NAME, but a systemd user service doesn't
(#151): emacsclient then reached no server, and auto typed into the Emacs
frame, where keys are commands. So without `emacs_socket` in the config
TalkType tries EMACS_SOCKET_NAME and then every socket in the directories
Emacs puts them in, and the caller keeps the one whose server is the Emacs
the window shows.

No subprocess, X11 or Emacs here; `sockets_in` only lists a directory.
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


def sockets_in(directory: str) -> list[str]:
    """The Unix sockets in directory, as paths: "server" first, then by name.

    A missing or unreadable directory has none.
    """
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    found = []
    for entry in entries:
        try:
            if stat.S_ISSOCK(entry.stat().st_mode):
                found.append(entry.name)
        except OSError:
            continue
    found.sort(key=lambda n: (n != DEFAULT, n))
    return [os.path.join(directory, n) for n in found]


def name(socket: str | None) -> str:
    """A socket as TalkType compares and names it: its last part.

    None, emacsclient without -s, is "server". A name and a path with the
    same last part count as the same socket, as emacsclient -s takes both.
    """
    return os.path.basename(socket) if socket else DEFAULT


def candidates(
    configured: str | None, env_name: str | None, found: list[str]
) -> list[str | None]:
    """The sockets to try, in order, each name once.

    The configured socket alone, if there is one: the user said which.
    Else EMACS_SOCKET_NAME, then the sockets found in socket_dirs(). With
    none of these, [None]: emacsclient's own default, as before.
    """
    if configured:
        return [configured]
    order: list[str | None] = []
    seen = set()
    for socket in ([env_name] if env_name else []) + list(found):
        if name(socket) not in seen:
            seen.add(name(socket))
            order.append(socket)
    return order or [None]


def client_socket(cmdline: list[str], environ=None) -> str:
    """The socket name an emacsclient command line connects to.

    -s / --socket-name win; without them the process's own
    EMACS_SOCKET_NAME (environ, from /proc), else "server". Names and paths
    compare by their last part, and a TCP server file (-f, or
    EMACS_SERVER_FILE without -s) never matches a socket: "".
    """
    args = iter(cmdline[1:])
    for arg in args:
        if arg in ("-s", "--socket-name"):
            return name(next(args, None))
        if arg.startswith("--socket-name="):
            return name(arg.split("=", 1)[1])
        if arg.startswith("-s"):
            return name(arg[2:])
        if arg == "--server-file" or arg.startswith(("-f", "--server-file=")):
            return ""
    environ = environ or {}
    if environ.get("EMACS_SOCKET_NAME"):
        return name(environ["EMACS_SOCKET_NAME"])
    if environ.get("EMACS_SERVER_FILE"):
        return ""
    return DEFAULT
