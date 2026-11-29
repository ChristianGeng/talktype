"""The final paste: paste_text, the output path when nothing streams.

The clipboard, subprocess calls, the clock and the restore thread are
fakes, so nothing is pasted on the desktop running the tests and no test
waits for the real restore delay; tests/test_terminal_paste_e2e.py pastes
into a real VTE terminal.
"""

import argparse
import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pyperclip
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from talktype import replacements  # noqa: E402
import talktype.app as t  # noqa: E402

BEFORE = "from before the recording"
TEXT = " hello world"
WINDOW = b"0x1"
GNOME_TERMINAL = b'WM_CLASS(STRING) = "gnome-terminal-server", "Gnome-terminal"\n'
FIREFOX = b'WM_CLASS(STRING) = "Navigator", "firefox"\n'


def paste_key(key):
    return ["xdotool", "key", "--clearmodifiers", "--delay", "50", key]


class Desktop:
    """Fake clipboard, xdotool, xprop, clock and threads, with a log of what ran."""

    def __init__(self):
        self.log = []
        self.clipboard = BEFORE
        self.now = 1000.0  # seconds; paste_text reads it as time.time()
        self.wm_class = GNOME_TERMINAL  # xprop's answer, or an exception to raise
        self.run_error = None  # raised by every subprocess.run, if set
        self.returncode = 0
        self.threads = []

    # pyperclip
    def copy(self, text):
        self.log.append(("copy", text))
        self.clipboard = text

    def paste(self):
        self.log.append(("save",))
        return self.clipboard

    # subprocess
    def run(self, cmd, **kw):
        self.log.append(("run", cmd))
        if self.run_error:
            raise self.run_error
        if kw.get("check") and self.returncode:
            raise subprocess.CalledProcessError(self.returncode, cmd)
        return SimpleNamespace(returncode=self.returncode, stdout=b"", stderr=b"")

    def check_output(self, cmd, **kw):
        self.log.append(("check_output", cmd))
        if isinstance(self.wm_class, Exception):
            raise self.wm_class
        return self.wm_class

    # time and threading, as talktype sees them
    def sleep(self, seconds):
        self.log.append(("sleep", seconds))

    def thread(self, target, daemon=None):
        assert daemon  # a restore must never keep TalkType from exiting
        thread = SimpleNamespace(
            target=target, start=lambda: self.threads.append(target)
        )
        return thread

    def restore(self):
        """Run the restore thread paste_text started; the log of that run."""
        (target,) = self.threads
        self.threads.clear()
        start = len(self.log)
        target()
        return self.log[start:]

    def keys(self):
        return [e[1] for e in self.log if e[0] == "run" and e[1][1] == "key"]


@pytest.fixture
def desktop(monkeypatch):
    d = Desktop()
    monkeypatch.setattr(t.pyperclip, "copy", d.copy)
    monkeypatch.setattr(t.pyperclip, "paste", d.paste)
    monkeypatch.setattr(t.subprocess, "run", d.run)
    monkeypatch.setattr(t.subprocess, "check_output", d.check_output)
    clock = SimpleNamespace(time=lambda: d.now, monotonic=lambda: d.now, sleep=d.sleep)
    monkeypatch.setattr(t, "time", clock)
    monkeypatch.setattr(t, "threading", SimpleNamespace(Thread=d.thread))
    monkeypatch.setattr(t, "SYSTEM", "Linux")
    monkeypatch.setattr(t, "target_window", WINDOW)
    monkeypatch.setattr(t, "DEBUG_PASTE", False)
    monkeypatch.setattr(t, "_last_paste_time", 0.0)
    return d


def test_saves_the_clipboard_pastes_and_restores_it_later(desktop):
    t.paste_text(TEXT)

    assert desktop.log == [
        ("save",),
        ("copy", TEXT),
        ("sleep", 0.05),
        ("run", ["xdotool", "windowactivate", "--sync", WINDOW]),
        ("sleep", 0.05),
        ("check_output", ["xprop", "-id", WINDOW, "WM_CLASS"]),
        ("run", paste_key("ctrl+shift+v")),
    ]
    # The restore waits in its own thread, so the window can read the text first.
    assert desktop.clipboard == TEXT
    assert desktop.restore() == [
        ("sleep", pytest.approx(1.0012)),
        ("save",),  # still the pasted text?
        ("copy", BEFORE),
    ]
    assert desktop.clipboard == BEFORE


