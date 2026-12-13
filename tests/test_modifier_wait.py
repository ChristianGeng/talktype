"""#194: keys wait while the user holds a modifier.

Streaming into Chrome typed with `xdotool type --clearmodifiers` (and
pasted with `xdotool key --clearmodifiers ctrl+v`) while the user held
Alt for Alt+Tab: xdotool sent Alt up, GNOME closed the window switcher,
and the switch failed. Now a key-route write waits until no modifier is
down on a real keyboard, then checks the focus as #181 does.
"""

import os

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_focus_never_taken import REAL_PASTE_TEXT, Log, ran  # noqa: E402
from test_terminal_paste import events, terminal  # noqa: E402,F401

import talktype.app as t  # noqa: E402
from talktype import modifiers  # noqa: E402

ALT_L = 64


class Fingers:
    """The keys the user holds, one set per held_keys() call; the last
    stays. Each call notes how many keys had gone out by then."""

    def __init__(self, log, *held, on_release=None):
        self.log, self.held, self.on_release = log, list(held), on_release
        self.sent_while_held = []

    def __call__(self):
        held = self.held.pop(0) if len(self.held) > 1 else self.held[0]
        if held:
            self.sent_while_held.append(
                [c for c in ran(self.log) if c in ("type", "key")]
            )
        elif self.on_release:
            self.on_release()
            self.on_release = None
        return held


class Clock:
    def __init__(self, step):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


@pytest.fixture
def chrome(terminal, monkeypatch):  # noqa: F811
    """A focused Chrome window, xinput present, waits of 0."""
    monkeypatch.setattr(
        t, "window_classes", lambda w: ("google-chrome", "google-chrome")
    )
    monkeypatch.setattr(t, "paste_text", REAL_PASTE_TEXT)
    monkeypatch.setattr(t, "PASTE_DEBOUNCE_MS", 0)
    monkeypatch.setattr(t, "XINPUT", "xinput")
    monkeypatch.setattr(t, "_modifier_keys", dict(modifiers.FALLBACK))
    monkeypatch.setattr(t, "release_stuck_modifiers", lambda: None)  # tested on its own
    monkeypatch.setattr(t, "MODIFIER_WAIT_S", 0)
    monkeypatch.setattr(t, "modifier_clock", Clock(0.1))
    statuses = []
    monkeypatch.setattr(t, "show_status", lambda *a: statuses.append(a))
    log = Log()
    log.events, log.statuses = terminal, statuses
    return log


def hold(monkeypatch, log, *held, on_release=None):
    fingers = Fingers(log, *held, on_release=on_release)
    monkeypatch.setattr(t, "held_keys", fingers)
    return fingers


@pytest.mark.parametrize("text", [" plain", " schön"])  # typed, pasted
def test_a_held_alt_delays_the_chunk(chrome, monkeypatch, capsys, text):
    fingers = hold(monkeypatch, chrome, {ALT_L}, {ALT_L}, {ALT_L}, set())
    session = t.StreamingSession()
    session.write(text)
    session.stop()
    assert len(fingers.sent_while_held) == 3
    assert all(sent == [] for sent in fingers.sent_while_held)  # nothing while held
    assert [c for c in ran(chrome) if c in ("type", "key")] == (
        ["type"] if text.isascii() else ["key"]
    )
    assert session.route != "none"
    out = capsys.readouterr().out
    assert "[keys] waited 0.4 s for Alt_L to be released" in out
    assert text.strip() not in out  # no text in the log line


def test_released_in_the_same_window_the_text_is_typed_once(chrome, monkeypatch):
    hold(monkeypatch, chrome, {ALT_L}, set())
    session = t.StreamingSession()
    session.write(" eins")
    session.write(" zwei")
    session.stop()
    typed = [e[1] for e in chrome.events if e[0] == "run" and e[1][:2] == ["xdotool", "type"]]
    assert [cmd[-1] for cmd in typed] == [" eins", " zwei"]
    assert session.wrote_any and not getattr(session, "focus_moved", False)


