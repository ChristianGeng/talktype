"""Private files for the text sent to Emacs (#158).

emacsclient's arguments are readable by other users in /proc/PID/cmdline, so
dictated text goes into a file only the user can read, and the Lisp
expression names the file (`talktype-read-file` reads and deletes it). This
module is the filesystem part, with no pynput, X11 or sounddevice imports:
the directory and its checks, writing, removing and pruning the files.
"""

import atexit
import os
import stat
import tempfile
import time
from pathlib import Path

PREFIX = "text-"
MAX_AGE_S = 60  # a file older than this was not read: pruned by the next write
NO_UIDS = "the emacs route's private files are not supported on this platform"

_fallback_dir: Path | None = None  # this process's own, when the fixed name is taken


def remove_files(paths) -> None:
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass


def private(directory: Path) -> bool:
    """directory is a real directory (not a link) of the user, closed to others."""
    info = directory.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def parent_ok(uid: int, mode: int, me: int) -> bool:
    """A directory of owner uid and st_mode mode is one where nobody else
    can rename or replace a child: the user's (me) and not writable by
    group or others, or root's and either sticky (/tmp) or not writable by
    group or others."""
    if not stat.S_ISDIR(mode):
        return False
    closed = not mode & 0o022
    if uid == me:
        return closed
    if uid == 0:
        return closed or bool(mode & stat.S_ISVTX)
    return False


def safe_parent(parent: Path) -> bool:
    """parent is such a directory (parent_ok); a link to it is followed."""
    try:
        info = parent.stat()
    except OSError:
        return False
    return parent_ok(info.st_uid, info.st_mode, os.getuid())


def emacs_text_dir() -> Path:
    """A directory only the user can use, for the text sent to Emacs:
    talktype in $XDG_RUNTIME_DIR (an absolute path), else talktype-<uid> in
    the temporary directory. Its parent must be safe (safe_parent), and the
    directory the user's own and closed to others. If the fixed name in the
    temporary directory is taken by something else (another user can
    reserve it in a shared /tmp), or the runtime directory is not a safe
    parent, a fresh mkdtemp directory for this process (removed at exit).
    Raises OSError where there are no user IDs to check (Windows), if the
    runtime directory's talktype is not private, or if no safe parent
    exists."""
    if not hasattr(os, "getuid"):
        raise OSError(NO_UIDS)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and Path(runtime).is_absolute():
        if safe_parent(Path(runtime)):
            directory = Path(runtime) / "talktype"
            directory.mkdir(mode=0o700, exist_ok=True)
            if not private(directory):
                raise OSError(f"{directory} is not a private directory of the user")
            return directory
    else:
        parent = Path(tempfile.gettempdir())
        if safe_parent(parent):
            directory = parent / f"talktype-{os.getuid()}"
            try:
                directory.mkdir(mode=0o700, exist_ok=True)
                if private(directory):
                    return directory
            except FileExistsError:  # a file or a dangling link in the name
                pass
    return fallback_dir()


def fallback_dir() -> Path:
    global _fallback_dir
    parent = Path(tempfile.gettempdir())
    if not safe_parent(parent):
        raise OSError(f"{parent} is writable by others without protection for its entries")
    if _fallback_dir is None or not _fallback_dir.is_dir() or not private(_fallback_dir):
        _fallback_dir = Path(tempfile.mkdtemp(prefix="talktype-"))  # mode 0700
        atexit.register(clean_up, _fallback_dir)
    return _fallback_dir


def clean_up(directory: Path) -> None:
    """Remove the payload files left in directory (Emacs never read them)
    and the directory itself, if nothing else is in it."""
    try:
        remove_files(entry for entry in directory.iterdir() if entry.name.startswith(PREFIX))
        directory.rmdir()
    except OSError:
        pass


def prune(directory: Path, max_age: float = MAX_AGE_S, now: float | None = None) -> None:
    """Remove the user's payload files older than max_age seconds: ones an
    emacsclient timed out on and Emacs never read."""
    now = time.time() if now is None else now
    uid = os.getuid()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(PREFIX):
            continue
        try:
            info = entry.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_uid == uid and now - info.st_mtime > max_age:
                entry.unlink()
        except OSError:
            pass


def write(text: str) -> str:
    """text as UTF-8 in a new 0600 file of emacs_text_dir(); its path.
    Older payload files are pruned first. Raises OSError."""
    directory = emacs_text_dir()
    prune(directory)
    fd, path = tempfile.mkstemp(prefix=PREFIX, dir=directory)  # mode 0600
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(text.encode("utf-8", errors="replace"))
    except BaseException:
        remove_files([path])
        raise
    return path