def test_a_clipboard_changed_before_the_restore_is_kept(desktop):
    t.paste_text(TEXT)
    desktop.clipboard = "cut by the user meanwhile"

    assert ("copy", BEFORE) not in desktop.restore()
    assert desktop.clipboard == "cut by the user meanwhile"


@pytest.mark.parametrize("length, delay", [(10, 1.001), (15_000, 2.5), (100_000, 3.0)])
def test_the_restore_waits_longer_for_long_texts(desktop, length, delay):
    t.paste_text("x" * length)

    assert desktop.restore()[0] == ("sleep", pytest.approx(delay))


def test_a_terminal_gets_ctrl_shift_v(desktop):
    desktop.wm_class = GNOME_TERMINAL
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,  # a crash is not the known bug
    reason="is_terminal_window matches 'st' in 'WM_CLASS(STRING)' (#110)",
)
def test_a_browser_gets_ctrl_v(desktop):
    desktop.wm_class = FIREFOX
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+v")]


def test_a_window_xprop_cannot_read_gets_ctrl_v(desktop):
    desktop.wm_class = subprocess.CalledProcessError(1, "xprop")
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+v")]


def test_without_a_target_window_nothing_is_focused_and_ctrl_v_goes_out(
    desktop, monkeypatch
):
    monkeypatch.setattr(t, "target_window", None)
    t.paste_text(TEXT)

    ran = [entry[1][:2] for entry in desktop.log if entry[0] in ("run", "check_output")]
    assert ran == [["xdotool", "key"]]  # no windowactivate, no xprop
    assert desktop.keys() == [paste_key("ctrl+v")]


def test_a_second_paste_within_the_debounce_is_dropped(desktop):
    t.paste_text(TEXT)
    desktop.log.clear()
    desktop.now += (t.PASTE_DEBOUNCE_MS - 1) / 1000
    t.paste_text(" again")

    assert desktop.log == []
    assert desktop.clipboard == TEXT


def test_a_paste_after_the_debounce_goes_out(desktop):
    t.paste_text(TEXT)
    desktop.now += (t.PASTE_DEBOUNCE_MS + 1) / 1000
    t.paste_text(" again")

    assert desktop.keys() == [paste_key("ctrl+shift+v")] * 2
    assert desktop.clipboard == " again"


def test_a_dropped_paste_does_not_extend_the_debounce(desktop):
    t.paste_text(TEXT)
    desktop.now += 0.4
    t.paste_text(" dropped")
    desktop.now += 0.2  # 600 ms after the first paste, 200 ms after the dropped one
    t.paste_text(" again")

    assert [e[1] for e in desktop.log if e[0] == "copy"] == [TEXT, " again"]


def test_debounce_false_pastes_every_time(desktop):
    for text in (" one", " two", " three"):
        t.paste_text(text, debounce=False)

    assert len(desktop.keys()) == 3
    assert [e[1] for e in desktop.log if e[0] == "copy"] == [" one", " two", " three"]


def test_restore_clipboard_false_leaves_the_text_on_the_clipboard(desktop):
    t.paste_text(TEXT, restore_clipboard=False)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]
    assert desktop.threads == []
    assert desktop.clipboard == TEXT


def test_an_unreadable_clipboard_still_pastes_and_restores_nothing(
    desktop, monkeypatch
):
    def unreadable():
        raise pyperclip.PyperclipException("no xclip")

    monkeypatch.setattr(t.pyperclip, "paste", unreadable)
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]
    assert desktop.threads == []


def test_an_empty_clipboard_is_restored_empty(desktop):
    desktop.clipboard = ""
    t.paste_text(TEXT)

    assert desktop.restore()[-1] == ("copy", "")
    assert desktop.clipboard == ""


