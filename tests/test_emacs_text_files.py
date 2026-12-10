"""Dictated text reaches emacsclient in a private file, not in its argv (#158).

Other users read process arguments in /proc/<pid>/cmdline; subprocess.run is
replaced by a recorder, so no real emacsclient runs here (the e2e module
runs a real Emacs).
"""

import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pynput")
if not os.environ.get("DISPLAY"):
    pytest.skip("talktype imports pynput, which needs an X display", allow_module_level=True)

import talktype.app as t  # noqa: E402
from talktype import emacstext  # noqa: E402

REAL_RUN = subprocess.run  # t.subprocess.run is replaced by the fixtures below


@pytest.fixture(autouse=True)
def readable_emacs_text():
    """These tests look at the real expression (conftest.py's fixture of
    this name would put the text back into it)."""


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    directory = tmp_path / "run"
    directory.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(directory))
    return directory


@pytest.fixture
def runs(monkeypatch, runtime):
    """Each emacsclient call: (argv, {path: (mode, text) of the files it names})."""
    calls = []

    def run(cmd, **kw):
        files = {}
        for path in Path(runtime, "talktype").glob("*"):
            files[str(path)] = (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
        calls.append((cmd, files))
        return SimpleNamespace(returncode=0, stdout=b"t", stderr=b"")

    monkeypatch.setattr(t.subprocess, "run", run)
    monkeypatch.setattr(
        t, "config", SimpleNamespace(emacsclient="emacsclient", emacs_socket=None), raising=False
    )
    monkeypatch.setattr(t, "emacs_socket_used", None)
    return calls


SECRET = 'Grüße "aus" Köln 🎤'


def test_the_text_is_in_a_private_file_not_in_the_arguments(runs, runtime):
    assert t.emacs_call("talktype-append", SECRET)
    (cmd, files), = runs
    (path, (mode, content)), = files.items()
    without_path = " ".join(cmd).replace(path, "")
    assert "Köln" not in without_path and "Gr" not in without_path
    assert cmd[-1] == f'(talktype-append (talktype-read-file "{path}"))'
    assert mode == 0o600 and content == SECRET.encode("utf-8")
    assert stat.S_IMODE((runtime / "talktype").stat().st_mode) == 0o700
    assert not list((runtime / "talktype").iterdir())  # removed even if Emacs didn't


def test_the_tail_and_the_text_go_in_one_call_and_two_files(runs, runtime):
    assert t.emacs_tail("settled words", "the tail") is True
    (cmd, files), = runs
    assert "settled" not in cmd[-1] and "tail\"" not in cmd[-1]
    assert sorted(c for _, c in files.values()) == [b"settled words", b"the tail"]
    assert cmd[-1].startswith("(progn (talktype-append (talktype-read-file ")
    assert "(ignore-errors (talktype-set-tail (talktype-read-file " in cmd[-1]


def test_a_tail_alone_is_one_file(runs):
    assert t.emacs_tail("", "tail only") is True
    (cmd, files), = runs
    assert [c for _, c in files.values()] == [b"tail only"]
    assert "talktype-append" not in cmd[-1]


def test_the_undos_text_is_in_a_file_too(runs):
    t.emacs_undo_last(" Hallo")
    (cmd, files), = runs
    assert "Hallo" not in " ".join(cmd)
    assert [c for _, c in files.values()] == [b" Hallo"]
    assert "(talktype-undo-last (talktype-read-file " in cmd[-1]


def test_the_files_are_removed_when_emacsclient_cannot_run(monkeypatch, runtime):
    def run(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(t.subprocess, "run", run)
    monkeypatch.setattr(t, "config", SimpleNamespace(emacsclient="x", emacs_socket=None), raising=False)
    monkeypatch.setattr(t, "emacs_socket_used", None)
    assert not t.emacs_call("talktype-append", "text")
    assert not list((runtime / "talktype").iterdir())


def test_nothing_is_sent_where_no_private_file_can_be_made(monkeypatch, runs, runtime):
    (runtime / "talktype").mkdir(mode=0o755)
    (runtime / "talktype").chmod(0o755)  # open to others
    assert t.emacs_call("talktype-append", "text") is False
    assert t.emacs_tail("text", "tail") is False
    assert t.emacs_undo_last("text")[0] == "failed"
    assert runs == []


def test_without_a_runtime_directory_a_directory_of_the_user_in_tmp(monkeypatch, tmp_path, runs):
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    monkeypatch.setattr(t.tempfile, "gettempdir", lambda: str(tmp_path))
    assert t.emacs_call("talktype-append", "text")
    directory = tmp_path / f"talktype-{os.getuid()}"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert str(directory) in runs[0][0][-1]


def test_a_file_per_chunk_does_not_slow_the_stream(runs):
    """The stream does not get slower: writing and removing the files takes
    well under a millisecond a chunk, emacsclient itself tens of them."""
    start = time.perf_counter()
    for _ in range(200):
        t.emacs_tail(" some settled words of a chunk", "and an unsettled tail")
    per_call = (time.perf_counter() - start) / 200
    assert per_call < 0.005, f"{per_call * 1000:.2f} ms per call"


def test_an_older_talktype_el_opens_nothing(monkeypatch, runs):
    """#158, mixed versions: the begin call asks fboundp talktype-read-file
    in the same call; an Emacs without it answers outdated and gets no text."""
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stdout=b"outdated", stderr=b"")

    monkeypatch.setattr(t.subprocess, "run", run)
    for frame in (None, "0x1"):
        monkeypatch.setattr(t, "emacs_frame", frame)
        with pytest.raises(t.EmacsNotWritten, match="update talktype.el and reload it") as caught:
            t.emacs_begin()
        assert "reload talktype.el" in caught.value.detail
    assert all("(fboundp 'talktype-read-file)" in cmd[-1] for cmd in seen) and len(seen) == 2
    assert not any("outdated" in " ".join(cmd) and "write" in " ".join(cmd) for cmd in seen)


def evaluated_in_emacs(expr, with_reader):
    """What the begin expression answers in a batch Emacs whose talktype-begin
    only records that it ran, with or without talktype-read-file: (answer, ran)."""
    if not shutil.which("emacs"):
        if os.environ.get("TALKTYPE_REQUIRE_E2E"):
            pytest.fail("emacs is not installed")
        pytest.skip("emacs is not installed")
    reader = "(defun talktype-read-file (file) file)" if with_reader else ""
    program = (
        f"(progn (defvar ran nil) (defun talktype-begin () (setq ran t)) {reader} "
        f'(princ (format "%S %S" (eval (car (read-from-string {t.lisp_string(expr)}))) ran)))'
    )
    done = REAL_RUN(["emacs", "--batch", "-Q", "--eval", program], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.decode().strip().rsplit(" ", 1)


@pytest.mark.parametrize("frame", [None, "0x1"])
def test_the_guarded_begin_runs_talktype_begin_only_with_the_reader(monkeypatch, runs, frame):
    """The expression itself: fboundp comes before talktype-begin, which runs
    only in its then branch (no stub that always answers outdated)."""
    seen = []
    monkeypatch.setattr(
        t.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0, stdout=b"t", stderr=b"")
    )
    monkeypatch.setattr(t, "emacs_frame", frame)
    assert t.emacs_begin()
    expr = seen[0][-1]
    assert expr.index("(fboundp 'talktype-read-file)") < expr.index("(talktype-begin)")
    assert expr.endswith("'outdated)")
    answer, ran = evaluated_in_emacs(expr, with_reader=False)
    assert (answer, ran) == ("outdated", "nil")
    answer, ran = evaluated_in_emacs(expr, with_reader=True)
    assert ran == "t" and answer != "outdated"


def test_an_emacsclient_timeout_keeps_the_files_for_the_queued_request(monkeypatch, runtime):
    """Emacs may only be busy and read the files later, as it would have
    inserted the argv text later; the next write prunes what it never read."""
    monkeypatch.setattr(t, "config", SimpleNamespace(emacsclient="x", emacs_socket=None), raising=False)
    monkeypatch.setattr(t, "emacs_socket_used", None)

    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 2)

    monkeypatch.setattr(t.subprocess, "run", run)
    assert not t.emacs_call("talktype-append", "queued")
    (path,) = (runtime / "talktype").iterdir()
    assert path.read_bytes() == b"queued"
    old = time.time() - 61
    os.utime(path, (old, old))
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=b"t", stderr=b""))
    assert t.emacs_call("talktype-append", "next")
    assert not path.exists()


