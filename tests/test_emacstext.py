"""The private files for the text sent to Emacs (#158): the directory, its
parent, writing, pruning and clean-up. talktype.emacstext imports no app,
pynput or sounddevice, so these tests run without a display."""

import atexit
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from talktype import emacstext

ME = 1000


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """A temporary directory of its own, no runtime directory, no pile of
    atexit hooks, and the process's fallback directory forgotten."""
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    monkeypatch.setattr(emacstext.tempfile, "gettempdir", lambda: str(shared))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(emacstext, "_fallback_dir", None)
    hooks = []
    monkeypatch.setattr(atexit, "register", lambda fn, *a: hooks.append((fn, a)))
    return SimpleNamespace(shared=shared, hooks=hooks)


def runtime_in(monkeypatch, tmp_path, mode=0o700):
    directory = tmp_path / "run"
    directory.mkdir()
    directory.chmod(mode)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(directory))
    return directory


# --- the parent -----------------------------------------------------------


@pytest.mark.parametrize(
    "uid, mode, ok",
    [
        (ME, stat.S_IFDIR | 0o700, True),
        (ME, stat.S_IFDIR | 0o755, True),
        (ME, stat.S_IFDIR | 0o775, False),  # group can rename
        (ME, stat.S_IFDIR | 0o777, False),  # others can, no sticky bit
        (ME, stat.S_IFDIR | 0o1777, False),  # the user's own, open to all
        (0, stat.S_IFDIR | 0o1777, True),  # /tmp
        (0, stat.S_IFDIR | 0o755, True),  # root's, closed
        (0, stat.S_IFDIR | 0o777, False),  # root's, open without sticky bit
        (ME + 1, stat.S_IFDIR | 0o700, False),  # another user's
        (ME + 1, stat.S_IFDIR | 0o1777, False),
        (ME, stat.S_IFREG | 0o600, False),  # not a directory
    ],
)
def test_which_parents_are_safe(uid, mode, ok):
    assert emacstext.parent_ok(uid, mode, ME) is ok


def test_safe_parent_reads_the_directory(tmp_path):
    closed = tmp_path / "closed"
    closed.mkdir()
    closed.chmod(0o755)
    open_dir = tmp_path / "open"
    open_dir.mkdir()
    open_dir.chmod(0o777)
    assert emacstext.safe_parent(closed)
    assert not emacstext.safe_parent(open_dir)
    assert not emacstext.safe_parent(tmp_path / "missing")


def test_a_tmp_writable_by_others_without_sticky_bit_has_no_safe_place(isolated):
    isolated.shared.chmod(0o777)
    with pytest.raises(OSError, match="writable by others"):
        emacstext.emacs_text_dir()  # not even a fallback below it is safe


def test_a_runtime_directory_writable_by_others_falls_back_to_a_directory_in_tmp(monkeypatch, tmp_path, isolated):
    runtime = runtime_in(monkeypatch, tmp_path, mode=0o777)
    directory = emacstext.emacs_text_dir()
    assert directory.parent == isolated.shared and directory.name.startswith("talktype-")
    assert not (runtime / "talktype").exists()  # nothing made in the open one
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_a_safe_tmp_keeps_the_fixed_directory(isolated):
    directory = emacstext.emacs_text_dir()
    assert directory == isolated.shared / f"talktype-{os.getuid()}"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


# --- the directory ----------------------------------------------------------


def test_the_runtime_directory_holds_talktype(monkeypatch, tmp_path):
    runtime = runtime_in(monkeypatch, tmp_path)
    directory = emacstext.emacs_text_dir()
    assert directory == runtime / "talktype"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_an_open_talktype_in_the_runtime_directory_is_refused(monkeypatch, tmp_path):
    runtime = runtime_in(monkeypatch, tmp_path)
    (runtime / "talktype").mkdir()
    (runtime / "talktype").chmod(0o755)
    with pytest.raises(OSError, match="not a private directory"):
        emacstext.emacs_text_dir()


def test_a_relative_runtime_directory_is_ignored(monkeypatch, isolated):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "relative/run")
    assert emacstext.emacs_text_dir() == isolated.shared / f"talktype-{os.getuid()}"


