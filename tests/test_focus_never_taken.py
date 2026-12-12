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


# --- the re-paste key after a focus stop pastes only the rest ---

from types import SimpleNamespace  # noqa: E402

from talktype import streaming  # noqa: E402


@pytest.mark.parametrize(
    "written, text, rest",
    [
        (" eins zwei", "eins zwei drei vier", "drei vier"),
        (" Eins, zwei", "eins zwei. Drei", "Drei"),  # case and punctuation aside
        (" eins zwei", "eins zwei", ""),  # all of it was written
        ("", "eins zwei", "eins zwei"),
        (" eins drei", "eins zwei drei", None),  # not a prefix: can't tell
        (" eins zwei drei", "eins zwei", None),
    ],
)
def test_rest_after_what_was_written(written, text, rest):
    assert streaming.rest_after(written, text) == rest


def stopped_session(browser, monkeypatch):  # noqa: F811
    """A session that typed " eins zwei", then lost the focus at " drei"."""
    t.config.stream_output = "type"
    session = t.StreamingSession()
    session.write(" eins zwei")
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")
    session.write(" drei")
    session.stop()
    return session


@pytest.fixture
def recovery(browser, monkeypatch):  # noqa: F811
    """The re-paste key with a history whose last entry is the dictation."""
    pasted = []
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "take_target", lambda: None)
    monkeypatch.setattr(t, "write_text", lambda text: pasted.append(text) or "paste")
    for name in ("beep_success", "beep_error", "set_terminal_title"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    monkeypatch.setattr(t, "recovery_rest", None)

    def press(last):
        monkeypatch.setattr(t, "history", SimpleNamespace(get_last=lambda: last))
        t.create_recovery_handler("f10")("f10")
        return pasted

    return press


def test_after_a_focus_stop_the_re_paste_key_pastes_the_rest(browser, monkeypatch, recovery):  # noqa: F811
    session = stopped_session(browser, monkeypatch)
    t.note_unwritten_rest(session, "eins zwei drei vier")
    assert recovery("eins zwei drei vier") == [" drei vier"]
    assert any("rest" in " ".join(s) for s in browser.statuses)


def test_without_a_focus_stop_the_re_paste_key_pastes_the_whole_text(browser, recovery):  # noqa: F811
    t.config.stream_output = "type"
    session = t.StreamingSession()
    session.write(" eins zwei")
    session.stop()
    t.note_unwritten_rest(session, "eins zwei")
    assert recovery("eins zwei") == [" eins zwei"]


def test_a_newer_history_entry_is_pasted_whole(browser, monkeypatch, recovery):  # noqa: F811
    session = stopped_session(browser, monkeypatch)
    t.note_unwritten_rest(session, "eins zwei drei vier")
    assert recovery("something newer") == [" something newer"]


def test_the_history_keeps_the_whole_text(browser, monkeypatch):  # noqa: F811
    session = stopped_session(browser, monkeypatch)
    saved = []
    monkeypatch.setattr(
        t,
        "history",
        SimpleNamespace(
            add=lambda text, raw=None: saved.append(text),
            clear_pending_audio=lambda: None,
            save_pending_audio=lambda wav: None,
        ),
    )
    session.typed = ["eins", "zwei"]  # what the passes typed
    monkeypatch.setattr(
        t, "transcribe", lambda audio, **kw: t.Transcript("eins zwei drei vier", hosted=False)
    )
    monkeypatch.setattr(t, "record_dictation", lambda *a: None)
    import numpy as np

    t.transcribe_and_paste(np.zeros(16000, np.float32), session)
    assert saved and saved[-1].endswith("drei vier") and "eins" in saved[-1]
    assert t.recovery_rest is not None and t.recovery_rest[1].endswith("drei vier")
    assert not t.recovery_rest[1].startswith("eins")


# --- review on #182 ---


def test_no_window_id_is_not_a_focus_move(browser, monkeypatch):  # noqa: F811
    # take_target() may get no id (no EWMH window manager): the focus can't
    # have moved away from a window nobody knows.
    monkeypatch.setattr(t, "target_window", None)
    monkeypatch.setattr(t, "active_window", lambda: b"0x5")  # some window has the focus
    assert not t.focus_left(None)
    session = t.StreamingSession()
    session.write(" plain")
    session.stop()
    assert session.route != "none" and session.wrote_any


def test_paste_mode_stops_on_a_focus_move_and_leaves_the_clipboard_to_the_session(
    browser, monkeypatch  # noqa: F811
):
    t.config.stream_output = "paste"
    session = t.StreamingSession()
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")
    session.write(" schön")
    session.stop()
    pending = t._pending_clipboard  # what the stopped paste left scheduled
    assert "key" not in ran(browser) and "windowactivate" not in ran(browser)
    assert session.route == "none"
    # Paste mode saved nothing per chunk: the stopped paste schedules no
    # restore of its own; the session's one restore brings the text back.
    assert pending is None or pending[1] is not None


def test_a_cloud_sessions_paste_thread_stops_on_a_focus_move(browser, monkeypatch):  # noqa: F811
    # Nemotron and the cloud sessions write from their own thread through
    # StreamingSession.write: the same stop, status and route.
    monkeypatch.setattr(t.NemotronSession, "_run", lambda self: None)  # no model
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")
    session = t.NemotronSession()
    session._queue.put(" schön")
    session._queue.put(" drei")
    session._queue.put(None)
    session._paster.join(5)
    assert session.route == "none" and session.focus_moved
    assert "key" not in ran(browser) and "windowactivate" not in ran(browser)
    assert [s[0] for s in browser.statuses].count("⚠️ FOCUS") == 1
