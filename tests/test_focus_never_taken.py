"""#181: a streamed dictation never takes the focus back from the user.

Before, every pasted chunk (in a browser: each chunk with an umlaut)
activated the recording's window, and the first write after the stop
did too (#92), so the user could not switch away while dictating.
"""

import os

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_terminal_paste import events, terminal  # noqa: E402,F401

import talktype.app as t  # noqa: E402

REAL_PASTE_TEXT = t.paste_text  # before the events fixture replaces it


@pytest.fixture
def browser(terminal, monkeypatch):  # noqa: F811
    """A focused Chrome window, auto mode, the real paste_text()."""
    monkeypatch.setattr(
        t, "window_classes", lambda w: ("google-chrome", "google-chrome")
    )
    monkeypatch.setattr(t, "paste_text", REAL_PASTE_TEXT)
    monkeypatch.setattr(t, "PASTE_DEBOUNCE_MS", 0)
    statuses = []
    monkeypatch.setattr(t, "show_status", lambda *a: statuses.append(a))
    log = Log(terminal)
    log.statuses = statuses
    log.events = terminal
    return log


class Log(list):
    """The events (a live view is not needed: read through .events)."""


def ran(log):
    """The xdotool subcommands run, in order."""
    return [e[1][1] for e in log.events if e[0] == "run" and e[1][0] == "xdotool"]


@pytest.mark.parametrize("text", [" schön", " plain"])  # pasted, typed
def test_a_streamed_chunk_never_activates_the_window(browser, text):  # noqa: F811
    session = t.StreamingSession()
    session.write(text)
    session.stop()
    assert "windowactivate" not in ran(browser)
    assert session.wrote_any


@pytest.mark.parametrize("text", [" schön", " plain"])
def test_a_chunk_after_the_focus_moved_is_not_written(browser, monkeypatch, text):  # noqa: F811
    session = t.StreamingSession()
    session.write(" eins")
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")  # the user switched away
    before = len(ran(browser))
    session.write(text)
    session.write(" drei")
    session.stop()
    assert ran(browser)[before:] == []  # no activation, no keys
    assert session.route == "none"
    assert browser.statuses and browser.statuses[-1][0] == "⚠️ FOCUS"


def test_a_pasted_chunk_whose_focus_moves_after_the_copy_sends_no_keys(
    browser, monkeypatch  # noqa: F811
):
    # The check comes last, just before Ctrl+V, as terminal-paste's does.
    focus = {"active": b"0x1"}
    monkeypatch.setattr(t, "active_window", lambda: focus["active"])
    real_copy = t.clipboard_copy

    def copy_then_switch(text):
        real_copy(text)
        focus["active"] = b"0x2"  # the user switches while xclip takes it

    monkeypatch.setattr(t, "clipboard_copy", copy_then_switch)
    session = t.StreamingSession()
    session.write(" schön")
    session.stop()
    assert "windowactivate" not in ran(browser)
    assert "key" not in ran(browser)
    assert session.route == "none"


def test_a_late_write_after_the_stop_does_not_take_the_focus(browser, monkeypatch):  # noqa: F811
    t.config.stream_output = "type"
    session = t.StreamingSession()
    session.write(" eins")
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")  # the user moved on
    session.late = True
    session.write(" zwei")
    session.stop()
    assert ran(browser) == ["type"]  # only " eins"
    assert session.route == "none"
    assert browser.statuses[-1][0] == "⚠️ FOCUS"


def test_a_late_write_with_the_focus_kept_is_written(browser):  # noqa: F811
    t.config.stream_output = "type"
    session = t.StreamingSession()
    session.write(" eins")
    session.late = True
    session.write(" zwei")
    session.stop()
    assert ran(browser) == ["type", "type"]
    assert session.route == "type"


def test_the_focus_status_names_the_re_paste_key(browser):  # noqa: F811
    t.config.recovery_hotkey = "f10"
    assert "F10" in t.focus_moved_detail()
    t.config.recovery_hotkey = None
    assert "history" in t.focus_moved_detail()


def test_the_final_paste_still_activates_the_window(browser, monkeypatch):  # noqa: F811
    # Not streamed: the one paste the user asked for keeps its behaviour.
    t.paste_text(" schön")
    assert ran(browser)[0] == "windowactivate"


def test_a_timed_out_focus_check_is_x11_not_focus(browser, monkeypatch):  # noqa: F811
    session = t.StreamingSession()

    def no_answer():
        raise t.XTimeout("xdotool getactivewindow: no answer in 2 s")

    monkeypatch.setattr(t, "active_window", no_answer)
    session.write(" schön")
    session.stop()
    assert session.route == "none"
    assert browser.statuses[-1][0] == "⚠️ X11"