@pytest.mark.parametrize("taken", ["open directory", "file", "link"])
def test_a_taken_name_in_tmp_gets_a_fresh_private_directory(isolated, taken):
    name = isolated.shared / f"talktype-{os.getuid()}"
    if taken == "open directory":
        name.mkdir()
        name.chmod(0o755)
    elif taken == "file":
        name.write_text("reserved")
    else:
        name.symlink_to(isolated.shared / "nowhere")
    directory = emacstext.emacs_text_dir()
    assert directory != name and directory.parent == isolated.shared
    assert directory.name.startswith("talktype-")
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert emacstext.emacs_text_dir() == directory  # the same one for the whole run
    assert len(isolated.hooks) == 1  # and one clean-up at exit


def test_without_os_getuid_the_directory_is_refused(monkeypatch):
    monkeypatch.delattr(emacstext.os, "getuid")
    with pytest.raises(OSError, match="not supported on this platform"):
        emacstext.emacs_text_dir()


# --- the files --------------------------------------------------------------


def test_a_file_is_private_and_holds_the_utf8_text(isolated):
    path = emacstext.write('Grüße "aus" Köln 🎤')
    assert Path(path).parent == emacstext.emacs_text_dir()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert Path(path).read_bytes() == 'Grüße "aus" Köln 🎤'.encode("utf-8")


def test_a_lone_surrogate_becomes_a_question_mark(isolated):
    assert Path(emacstext.write("a\ud800b")).read_bytes() == b"a?b"


def test_a_failed_write_leaves_no_file(monkeypatch, isolated):
    class Text(str):
        def encode(self, *a, **kw):
            raise MemoryError

    with pytest.raises(MemoryError):
        emacstext.write(Text("x"))
    assert not list(emacstext.emacs_text_dir().iterdir())


def test_remove_files_ignores_the_missing(tmp_path):
    there = tmp_path / "a"
    there.write_text("x")
    emacstext.remove_files([str(there), str(tmp_path / "missing")])
    assert not there.exists()


# --- pruning ----------------------------------------------------------------


def age(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_a_write_prunes_files_older_than_a_minute(isolated):
    old = Path(emacstext.write("old"))
    recent = Path(emacstext.write("recent"))
    other = emacstext.emacs_text_dir() / "notes"
    other.write_text("not ours to prune")
    age(old, 61)
    age(recent, 59)
    age(other, 3600)
    fresh = Path(emacstext.write("fresh"))
    assert not old.exists()
    assert recent.exists() and fresh.exists() and other.exists()


def test_prune_takes_the_age_and_the_time(isolated):
    path = Path(emacstext.write("x"))
    directory = path.parent
    emacstext.prune(directory, max_age=60, now=time.time() + 30)
    assert path.exists()
    emacstext.prune(directory, max_age=60, now=time.time() + 90)
    assert not path.exists()


def test_prune_leaves_a_directory_with_the_name_of_a_file(isolated):
    directory = emacstext.emacs_text_dir()
    sub = directory / "text-sub"
    sub.mkdir()
    age(sub, 3600)
    emacstext.prune(directory)
    assert sub.is_dir()


def test_prune_of_a_missing_directory_is_quiet(tmp_path):
    emacstext.prune(tmp_path / "missing")


# --- the fallback directory at exit ----------------------------------------


def test_the_fallback_directory_is_removed_at_exit(isolated):
    (isolated.shared / f"talktype-{os.getuid()}").write_text("reserved")
    path = Path(emacstext.write("never read by Emacs"))
    directory = path.parent
    (fn, args), = isolated.hooks
    fn(*args)
    assert not path.exists() and not directory.exists()


def test_clean_up_keeps_a_directory_with_something_else_in_it(tmp_path):
    directory = tmp_path / "d"
    directory.mkdir()
    (directory / "text-1").write_text("x")
    (directory / "other").write_text("y")
    emacstext.clean_up(directory)
    assert [p.name for p in directory.iterdir()] == ["other"]


def test_clean_up_of_a_missing_directory_is_quiet(tmp_path):
    emacstext.clean_up(tmp_path / "missing")
