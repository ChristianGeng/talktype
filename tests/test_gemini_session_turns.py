"""GeminiRealtimeSession per turn (#175): the VAD silence in the setup,
turn-wise finals that end not uncertain, and typing stable interim words
outside Emacs. The fixtures are test_gemini_session's."""

import os

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_gemini_session import (  # noqa: E402,F401
    TURN,
    api,
    final,
    interim,
)
from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_realtime_session import typed  # noqa: E402
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

import talktype.app as t  # noqa: E402

# As the live server sends them: a message of their own, with an empty serverContent.
ACTIVITY_END = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_END", "audioOffset": "2.040s"}}
GENERATION_COMPLETE = {"serverContent": {"generationComplete": True}}


def test_the_setup_asks_for_the_configured_silence(api):
    api.env.config.gemini_silence_ms = 750  # not the default
    t.GeminiRealtimeSession().finish()
    vad = api.conn.sent[0]["setup"]["realtimeInputConfig"]["automaticActivityDetection"]
    assert vad == {"endOfSpeechSensitivity": "END_SENSITIVITY_HIGH", "silenceDurationMs": 750}


@pytest.mark.parametrize("value", [0, None])
def test_no_silence_sends_nothing(api, value):
    api.env.config.gemini_silence_ms = value
    t.GeminiRealtimeSession().finish()
    assert "realtimeInputConfig" not in api.conn.sent[0]["setup"]


ACTIVITY_START = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_START", "audioOffset": "0.100s"}}


@pytest.mark.parametrize("typing", [False, True])
def test_turn_wise_finals_end_not_uncertain_and_are_written_once(api, typing):
    api.env.config.gemini_type_interim = typing
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("front"))
    if typing:
        wait_for(lambda: session._transcript.type_interim)  # the route is decided
    api.conn.push(
        interim("front left"), interim("front left"), final("front left"),
        GENERATION_COMPLETE, ACTIVITY_END, ACTIVITY_START,
        interim("front"), interim("front right"), interim("front right"), final(" front right"),
        GENERATION_COMPLETE, ACTIVITY_END, ACTIVITY_START,
        interim(" rear"),
    )
    wait_for(lambda: typed(api) == " front left front right")
    api.conn.at_end = [final(" rear center"), GENERATION_COMPLETE, ACTIVITY_END]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " front left front right rear center"
    assert not session.uncertain_end and session.failure is None
    assert api.history.pending is None
    assert api.history.entries == [("front left front right rear center",) * 2]


def test_the_interim_is_not_typed_without_the_option(api):
    api.env.config.gemini_type_interim = False
    session = t.GeminiRealtimeSession()
    api.conn.at_end = []
    api.conn.push(interim("a"), interim("a b"), interim("a b c"))
    wait_for(lambda: session._transcript.last_interim == "a b c")
    assert typed(api) == ""
    session.finish()


def test_stable_interim_words_are_typed_before_the_final(api):
    api.env.config.gemini_type_interim = True
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("front"))
    wait_for(lambda: session._transcript.type_interim)  # the route is decided (#175)
    api.conn.push(interim("front left"), interim("front left rear"))
    wait_for(lambda: typed(api) == " front left")  # before any final
    api.conn.push(final("front left rear center"), GENERATION_COMPLETE, ACTIVITY_END)
    wait_for(lambda: typed(api) == " front left rear center")
    api.conn.at_end = [final("again"), TURN]  # the last turn, after the end
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " front left rear center again"  # no word twice
    assert not session.uncertain_end and api.history.pending is None


def test_typed_words_go_through_the_replacements(api):
    api.env.config.gemini_type_interim = True
    session = t.GeminiRealtimeSession()
    api.conn.push(interim("install"))
    wait_for(lambda: session._transcript.type_interim)  # the route is decided (#175)
    api.conn.push(interim("install onyx"), interim("install onyx now"))
    # the replacements may hold the last typed word back; the end releases it
    wait_for(lambda: session._transcript.turn_words == ["install", "onyx"])
    api.conn.at_end = [final("install onyx now"), TURN]
    assert session.finish() == "install onnx now"


