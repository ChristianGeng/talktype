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
import threading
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
        self.hang = ()  # xdotool subcommands or xprop that never answer
        self.timeouts = []  # the timeout of every run and check_output

    def answer(self, cmd, kw):
        self.timeouts.append(kw.get("timeout"))
        if cmd[0] == "xprop" and "xprop" in self.hang or cmd[1] in self.hang:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    # pyperclip
    def copy(self, text):
        self.log.append(("copy", text))
        self.clipboard = text

    def paste(self):
        self.log.append(("save",))
        return self.clipboard

    # subprocess
    def run(self, cmd, **kw):
        self.log.append(("run", cmd if kw.get("input") is None else cmd + ["<stdin>", kw["input"].decode()]))  # typed text goes to stdin
        self.answer(cmd, kw)
        if self.run_error:
            raise self.run_error
        if kw.get("check") and self.returncode:
            raise subprocess.CalledProcessError(self.returncode, cmd)
        return SimpleNamespace(returncode=self.returncode, stdout=b"", stderr=b"")

    def check_output(self, cmd, **kw):
        self.log.append(("check_output", cmd))
        self.answer(cmd, kw)
        if isinstance(self.wm_class, Exception):
            raise self.wm_class
        return self.wm_class

    # time and threading, as talktype sees them
    def sleep(self, seconds):
        self.log.append(("sleep", seconds))

    def thread(self, target, daemon=None, name=None):
        assert daemon  # a restore must never keep TalkType from exiting
        assert name == t.CLIPBOARD_RESTORE_THREAD  # conftest waits for it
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
        ("check_output", ["xprop", "-id", WINDOW, "WM_CLASS"]),  # xterm? (#121)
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

    def get_last(self):
        return self.entries[-1] if self.entries else None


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
    monkeypatch.setattr(t, "transcribe", lambda audio, **kw: t.Transcript("hello world"))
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


# === an X server that doesn't answer (#117) ===


def test_every_paste_call_has_a_timeout(desktop):
    t.paste_text(TEXT)

    assert len(desktop.timeouts) == 4  # xprop (#121), windowactivate, xprop, key
    assert set(desktop.timeouts) == {t.X_TIMEOUT_S}


@pytest.mark.parametrize("hung", ["windowactivate", "xprop", "key"])
def test_a_paste_without_an_answer_from_x_raises(desktop, hung):
    """windowactivate: the window manager never confirmed, the focus may be
    on another application. xprop: Ctrl+V or Ctrl+Shift+V would be a guess."""
    desktop.hang = (hung,)
    with pytest.raises(t.XTimeout):
        t.paste_text(TEXT)

    if hung != "key":
        assert desktop.keys() == []
    assert desktop.threads == []  # the text stays on the clipboard


def test_a_paste_x_timed_out_does_not_block_the_next_one(desktop):
    desktop.hang = ("windowactivate",)
    with pytest.raises(t.XTimeout):
        t.paste_text(TEXT)
    desktop.hang = ()
    desktop.now += 0.1  # within the debounce of the failed paste
    t.paste_text(TEXT)

    assert desktop.keys() == [paste_key("ctrl+shift+v")]


@pytest.fixture
def final(desktop, monkeypatch):
    """The final paste of a dictation, with its history and statuses."""
    history, shown = History(), []
    config = argparse.Namespace(
        api=None, final_engine="whisper", language="en", hotkey="f9"
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "state", t.State.TRANSCRIBING)
    monkeypatch.setattr(t, "replacer", replacements.Replacer({}))
    monkeypatch.setattr(t, "transcribe", lambda audio, **kw: t.Transcript("hello world"))
    monkeypatch.setattr(
        t, "show_status", lambda status, detail="": shown.append((status, detail))
    )
    beeps = []
    monkeypatch.setattr(t, "beep_success", lambda: beeps.append("success"))
    monkeypatch.setattr(t, "beep_error", lambda: beeps.append("error"))
    monkeypatch.setattr(t, "set_terminal_title", lambda *a: None)
    return SimpleNamespace(history=history, shown=shown, beeps=beeps)


