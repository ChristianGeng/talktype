"""`transcription.type_interim` in the sessions (#186): Deepgram and
ElevenLabs type the words two interim results agree on outside Emacs, as
Gemini does since #175; `gemini_type_interim` stays Gemini's alias.
The fixtures are the engines' own session tests'."""

import os
import sys

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import test_deepgram_session as dg  # noqa: E402
from test_deepgram_session import api as deepgram_api  # noqa: E402,F401
import test_elevenlabs_session as els  # noqa: E402
from test_elevenlabs_session import api as elevenlabs_api  # noqa: E402,F401
from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_realtime_session import typed  # noqa: E402
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

import talktype.app as t  # noqa: E402


def test_deepgram_types_interim_words_while_you_speak(deepgram_api):
    api = deepgram_api
    api.env.config.type_interim = True
    session = t.DeepgramRealtimeSession()
    add_audio()
    api.conn.push(dg.interim("Ich"))
    wait_for(lambda: session._transcript.type_interim)  # the route is decided
    api.conn.push(dg.interim("Ich glaube"), dg.interim("Ich glaube da"))
    wait_for(lambda: typed(api) == " Ich glaube")  # before any final
    api.conn.push(dg.results("Ich glaube, da kann"))
    wait_for(lambda: typed(api) == " Ich glaube da kann")
    api.conn.at_commit = [dg.results("auch."), dg.METADATA]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Ich glaube da kann auch."
    assert api.history.entries == [("Ich glaube da kann auch.",) * 2]
    assert not session.uncertain_end and session.failure is None


def test_deepgram_without_the_option_types_no_interim_word(deepgram_api):
    api = deepgram_api
    api.env.config.type_interim = None
    api.env.config.gemini_type_interim = True  # Gemini's alias, not Deepgram's
    session = t.DeepgramRealtimeSession()
    api.conn.push(
        dg.interim("Maybe"), dg.interim("Maybe this"), dg.interim("Maybe this is")
    )
    api.conn.at_commit = [dg.METADATA]
    assert session.finish() == ""
    assert typed(api) == "" and session._transcript.type_interim is False