@pytest.mark.parametrize("text", [" plain", " schön"])
def test_released_in_another_window_stops_and_keeps_the_text(chrome, monkeypatch, text):
    # Alt+Tab: Alt is let go once the other window has the focus.
    def switched():
        monkeypatch.setattr(t, "active_window", lambda: b"0x2")

    hold(monkeypatch, chrome, {ALT_L}, {ALT_L}, set(), on_release=switched)
    session = t.StreamingSession()
    session.write(text)
    session.write(" drei")
    session.stop()
    assert [c for c in ran(chrome) if c in ("type", "key", "windowactivate")] == []
    assert session.route == "none"
    assert session.focus_moved  # the re-paste key pastes what is left
    assert chrome.statuses[-1][0] == "⚠️ FOCUS"


def test_without_xinput_nothing_is_waited_for(chrome, monkeypatch):
    monkeypatch.setattr(t, "XINPUT", None)

    def asked():
        raise AssertionError("held_keys() asked without xinput")

    monkeypatch.setattr(t, "held_keys", asked)
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert ran(chrome) == ["type"]


def test_a_key_that_is_no_modifier_is_not_waited_for(chrome, monkeypatch, capsys):
    hold(monkeypatch, chrome, {38})  # "a": the user types, no Alt+Tab
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert ran(chrome) == ["type"]
    assert "waited" not in capsys.readouterr().out


def test_held_past_the_cap_is_taken_as_the_focus_moved(chrome, monkeypatch, capsys):
    monkeypatch.setattr(t, "modifier_clock", Clock(10.0))
    fingers = hold(monkeypatch, chrome, {ALT_L})  # never let go
    session = t.StreamingSession()
    session.write(" plain")
    session.write(" zwei")
    session.stop()
    assert [c for c in ran(chrome) if c in ("type", "key")] == []
    assert len(fingers.sent_while_held) <= 5  # stopped at the cap, not looping
    assert session.route == "none" and session.focus_moved
    assert chrome.statuses[-1][0] == "⚠️ FOCUS"
    lines = [
        line
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("[keys]")
    ]
    assert len(lines) == 1
    assert "Alt_L" in lines[0] and "30" in lines[0]


def test_the_terminal_paste_route_waits_too(terminal, chrome, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        t, "window_classes", lambda w: ("gnome-terminal-server", "gnome-terminal")
    )
    fingers = hold(monkeypatch, chrome, {ALT_L}, set())
    t.paste_into_terminal(" schön")
    assert fingers.sent_while_held == [[]]
    assert ran(chrome)[-1] == "key"


def test_the_final_paste_waits_then_activates(chrome, monkeypatch):
    fingers = hold(monkeypatch, chrome, {ALT_L}, {ALT_L}, set())
    t.paste_text(" schön")
    assert fingers.sent_while_held == [[], []]
    assert ran(chrome) == ["windowactivate", "key"]


def test_the_final_paste_past_the_cap_raises_focus_left(chrome, monkeypatch):
    monkeypatch.setattr(t, "modifier_clock", Clock(10.0))
    hold(monkeypatch, chrome, {ALT_L})
    with pytest.raises(t.FocusLeft):
        t.paste_text(" schön")
    assert [c for c in ran(chrome) if c in ("type", "key", "windowactivate")] == []