def test_a_contradicting_final_keeps_the_recording_for_the_retry_key(api):
    api.env.config.gemini_type_interim = True
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("front"))
    wait_for(lambda: session._transcript.type_interim)  # the route is decided (#175)
    api.conn.push(interim("front left"), interim("front left"))
    wait_for(lambda: session._transcript.turn_words == ["front", "left"])
    api.conn.at_end = [final("rear center"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " front left"  # aligned: as long as the typed words (#179)
    assert session.uncertain_end
    assert api.history.pending is not None  # kept for the retry key


def test_the_emacs_route_keeps_the_tail_and_types_no_interim_words(api, monkeypatch):
    api.env.config.gemini_type_interim = True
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
    session = t.GeminiRealtimeSession()
    api.conn.push(interim("a"), interim("a b"), interim("a b c"))
    wait_for(lambda: calls and calls[-1][1] == " a b c")
    assert "".join(text for text, _ in calls) == ""  # only the tail so far
    assert session._transcript.type_interim is False
    api.conn.at_end = [final("a b c"), TURN]
    session.finish()
    assert "".join(text for text, _ in calls) == " a b c"
    assert not session.uncertain_end


@pytest.mark.parametrize("value", [-1, 1.5, "x", True])
def test_a_bad_silence_is_a_config_error(monkeypatch, value):
    import sys

    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": {"gemini_silence_ms": value}})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    with pytest.raises(SystemExit):
        t.parse_args()


def test_the_defaults_are_300_ms_and_no_typing(monkeypatch):
    import sys

    monkeypatch.setattr(t, "load_config_file", lambda: {})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    args = t.parse_args()
    assert args.gemini_silence_ms == 300 and args.gemini_type_interim is False


def test_null_and_zero_send_nothing_and_flags_override(monkeypatch):
    import sys

    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": {"gemini_silence_ms": None}})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    assert t.parse_args().gemini_silence_ms is None
    monkeypatch.setattr(sys, "argv", ["talktype", "--gemini-silence-ms", "0", "--gemini-type-interim"])
    args = t.parse_args()
    assert args.gemini_silence_ms == 0 and args.gemini_type_interim is True


@pytest.mark.parametrize("typing", [False, True])
def test_activity_end_before_the_final_loses_and_repeats_nothing(api, typing):
    api.env.config.gemini_type_interim = typing
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("a"))
    if typing:
        wait_for(lambda: session._transcript.type_interim)
    api.conn.push(interim("a b"), interim("a b"), ACTIVITY_END, final("a b c"), GENERATION_COMPLETE)
    wait_for(lambda: typed(api).startswith(" a b"))  # the replacements may hold "b" back
    api.conn.at_end = [final("d"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " a b c d" and not session.uncertain_end


@pytest.mark.parametrize("typing", [False, True])
def test_a_turn_end_writes_the_words_its_final_left_out_before_the_next_turn(api, typing):
    api.env.config.gemini_type_interim = typing
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("a"))
    if typing:
        wait_for(lambda: session._transcript.type_interim)
    api.conn.push(interim("a b c"), interim("a b c"), final("a"), GENERATION_COMPLETE, ACTIVITY_END,
                  interim("d"), final("d"), GENERATION_COMPLETE)
    wait_for(lambda: typed(api).startswith(" a b c"))  # turn 1's words before turn 2's
    api.conn.at_end = [final("e"), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " a b c d e" and not session.uncertain_end


def test_words_heard_before_the_route_is_decided_are_typed_at_once(api, monkeypatch):
    # #179: once the paste thread has decided the route, the words the last
    # two interims agree on are typed then, not only at the next interim.
    import threading

    api.env.config.gemini_type_interim = True
    decided = threading.Event()

    def route():
        decided.wait(5)  # until both interims are in
        return "kitty"

    monkeypatch.setattr(t, "choose_route", route)
    session = t.GeminiRealtimeSession()
    api.conn.push(interim("a b"), interim("a b"))
    wait_for(lambda: session._transcript.turn_before == ["a", "b"])
    assert typed(api) == ""
    decided.set()
    wait_for(lambda: typed(api) == " a b")  # no further interim came
    api.conn.at_end = [final("a b"), TURN]
    session.finish()
    assert typed(api) == " a b"


@pytest.mark.parametrize("decided_first", [True, False])
def test_a_stop_while_the_route_is_decided_loses_no_word(api, monkeypatch, decided_first):
    # Review of #180: the stop comes right after the first interims, while
    # the paste thread decides the route. Before the stop the catch-up words
    # are queued ahead of the end; after it (_ended) the decision writes
    # nothing and the turn's end writes the interim words. Never lost, never twice.
    import threading

    api.env.config.gemini_type_interim = True
    decided = threading.Event()

    def route():
        decided.wait(5)
        return "kitty"

    monkeypatch.setattr(t, "choose_route", route)
    session = t.GeminiRealtimeSession()
    api.conn.push(interim("a b"), interim("a b"))
    wait_for(lambda: session._transcript.turn_before == ["a", "b"])
    api.conn.at_end = [TURN]
    if decided_first:
        decided.set()
        wait_for(lambda: typed(api) == " a b")
        text = session.finish()
    else:
        result = []
        stopping = threading.Thread(target=lambda: result.append(session.finish()))
        stopping.start()
        wait_for(lambda: session._ended)
        decided.set()
        stopping.join(10)
        text = result[0]
    assert typed(api) == " a b" and text == "a b"