def test_a_final_paste_x_timed_out_keeps_the_text_for_the_re_paste_key(
    desktop, final, monkeypatch
):
    wrote = []
    monkeypatch.setattr(t.last_dictation, "wrote", lambda *a: wrote.append(a))
    desktop.hang = ("windowactivate",)
    t.transcribe_and_paste(np.zeros(t.SAMPLE_RATE, np.float32))

    assert desktop.keys() == []
    assert final.history.entries == ["hello world"]
    assert final.history.pending is None  # the text is kept, not the audio
    assert final.shown[0] == (
        "⚠️ NOT WRITTEN",
        "No answer from X; the text is in the history",
    )
    assert final.beeps == ["error"]
    assert wrote == []  # the undo key has nothing to remove
    assert t.state == t.State.IDLE


def test_the_re_paste_key_survives_x_timing_out(desktop, final, monkeypatch):
    final.history.get_last = lambda: "hello world"
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: WINDOW)
    desktop.hang = ("windowactivate",)
    t.create_recovery_handler("f11")("f11")  # no exception into the key listener

    assert desktop.keys() == []
    assert final.shown == [
        ("⚠️ NOT WRITTEN", "No answer from X; the text is in the history")
    ]
    assert final.beeps == ["error"]


def test_a_retry_x_timed_out_keeps_the_text_for_the_re_paste_key(
    desktop, final, monkeypatch
):
    final.history.get_pending_audio = lambda: final.history.pending
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: WINDOW)
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind: "hello world")
    monkeypatch.setattr(t, "threading", threading)  # the retry's own thread
    desktop.hang = ("windowactivate",)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)

    assert desktop.keys() == []
    assert final.history.entries == ["hello world"]
    assert final.history.pending == b"RIFF"  # kept, in case the history can't store it
    assert final.shown[-1] == (
        "⚠️ NOT WRITTEN",
        "No answer from X; the text is in the history",
    )
    assert t.state == t.State.IDLE


def test_a_streamed_chunk_x_timed_out_gets_the_clipboard_back(desktop):
    """A one-off paste of a streamed chunk (type-or-paste): the history has
    the text, so the user's clipboard comes back as after a paste."""
    desktop.hang = ("windowactivate",)
    with pytest.raises(t.XTimeout):
        t.paste_text(TEXT, debounce=False, keep_on_failure=False)

    assert desktop.keys() == []
    assert desktop.restore()[-1] == ("copy", BEFORE)
    assert desktop.clipboard == BEFORE


def test_retries_x_timed_out_add_the_text_once(desktop, final, monkeypatch):
    final.history.get_pending_audio = lambda: final.history.pending
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: WINDOW)
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind: "hello world")
    monkeypatch.setattr(t, "threading", threading)
    desktop.hang = ("windowactivate",)
    for _ in range(3):  # X still stuck: the user presses retry again
        t.create_retry_handler("scroll_lock")("scroll_lock").join(5)

    assert final.history.entries == ["hello world"]
    assert final.history.pending == b"RIFF"


# === a restore still waiting when the next paste comes (#119) ===


def run_restores(desktop):
    """Run the restore threads started so far, oldest first."""
    targets, desktop.threads[:] = list(desktop.threads), []
    for target in targets:
        target()


def test_two_pastes_within_the_delay_restore_the_users_clipboard(desktop):
    """The re-paste or retry key right after a dictation: the second paste
    must not save the first dictation as "the clipboard from before"."""
    t.paste_text(TEXT)
    desktop.now += 1  # past the debounce, within the restore delay
    t.paste_text(" again")

    run_restores(desktop)  # the first one is cancelled, the second restores
    assert desktop.clipboard == BEFORE
    assert [e for e in desktop.log if e[0] == "copy"] == [
        ("copy", TEXT), ("copy", " again"), ("copy", BEFORE)
    ]


def test_a_cancelled_restore_writes_nothing_even_if_it_runs_last(desktop):
    t.paste_text(TEXT)
    desktop.now += 1
    t.paste_text(" again")
    first, second = desktop.threads
    desktop.threads.clear()
    second()
    assert desktop.clipboard == BEFORE
    desktop.clipboard = "copied by the user afterwards"
    first()  # the late thread of the first paste
    assert desktop.clipboard == "copied by the user afterwards"


def test_a_clipboard_copied_between_two_pastes_is_the_one_restored(desktop):
    t.paste_text(TEXT)
    desktop.clipboard = "copied by the user"
    desktop.now += 1
    t.paste_text(" again")

    run_restores(desktop)
    assert desktop.clipboard == "copied by the user"


