"""Dictated text reaches emacsclient in a private file, not in its argv (#158).

Other users read process arguments in /proc/<pid>/cmdline; subprocess.run is
replaced by a recorder, so no real emacsclient runs here (the e2e module
runs a real Emacs).
"""

import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pynput")
if not os.environ.get("DISPLAY"):
    pytest.skip("talktype imports pynput, which needs an X display", allow_module_level=True)

import talktype.app as t  # noqa: E402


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
    assert "Köln" not in " ".join(cmd) and "Gr" not in " ".join(cmd)
    (path, (mode, content)), = files.items()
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