def test_write_text_keeps_the_text_for_an_older_talktype_el(monkeypatch, runs):
    monkeypatch.setattr(t, "emacs_frame", None)
    monkeypatch.setattr(t, "target_window", b"0x1")
    monkeypatch.setattr(t, "check_target", lambda: None)
    monkeypatch.setattr(t, "window_is_kitty", lambda w: False)
    monkeypatch.setattr(t, "emacs_route", lambda: "emacs")
    monkeypatch.setattr(t, "window_label", lambda w: "test")
    monkeypatch.setattr(t, "paste_text", lambda text: pytest.fail("pasted"))
    monkeypatch.setattr(
        t.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=b"outdated", stderr=b"")
    )
    with pytest.raises(t.EmacsNotWritten):
        t.write_text("hello")
    assert [c for c in runs] == []


def test_without_os_getuid_nothing_is_sent(monkeypatch, runs, runtime):
    """Windows has no os.getuid: refused like a directory that isn't private,
    not an AttributeError in the middle of a stream."""
    monkeypatch.delattr(t.os, "getuid")
    lines = []
    monkeypatch.setattr(t, "log_stream", lines.append)
    assert t.emacs_call("talktype-append", "text") is False
    assert t.emacs_tail("text", "tail") is False
    assert t.emacs_undo_last("text")[0] == "failed"
    assert runs == []
    assert any("not supported on this platform" in line for line in lines)


@pytest.fixture
def tmp_only(monkeypatch, tmp_path, runs):
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    shared = tmp_path / "shared"
    shared.mkdir()
    # As the runner's umask 022 makes it; a umask 002 would leave it group
    # writable, a parent emacstext rightly refuses.
    shared.chmod(0o755)
    monkeypatch.setattr(t.tempfile, "gettempdir", lambda: str(shared))
    monkeypatch.setattr(emacstext, "_fallback_dir", None)
    return shared


@pytest.mark.parametrize("taken", ["open directory", "file", "link"])
def test_a_taken_name_in_tmp_gets_a_fresh_private_directory(monkeypatch, tmp_only, runs, taken):
    name = tmp_only / f"talktype-{os.getuid()}"
    if taken == "open directory":
        name.mkdir()
        name.chmod(0o755)  # another user's, or open to all: not private
    elif taken == "file":
        name.write_text("reserved")
    else:
        name.symlink_to(tmp_only / "nowhere")
    assert t.emacs_call("talktype-append", "text")
    directory = emacstext.emacs_text_dir()
    assert directory != name and directory.parent == tmp_only
    assert directory.name.startswith("talktype-")
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert emacstext.emacs_text_dir() == directory  # the same one for the whole run
    assert str(directory) in runs[0][0][-1]