def test_a_session_saving_the_clipboard_takes_over_a_waiting_restore(desktop):
    """A paste-route recording started within the delay: its saved clipboard
    is the user's, and no restore lands between a chunk's copy and Ctrl+V."""
    t.paste_text(TEXT)
    assert t.save_clipboard("terminal-paste") == BEFORE
    desktop.clipboard = " a streamed chunk"  # copied, Ctrl+V pending
    run_restores(desktop)
    assert desktop.clipboard == " a streamed chunk"


def test_a_session_restore_is_taken_over_by_the_next_paste(desktop):
    """A dictation pasted within CLIPBOARD_RESTORE_S of a streamed one."""
    session = SimpleNamespace(clipboard=BEFORE)
    desktop.clipboard = " the last chunk"
    t.StreamingSession.restore_clipboard(session)
    t.paste_text(TEXT)

    session_restore, paste_restore = desktop.threads
    desktop.threads.clear()
    session_restore()  # its delay ends while the window reads TEXT
    assert desktop.clipboard == TEXT
    paste_restore()
    assert desktop.clipboard == BEFORE


def test_a_paste_that_restores_nothing_leaves_a_waiting_restore_alone(desktop):
    """paste mode's chunks: the session restores once, at its end."""
    t.paste_text(TEXT)
    desktop.now += 1
    t.paste_text(" chunk", restore_clipboard=False, debounce=False)

    run_restores(desktop)
    assert desktop.clipboard == " chunk"  # not the paste's text any more: kept


def test_a_paste_whose_copy_fails_leaves_the_waiting_restore_in_place(desktop, monkeypatch):
    """The second clipboard write fails before changing anything: the first
    dictation is still there, and the user's clipboard must still come back."""
    t.paste_text(TEXT)
    desktop.now += 1

    def broken(text):
        raise pyperclip.PyperclipException("xclip died")

    monkeypatch.setattr(t.pyperclip, "copy", broken)
    with pytest.raises(pyperclip.PyperclipException):
        t.paste_text(" again")
    monkeypatch.setattr(t.pyperclip, "copy", desktop.copy)

    run_restores(desktop)  # the first is cancelled, the rescheduled one restores
    assert desktop.clipboard == BEFORE


def test_an_unreadable_clipboard_with_a_restore_waiting_keeps_the_saved_one(
    desktop, monkeypatch
):
    t.paste_text(TEXT)
    desktop.now += 1

    def unreadable():
        raise pyperclip.PyperclipException("no xclip for a moment")

    monkeypatch.setattr(t.pyperclip, "paste", unreadable)
    assert t.take_clipboard() == BEFORE


def test_a_session_restore_taken_over_after_a_copy_restores_the_old_clipboard(desktop):
    """A session's restore writes in any case (as before #119), so the
    paste that takes it over restores the clipboard from before the
    recording, even over text copied in between. Pinned, not wanted:
    the session doesn't know which chunk is on the clipboard."""
    t.StreamingSession.restore_clipboard(SimpleNamespace(clipboard=BEFORE))
    desktop.clipboard = "copied by the user"
    t.paste_text(TEXT)

    run_restores(desktop)
    assert desktop.clipboard == BEFORE


# === xterm and urxvt: typed, not pasted (#121) ===

XTERM = b'WM_CLASS(STRING) = "xterm", "XTerm"\n'
URXVT = b'WM_CLASS(STRING) = "urxvt", "URxvt"\n'


def typed(text):
    return ["xdotool", "type", "--clearmodifiers", "--delay", "4", "--file", "-",
            "<stdin>", text]


@pytest.mark.parametrize("wm_class", [XTERM, URXVT])
def test_the_final_text_is_typed_into_xterm_and_urxvt(desktop, wm_class):
    """Neither pastes on Ctrl+Shift+V (nor Ctrl+V: a literal ^V)."""
    desktop.wm_class = wm_class
    t.paste_text(" grüße aus Köln")

    assert desktop.keys() == []
    assert ("run", typed(" grüße aus Köln")) in desktop.log
    assert desktop.log.index(("run", ["xdotool", "windowactivate", "--sync", WINDOW])) < (
        desktop.log.index(("run", typed(" grüße aus Köln")))
    )
    # the clipboard is never touched, so nothing to restore
    assert not [e for e in desktop.log if e[0] in ("save", "copy")]
    assert desktop.threads == []
    assert desktop.clipboard == BEFORE


