"""Gemini session (#175): ACTIVITY_END next to a final writes no text twice,
and one route decision for typing interim words, made on the paste thread
outside the lock."""

import os
import threading

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip("talktype imports pynput, which needs an X display", allow_module_level=True)

from test_gemini_session import TURN, api  # noqa: E402,F401
from test_gemini_session import final as sfinal  # noqa: E402
from test_gemini_session import interim as sinterim  # noqa: E402
from test_gemini_voice_activity import with_activity  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import typed  # noqa: E402
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

import talktype.app as t  # noqa: E402


@pytest.mark.parametrize("typing", [True, False])
def test_an_activity_end_next_to_a_final_writes_no_text_twice(api, typing):
    api.env.config.gemini_type_interim = typing
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(sinterim("front"))
    if typing:
        wait_for(lambda: session._transcript.type_interim)
    api.conn.push(sinterim("front left"), sinterim("front left"))
    if typing:  # typed ahead, the agreed last word too (#179)
        wait_for(lambda: session._transcript.turn_words == ["front", "left"])
    api.conn.push(with_activity(sfinal("front left")))
    wait_for(lambda: typed(api) == " front left")
    api.conn.at_end = [sfinal("rear"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " front left rear"
    assert not session.uncertain_end


def test_the_route_is_decided_on_the_paste_thread_outside_the_lock(api, monkeypatch):
    api.env.config.gemini_type_interim = True
    session = t.GeminiRealtimeSession()
    seen = []

    def choose():
        seen.append((threading.current_thread() is session._paster, session._changed._is_owned()))
        return "type"

    monkeypatch.setattr(t, "choose_route", choose)
    add_audio()
    api.conn.push(sinterim("a"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(sinterim("a b"), sinterim("a b c"))
    wait_for(lambda: typed(api) == " a b")
    assert seen == [(True, False)]  # once, on the paste thread, no lock held
    api.conn.at_end = [sfinal("a b c"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " a b c" and session._hint == "type"


def test_the_one_decision_is_the_route_the_first_write_takes(api, monkeypatch):
    api.env.config.gemini_type_interim = True
    routes = iter(["type", "emacs", "none"])
    monkeypatch.setattr(t, "choose_route", lambda: next(routes))
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(sinterim("a"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(sinterim("a b"), sinterim("a b c"))
    wait_for(lambda: typed(api) == " a b")
    assert session.route == "type"  # no second choose_route() call
    api.conn.at_end = [sfinal("a b c"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " a b c"


@pytest.mark.parametrize("route, types", [("type", True), ("emacs", False), ("none", False)])
def test_a_route_already_set_when_the_first_interim_arrives_decides(api, monkeypatch, route, types):
    api.env.config.gemini_type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: pytest.fail("a second decision"))
    session = t.GeminiRealtimeSession()
    session.route = route
    api.conn.at_end = []
    api.conn.push(sinterim("a"), sinterim("a b"), sinterim("a b c"))
    wait_for(lambda: session._transcript.last_interim == "a b c")
    assert session._transcript.type_interim is types
    assert session._hint == route
    session.finish()


def test_a_tail_only_update_pins_no_kitty_window_and_decides_once(api, monkeypatch):
    api.env.config.gemini_type_interim = True
    api.env.config.stream_tail = True
    calls = []
    pinned = []
    monkeypatch.setattr(t, "choose_route", lambda: calls.append(1) or "kitty")
    monkeypatch.setattr(t, "require_focus", lambda *a, **k: pinned.append(k))
    session = t.GeminiRealtimeSession()
    api.conn.at_end = []
    api.conn.push(sinterim("a"))  # one interim: nothing is stable, so no text is queued
    wait_for(lambda: session._hint == "kitty")
    assert calls == [1] and pinned == [] and session.route is None
    session.finish()


@pytest.mark.parametrize("hint, taken", [("kitty", False), ("type", False), ("emacs", True)])
def test_without_typing_only_an_emacs_hint_goes_to_the_first_write(api, monkeypatch, hint, taken):
    api.env.config.gemini_type_interim = False
    session = t.GeminiRealtimeSession()
    session._hint = hint  # what a tail-only update's decision left
    seen = []
    monkeypatch.setattr(
        t.RealtimeSession, "write",  # below the sessions' override (#186: DeepgramRealtimeSession's)
        lambda self, text, tail=None, route=None: seen.append(route),
    )
    session.write("a")
    assert seen == [hint if taken else None]