def test_without_xclip_the_paste_raises_before_any_key(desktop, monkeypatch):
    def no_xclip(text):
        raise pyperclip.PyperclipException("no xclip, xsel or wl-copy")

    monkeypatch.setattr(t.pyperclip, "copy", no_xclip)
    with pytest.raises(pyperclip.PyperclipException):
        t.paste_text(TEXT)

    assert desktop.keys() == []
    assert desktop.threads == []


def test_without_xdotool_the_paste_raises_and_leaves_the_text_to_paste_by_hand(
    desktop,
):
    """The focus failure is ignored; the missing key command is not.

    The clipboard is not restored, so the text is still there for Ctrl+V.
    """
    desktop.run_error = FileNotFoundError("xdotool")
    with pytest.raises(FileNotFoundError):
        t.paste_text(TEXT)

    runs = [entry[1][:2] for entry in desktop.log if entry[0] == "run"]
    assert runs == [["xdotool", "windowactivate"], ["xdotool", "key"]]
    assert desktop.threads == []
    assert desktop.clipboard == TEXT


def test_a_failing_xdotool_is_ignored_and_the_clipboard_restored(desktop):
    desktop.returncode = 1
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]
    assert desktop.restore()[-1] == ("copy", BEFORE)


@pytest.mark.parametrize(
    "system, hotkey",
    [
        ("Darwin", (("command", "v"), {"interval": 0.05})),
        ("Windows", (("ctrl", "v"), {})),
    ],
)
def test_macos_and_windows_paste_through_pyautogui(
    desktop, monkeypatch, system, hotkey
):
    pressed = []
    fake = SimpleNamespace(hotkey=lambda *keys, **kw: pressed.append((keys, kw)))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(t, "SYSTEM", system)
    monkeypatch.setattr(t, "target_window", None)
    t.paste_text(TEXT)

    assert pressed == [hotkey]
    assert desktop.keys() == []
    assert desktop.restore()[-1] == ("copy", BEFORE)


def fail(desktop, monkeypatch, tool):
    """Make the next paste fail as it does without xclip or without xdotool."""
    if tool == "xdotool":
        desktop.run_error = FileNotFoundError("xdotool")
        return

    def no_xclip(text):
        raise pyperclip.PyperclipException("xclip")

    monkeypatch.setattr(t.pyperclip, "copy", no_xclip)


@pytest.mark.parametrize("tool", ["xclip", "xdotool"])
def test_a_paste_that_failed_does_not_block_the_next_one(desktop, monkeypatch, tool):
    fail(desktop, monkeypatch, tool)
    with pytest.raises((pyperclip.PyperclipException, FileNotFoundError)):
        t.paste_text(TEXT)
    monkeypatch.setattr(t.pyperclip, "copy", desktop.copy)  # the tool is back
    desktop.run_error = None
    desktop.log.clear()
    desktop.now += 0.1  # within the debounce of the failed paste
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]
    assert ("copy", TEXT) in desktop.log


class History:
    """TranscriptionHistory with a recording kept for the retry key."""

    def __init__(self):
        self.pending = b"RIFF"
        self.entries = []

    def clear_pending_audio(self):
        self.pending = None

    def add(self, text, raw=None):
        self.entries.append(text)


@pytest.mark.parametrize("tool", ["xclip", "xdotool"])
def test_a_failed_final_paste_shows_failed_and_keeps_the_audio_for_retry(
    desktop, monkeypatch, tool
):
    fail(desktop, monkeypatch, tool)
    history, shown = History(), []
    config = argparse.Namespace(
        api=None, final_engine="whisper", language="en", hotkey="f9"
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "state", t.State.TRANSCRIBING)
    monkeypatch.setattr(t, "replacer", replacements.Replacer({}))
    monkeypatch.setattr(t, "transcribe", lambda audio, **kw: "hello world")
    monkeypatch.setattr(
        t, "show_status", lambda status, detail="": shown.append((status, detail))
    )
    for name in ("set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.transcribe_and_paste(np.zeros(t.SAMPLE_RATE, np.float32))

    assert shown[0] == ("❌ FAILED", tool)  # the paste's error, not another
    assert history.pending == b"RIFF"  # the retry key can paste it again
    assert history.entries == []
    assert t.state == t.State.IDLE