def test_typing_gets_more_time_for_a_longer_text(desktop):
    desktop.wm_class = XTERM
    t.paste_text(TEXT)

    assert desktop.timeouts[-1] == t.X_TIMEOUT_S + t.X_TYPE_S * len(TEXT)


@pytest.mark.parametrize(
    "text", [" first line\nls -la", " line\r", " a\tb", " esc\x1b:q", " del\x7f"]
)
def test_a_control_character_is_never_typed_into_a_terminal(desktop, text):
    """Typed, a line break would be Return and run the line in a shell, a
    tab would complete, Escape would reach the program."""
    desktop.wm_class = XTERM
    t.paste_text(text)

    assert not [e for e in desktop.log if e[0] == "run" and e[1][1] == "type"]
    assert ("copy", text) in desktop.log


@pytest.mark.parametrize(
    "wm_class",
    [
        GNOME_TERMINAL,
        FIREFOX,
        b'WM_CLASS(STRING) = "xterm-like", "Lxterminal"\n',  # exact names only
    ],
)
def test_other_windows_still_paste(desktop, wm_class):
    desktop.wm_class = wm_class
    t.paste_text(TEXT)

    assert not [e for e in desktop.log if e[0] == "run" and e[1][1] == "type"]
    assert len(desktop.keys()) == 1


def test_typing_without_an_answer_from_x_raises(desktop):
    desktop.wm_class = XTERM
    desktop.hang = ("type",)
    with pytest.raises(t.XTimeout):
        t.paste_text(TEXT)
    assert desktop.clipboard == BEFORE and desktop.threads == []


def test_only_linux_types(desktop, monkeypatch):
    desktop.wm_class = XTERM
    monkeypatch.setattr(t, "SYSTEM", "Darwin")
    assert not t.types_instead(WINDOW, TEXT)


def test_a_streamed_non_ascii_chunk_is_typed_into_xterm(desktop, monkeypatch):
    """auto's type-or-paste route pastes such a chunk: in xterm it is typed."""
    desktop.wm_class = XTERM
    monkeypatch.setattr(t, "config", SimpleNamespace(stream_output="auto"))
    monkeypatch.setattr(t, "active_window", lambda: WINDOW)  # still focused (#181)
    t.stream_write(" Grüße", "type-or-paste")

    assert ("run", typed(" Grüße")) in desktop.log
    assert desktop.keys() == []


def test_typing_leaves_a_waiting_restore_alone(desktop):
    """A paste right before: its restore still brings the clipboard back."""
    desktop.wm_class = GNOME_TERMINAL
    t.paste_text(TEXT)
    desktop.wm_class = XTERM
    desktop.now += 1
    t.paste_text(" typed")

    run_restores(desktop)
    assert desktop.clipboard == BEFORE


def test_the_typed_text_is_not_in_xdotools_arguments(desktop):
    """Other local users can read a process's arguments in /proc."""
    desktop.wm_class = XTERM
    t.paste_text(" a private sentence")

    (argv,) = [e[1] for e in desktop.log if e[0] == "run" and e[1][1] == "type"]
    arguments = argv[: argv.index("<stdin>")]
    assert not any("private" in a for a in arguments)
    assert argv[argv.index("<stdin>") + 1] == " a private sentence"


def test_typed_text_is_encoded_as_an_argument_would_be(desktop, monkeypatch):
    """xdotool decodes stdin with the locale's encoding, as its arguments:
    a Latin-1 locale must get Latin-1 bytes, not UTF-8."""
    desktop.wm_class = XTERM
    sent = []
    monkeypatch.setattr(t.os, "fsencode", lambda text: sent.append(text) or text.encode())
    t.paste_text(" Grüße")

    assert sent == [" Grüße"] * 2  # checked in types_instead(), then typed


def test_a_text_the_locale_cannot_encode_is_pasted(desktop, monkeypatch):
    """"€" in a Latin-1 locale: os.fsencode raises before xdotool runs, and
    the dictation would reach neither the window nor the history."""
    desktop.wm_class = XTERM

    def latin1(text):
        return text.encode("latin-1")

    monkeypatch.setattr(t.os, "fsencode", latin1)
    t.paste_text(" 10 €")

    assert not [e for e in desktop.log if e[0] == "run" and e[1][1] == "type"]
    assert ("copy", " 10 €") in desktop.log