def test_a_paste_not_sent_says_focus(chrome, monkeypatch):
    for name in ("beep_error", "set_terminal_title"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.report_unpasted(t.FocusLeft())
    assert chrome.statuses[-1][0] == "⚠️ FOCUS"


def test_the_re_paste_key_past_the_cap_keeps_the_text(chrome, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "take_target", lambda: None)
    monkeypatch.setattr(t, "recovery_rest", None)
    for name in ("beep_success", "beep_error", "set_terminal_title"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    monkeypatch.setattr(t, "history", SimpleNamespace(get_last=lambda: "eins zwei"))
    monkeypatch.setattr(t, "modifier_clock", Clock(10.0))
    hold(monkeypatch, chrome, {ALT_L})
    t.create_recovery_handler("f10")("f10")  # no exception out of the listener
    assert chrome.statuses[-1][0] == "⚠️ FOCUS"


# --- after the review of #195 ---


def test_the_cap_status_names_the_held_key(chrome, monkeypatch):
    monkeypatch.setattr(t, "modifier_clock", Clock(10.0))
    hold(monkeypatch, chrome, {ALT_L})
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert chrome.statuses[-1][1].startswith("Alt_L held for 30 s; the text is in the history")


@pytest.mark.parametrize("option", ["hotkey", "recovery_hotkey", "retry_hotkey", "undo_hotkey"])
def test_a_modifier_bound_as_talktypes_own_key_is_not_waited_for(
    chrome, monkeypatch, capsys, option
):
    # Control_R as a hold-to-talk record key is held the whole recording.
    setattr(t.config, option, "ctrl_r")
    hold(monkeypatch, chrome, {105})  # Control_R
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert ran(chrome) == ["type"]
    assert "waited" not in capsys.readouterr().out


def test_another_modifier_with_an_own_key_is_still_waited_for(chrome, monkeypatch, capsys):
    t.config.hotkey = "XF86Tools"  # an X key name, no modifier
    fingers = hold(monkeypatch, chrome, {ALT_L}, set())
    t.config.recovery_hotkey = "ctrl_r"
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert fingers.sent_while_held == [[]]
    assert "for Alt_L to be released" in capsys.readouterr().out


def test_two_modifiers_are_named_in_one_line(chrome, monkeypatch, capsys):
    hold(monkeypatch, chrome, {ALT_L, 50}, set())  # Alt+Shift+Tab
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[keys]")]
    assert lines == ["[keys] waited 0.2 s for Shift_L+Alt_L to be released"]


def no_answer_after(log, monkeypatch, *held):
    fingers = Fingers(log, *held)

    def keys():
        if len(fingers.held) == 1 and not fingers.held[0]:
            raise t.XTimeout("xinput --query-state: no answer in 2 s")
        return fingers()

    monkeypatch.setattr(t, "held_keys", keys)


def test_x_not_answering_mid_wait_stops_the_stream_as_x11(chrome, monkeypatch):
    no_answer_after(chrome, monkeypatch, {ALT_L}, set())
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert [c for c in ran(chrome) if c in ("type", "key")] == []
    assert session.route == "none"
    assert chrome.statuses[-1][0] == "⚠️ X11"


def test_x_not_answering_mid_wait_sends_no_final_paste(chrome, monkeypatch):
    no_answer_after(chrome, monkeypatch, {ALT_L}, set())
    with pytest.raises(t.XTimeout):
        t.paste_text(" schön")
    assert [c for c in ran(chrome) if c in ("key", "windowactivate")] == []


def test_the_retry_key_past_the_cap_keeps_the_text(chrome, monkeypatch):
    import threading

    added = []
    history = type("History", (), {
        "get_pending_audio": lambda self: b"RIFF" + bytes(64),
        "get_last": lambda self: added[-1] if added else None,
        "add": lambda self, text, raw=None: added.append(text),
        "clear_pending_audio": lambda self: None,
    })()
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "take_target", lambda: None)
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)
    monkeypatch.setattr(t, "api_hosted", lambda: True, raising=False)
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind: "hello world")
    monkeypatch.setattr(t, "threading", threading)  # the retry's own thread
    for name in ("beep_success", "beep_error", "set_terminal_title"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    monkeypatch.setattr(t, "modifier_clock", Clock(10.0))
    hold(monkeypatch, chrome, {ALT_L})
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert [c for c in ran(chrome) if c in ("type", "key", "windowactivate")] == []
    assert added == ["hello world"]  # in the history for the re-paste key
    assert chrome.statuses[-1][0] == "⚠️ FOCUS"
    assert t.state == t.State.IDLE