def test_deepgram_a_contradicting_final_keeps_the_recording(deepgram_api):
    api = deepgram_api
    api.env.config.type_interim = True
    session = t.DeepgramRealtimeSession()
    add_audio()
    api.conn.push(dg.interim("einzugeben"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(dg.interim("einzugeben und"), dg.interim("einzugeben und schau"))
    wait_for(lambda: typed(api) == " einzugeben und")
    api.conn.at_commit = [dg.results("einzu geben und schau."), dg.METADATA]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " einzugeben und schau."
    assert session.uncertain_end
    assert api.history.pending is not None  # kept for the retry key


def test_deepgram_on_the_emacs_route_the_interim_stays_the_tail(
    deepgram_api, monkeypatch
):
    api = deepgram_api
    api.env.config.type_interim = True
    api.env.config.stream_tail = True
    calls = []
    monkeypatch.setattr(t, "choose_route", lambda: "emacs")
    monkeypatch.setattr(t, "emacs_call", lambda *a: True)
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: calls.append((text, tail))
        or (True if tail is not None else None),
    )
    session = t.DeepgramRealtimeSession()
    api.conn.push(dg.interim("a"), dg.interim("a b"), dg.interim("a b c"))
    wait_for(lambda: (" a b c" in [tail for _, tail in calls]))
    api.conn.at_commit = [dg.results("a b c."), dg.METADATA]
    session.finish()
    assert session._transcript.type_interim is False
    assert "".join(text for text, _ in calls) == " a b c."  # no interim word as text


def test_deepgram_the_route_is_decided_on_the_paste_thread_outside_the_lock(deepgram_api, monkeypatch):
    import threading

    api = deepgram_api
    api.env.config.type_interim = True
    session = t.DeepgramRealtimeSession()
    seen = []

    def choose():
        seen.append((threading.current_thread() is session._paster, session._changed._is_owned()))
        return "type"

    monkeypatch.setattr(t, "choose_route", choose)
    add_audio()
    api.conn.push(dg.interim("a"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(dg.interim("a b"), dg.interim("a b c"))
    wait_for(lambda: typed(api) == " a b")
    assert seen == [(True, False)]  # once, on the paste thread, no lock held
    api.conn.at_commit = [dg.results("a b c"), dg.METADATA]
    session.finish()
    assert typed(api) == " a b c"


def test_elevenlabs_types_partial_words_while_you_speak(elevenlabs_api):
    api = elevenlabs_api
    api.env.config.type_interim = True
    session = t.ElevenLabsRealtimeSession()
    add_audio()
    api.conn.push(els.partial("Hello"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(els.partial("Hello world"), els.partial("Hello world how"))
    wait_for(lambda: typed(api) == " Hello world")
    api.conn.push(els.committed("Hello world, how are you?"))
    wait_for(lambda: typed(api) == " Hello world how are you?")
    api.conn.at_commit = [els.EMPTY]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world how are you?"
    assert not session.uncertain_end and session.failure is None


def test_elevenlabs_without_the_option_types_no_partial_word(elevenlabs_api):
    api = elevenlabs_api
    api.env.config.type_interim = False
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(els.partial("a"), els.partial("a b"), els.partial("a b c"))
    api.conn.at_commit = [els.EMPTY]
    assert session.finish() == ""
    assert typed(api) == ""


# --- Gemini: type_interim, gemini_type_interim its alias ---


@pytest.mark.parametrize(
    "general, alias, on",
    [(True, False, True), (False, True, False), (None, True, True), (None, False, False)],
)
def test_type_interim_wins_over_gemini_type_interim(general, alias, on, monkeypatch):
    import types

    monkeypatch.setattr(t, "config", types.SimpleNamespace(type_interim=general, gemini_type_interim=alias))
    assert t.GeminiRealtimeSession._typing_option(None) is on
    assert t.DeepgramRealtimeSession._typing_option(None) is (general is True)
    assert t.ElevenLabsRealtimeSession._typing_option(None) is (general is True)


# --- the option ---


def test_the_default_is_unset_and_the_flag_sets_it(monkeypatch):
    monkeypatch.setattr(t, "load_config_file", lambda: {})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    assert t.parse_args().type_interim is None
    monkeypatch.setattr(sys, "argv", ["talktype", "--type-interim"])
    assert t.parse_args().type_interim is True
    monkeypatch.setattr(sys, "argv", ["talktype", "--no-type-interim"])
    assert t.parse_args().type_interim is False


def test_the_config_key_sets_it(monkeypatch):
    monkeypatch.setattr(
        t, "load_config_file", lambda: {"transcription": {"type_interim": True}}
    )
    monkeypatch.setattr(sys, "argv", ["talktype"])
    assert t.parse_args().type_interim is True


@pytest.mark.parametrize("value", ["yes", 1, [True]])
def test_a_value_that_is_not_true_or_false_is_a_config_error(monkeypatch, value):
    monkeypatch.setattr(
        t, "load_config_file", lambda: {"transcription": {"type_interim": value}}
    )
    monkeypatch.setattr(sys, "argv", ["talktype"])
    with pytest.raises(SystemExit):
        t.parse_args()


# --- review of #187 ---


@pytest.mark.parametrize("hint, taken", [("kitty", False), ("type", False), ("emacs", True)])
def test_deepgram_without_typing_only_an_emacs_hint_goes_to_the_first_write(
    deepgram_api, monkeypatch, hint, taken
):
    # The write override moved up from Gemini (#186): a hint a tail-only
    # update left is taken only when it is emacs, as Gemini does.
    deepgram_api.env.config.type_interim = False
    session = t.DeepgramRealtimeSession()
    session._hint = hint
    seen = []
    monkeypatch.setattr(
        t.RealtimeSession, "write",
        lambda self, text, tail=None, route=None: seen.append(route),
    )
    session.write("a")
    assert seen == [hint if taken else None]


@pytest.mark.parametrize("hint", ["kitty", "type"])
def test_deepgram_with_typing_the_decided_route_goes_to_the_first_write(
    deepgram_api, monkeypatch, hint
):
    deepgram_api.env.config.type_interim = True
    session = t.DeepgramRealtimeSession()
    session._hint, session._typing_asked = hint, True
    seen = []
    monkeypatch.setattr(
        t.RealtimeSession, "write",
        lambda self, text, tail=None, route=None: seen.append(route),
    )
    session.write("a")
    assert seen == [hint]  # never a second choose_route()


@pytest.mark.parametrize("on", [True, False])
def test_elevenlabs_on_the_emacs_route_the_partial_stays_the_tail(
    elevenlabs_api, monkeypatch, on
):
    api = elevenlabs_api
    api.env.config.type_interim = on
    api.env.config.stream_tail = True
    calls = []
    monkeypatch.setattr(t, "choose_route", lambda: "emacs")
    monkeypatch.setattr(t, "emacs_call", lambda *a: True)
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: calls.append((text, tail))
        or (True if tail is not None else None),
    )
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(els.partial("a"), els.partial("a b"), els.partial("a b c"))
    wait_for(lambda: (" a b c" in [tail for _, tail in calls]))
    api.conn.push(els.committed("a b c."))
    api.conn.at_commit = [els.EMPTY]
    session.finish()
    assert session._transcript.type_interim is False
    assert "".join(text for text, _ in calls) == " a b c."


def test_deepgram_on_the_emacs_route_without_the_option_keeps_the_tail(
    deepgram_api, monkeypatch
):
    api = deepgram_api
    api.env.config.type_interim = False
    api.env.config.stream_tail = True
    calls = []
    monkeypatch.setattr(t, "choose_route", lambda: "emacs")
    monkeypatch.setattr(t, "emacs_call", lambda *a: True)
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: calls.append((text, tail))
        or (True if tail is not None else None),
    )
    session = t.DeepgramRealtimeSession()
    api.conn.push(dg.interim("a"), dg.interim("a b"), dg.interim("a b c"))
    wait_for(lambda: (" a b c" in [tail for _, tail in calls]))
    api.conn.at_commit = [dg.results("a b c."), dg.METADATA]
    session.finish()
    assert "".join(text for text, _ in calls) == " a b c."


def test_deepgram_an_empty_final_lets_the_next_phrase_type(deepgram_api):
    api = deepgram_api
    api.env.config.type_interim = True
    session = t.DeepgramRealtimeSession()
    add_audio()
    api.conn.push(dg.interim("hello"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(dg.interim("hello world"), dg.interim("hello world"))
    wait_for(lambda: typed(api) == " hello world")
    api.conn.push(dg.results(""))  # Deepgram settled no words for that audio
    api.conn.push(dg.interim("next one"), dg.interim("next one here"))
    wait_for(lambda: typed(api) == " hello world next one")
    api.conn.at_commit = [dg.results("next one here."), dg.METADATA]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " hello world next one here."
