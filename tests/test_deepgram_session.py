"""DeepgramRealtimeSession: Deepgram Nova-3 while you speak (#135).

The fake connection of test_realtime_session stands in for the WebSocket,
answering CloseStream with Deepgram's last results and Metadata; the last
tests run the real client against a local server playing the API. What the
session shares with RealtimeSession (the deadline after the stop, a stalled
network, the key read late) is tested there.
"""

import argparse
import importlib.machinery
import io
import json
import os
import sys
import threading
import time
import types
import urllib.parse

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import KEY, REAL_CONNECT, FakeConnection, typed  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

from talktype import apikey, deepgram as d, engines, numerals, realtime  # noqa: E402
import talktype.app as t  # noqa: E402


def results(text, is_final=True, speech_final=False):
    return {
        "type": "Results",
        "is_final": is_final,
        "speech_final": speech_final,
        "channel": {"alternatives": [{"transcript": text, "words": []}]},
    }


def interim(text):
    return results(text, is_final=False)


METADATA = {"type": "Metadata", "request_id": "x", "duration": 1.0, "channels": 1}


class DeepgramConnection(FakeConnection):
    """Deepgram: audio as bytes; at_commit answers CloseStream."""

    def send(self, event):
        self.sent.append(event)
        if isinstance(event, dict) and event["type"] == "CloseStream":
            self.push(*self.at_commit)

    def audio(self):
        pcm = b"".join(e for e in self.sent if isinstance(e, bytes))
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.deepgram_realtime_url = d.DEFAULT_URL
    config.deepgram_realtime_model = d.DEFAULT_MODEL
    config.stream_tail = False
    conn = DeepgramConnection(at_commit=[METADATA])
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened

    def connect(url, key, timeout=10, scheme="Bearer"):
        opened.append((url, key, scheme))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    return realtime_api


URL = d.stream_url(d.DEFAULT_URL, d.DEFAULT_MODEL, "en")


def test_final_results_are_written_while_you_speak(api):
    session = t.DeepgramRealtimeSession()
    add_audio()
    api.conn.push(interim("Hello"))
    api.conn.push(results("Hello world."))
    wait_for(lambda: typed(api) == " Hello world.")  # before the stop
    api.conn.at_commit = [results("Bye.", speech_final=True), METADATA]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world. Bye."
    assert api.history.entries == [("Hello world. Bye.", "Hello world. Bye.")]
    assert api.history.pending is None
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_interim_results_are_never_typed(api):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Maybe"), interim("Maybe this"))
    api.conn.at_commit = [METADATA]
    assert session.finish() == ""
    assert typed(api) == ""


def test_the_url_has_the_settings_and_the_key_goes_as_token(api):
    api.env.config.language = "de"
    session = t.DeepgramRealtimeSession()
    session.finish()
    assert api.opened == [(d.stream_url(d.DEFAULT_URL, "nova-3", "de"), KEY, "Token")]
    assert api.conn.sent == [d.close_stream()]  # no set-up message, no audio


def test_the_vocabulary_goes_as_keyterm_with_api_vocabulary(api):
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    t.DeepgramRealtimeSession().finish()
    url = api.opened[0][0]
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)
    assert [v for k, v in query if k == "keyterm"] == ["ONNX", "LiveKit"]


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.DeepgramRealtimeSession().finish()
    assert "keyterm" not in api.opened[0][0]


def test_the_recording_goes_out_whole_at_16_khz_as_bytes(api):
    session = t.DeepgramRealtimeSession()
    for _ in range(5):
        add_audio(0.1)  # 0.1 as float: 3276 as PCM16
    session.finish()
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600
    assert set(samples.tolist()) == {3276}
    assert api.conn.sent[-1] == d.close_stream()


def test_audio_recorded_while_connecting_goes_out_in_one_second_messages(
    api, monkeypatch
):
    gate = threading.Event()

    def slow(url, key, timeout=10, scheme="Bearer"):
        gate.wait(5)
        return api.conn

    monkeypatch.setattr(t.realtime, "connect", slow)
    session = t.DeepgramRealtimeSession()
    add_audio(2.5)
    gate.set()
    session.finish()
    sizes = [len(e) for e in api.conn.sent if isinstance(e, bytes)]
    assert sizes == [32000, 32000, 16000]


def test_the_replacements_apply(api):
    session = t.DeepgramRealtimeSession()
    api.conn.at_commit = [results("Install onyx now."), METADATA]
    assert session.finish() == "Install onnx now."


def test_a_number_is_written_at_a_pause(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Send twenty"))
    time.sleep(0.2)
    assert typed(api) == " Send"  # "twenty" may become "twenty two"
    api.conn.push(results("", speech_final=True))  # 300 ms: no pause yet
    time.sleep(0.2)
    assert typed(api) == " Send"
    api.conn.push(results("two"))
    api.conn.at_commit = [METADATA]
    session.finish()
    assert typed(api) == " Send 22"


def test_utterance_end_releases_a_held_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Send twenty"))
    time.sleep(0.2)
    assert typed(api) == " Send"
    api.conn.push({"type": "UtteranceEnd", "channel": [0, 1], "last_word_end": 1.0})
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_no_answer_after_the_stop_keeps_the_recording(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Half."))
    api.conn.at_commit = []
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.2 s after the stop"
    assert typed(api) == " Half."
    assert api.history.pending is not None  # for the retry key
    assert ("❌ STREAM FAILED", "scroll_lock retries all of it") in api.shown
    assert api.beeps == ["error"]


def test_a_lost_connection_mid_dictation_keeps_the_recording_for_retry(api, capsys):
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Written."))
    api.conn.push(
        realtime.RealtimeError("connection lost: ConnectionClosedError (1011 NET-0001)")
    )
    wait_for(
        lambda: ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") in api.shown
    )
    sent = len(api.conn.sent)
    add_audio()
    time.sleep(4 * t.REALTIME_SEND_S)  # a sender still running would send it
    t.transcribe_and_paste(LOUD, session)
    assert len(api.conn.sent) == sent  # nothing more sent, no CloseStream
    assert typed(api) == " Written."
    assert api.history.pending is not None
    assert api.beeps == ["error"]
    out = capsys.readouterr().out
    assert (
        "deepgram-realtime failed: connection lost: ConnectionClosedError (1011 NET-0001)"
        in out
    )


def test_failing_before_any_word_with_final_engine_api_asks_the_api(
    api, monkeypatch, capsys
):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError(
        "could not connect to wss://api.deepgram.com/v1/listen: OSError"
    )
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "hello there")
    t.transcribe_and_paste(LOUD, t.DeepgramRealtimeSession())
    assert typed(api) == " hello there"
    assert "deepgram-realtime wrote nothing; asking the API" in capsys.readouterr().out


def test_an_error_message_ends_the_stream(api):
    session = t.DeepgramRealtimeSession()
    api.conn.push(
        {"type": "Error", "variant": "SchemaError", "description": "bad message"}
    )
    wait_for(lambda: session.failure is not None)
    assert session.failure == "bad message (SchemaError)"
    session.finish()


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.refuse = realtime.RealtimeError(
        "wss://api.deepgram.com/v1/listen answered HTTP 401", refused=True
    )
    session = t.DeepgramRealtimeSession()
    session.finish()
    assert forgotten == [True] and "HTTP 401" in session.failure


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.deepgram_realtime_url = "ws://example.com/v1/listen"
    session = t.DeepgramRealtimeSession()
    session.finish()
    assert api.opened == []
    assert (
        session.failure
        == "refusing to send the API key to ws://example.com/v1/listen; use wss"
    )


def test_an_unset_key_connects_nowhere(api, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    session = t.DeepgramRealtimeSession()
    session.finish()
    assert api.opened == [] and session.failure.startswith("no API key")


def test_a_server_closing_after_metadata_is_no_failure(api):
    session = t.DeepgramRealtimeSession()
    api.conn.at_commit = [results("All.", speech_final=True), METADATA, None]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None
    assert api.history.pending is None and api.beeps == []


def test_a_server_closing_before_metadata_is_a_failure(api):
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


def test_metadata_before_the_stop_ends_nothing(api):
    session = t.DeepgramRealtimeSession()
    api.conn.push(METADATA, results("Still here."))
    wait_for(lambda: typed(api) == " Still here.")
    session.finish()
    assert session.failure is None


# --- the Emacs tail ---


@pytest.fixture
def emacs(api, monkeypatch):
    """The emacs route with stream_tail: writes recorded with their tails."""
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
    return calls


def test_interim_results_show_as_the_tail_until_final(api, emacs):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    api.conn.push(interim("Hello there"))
    wait_for(lambda: emacs[-1] == ("", " Hello there"))
    api.conn.push(results("Hello there."))
    wait_for(lambda: "".join(c[0] for c in emacs) == " Hello there.")
    assert session.tail == ""  # the final text removes it
    session.finish()
    assert "".join(c[0] for c in emacs) == " Hello there."


def test_what_queued_up_during_a_slow_write_goes_in_one_call(api, emacs, monkeypatch):
    gate, entered = threading.Event(), threading.Event()
    write = t.stream_write

    def slow(text, route, kitty_window=None, tail=None):
        if not emacs:
            entered.set()
            gate.wait(5)  # Emacs is busy with the first tail
        return write(text, route, kitty_window, tail)

    monkeypatch.setattr(t, "stream_write", slow)
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(entered.is_set)  # the paste thread took the first tail
    api.conn.push(results("Hello."), interim("How"), results("How are you?"), interim("Fine"))
    wait_for(lambda: session._queued_tail == " Fine")
    gate.set()
    wait_for(lambda: len(emacs) == 2)
    # The texts in order, with the last tail; the stale ones are skipped.
    assert emacs == [("", " Hello"), (" Hello. How are you?", " Fine")]
    api.conn.push(results("Fine."))
    wait_for(lambda: len(emacs) == 3)
    session.finish()
    assert emacs[2] == (" Fine.", "")


def test_a_final_result_goes_out_with_its_tail_in_one_item(api, emacs, monkeypatch):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    queued = []
    put = session._queue.put
    monkeypatch.setattr(
        session._queue, "put", lambda item: queued.append(item) or put(item)
    )
    api.conn.push(results("Hello."))
    wait_for(lambda: len(emacs) == 2)
    assert [(u.text, u.tail) for u in queued] == [(" Hello.", "")]
    session.finish()


def test_a_cleared_tail_stays_cleared_when_more_text_queues_behind_it(
    api, emacs, monkeypatch
):
    gate, entered = threading.Event(), threading.Event()
    write = t.stream_write

    def slow(text, route, kitty_window=None, tail=None):
        if not emacs:
            entered.set()
            gate.wait(5)  # Emacs is busy with the first tail
        return write(text, route, kitty_window, tail)

    monkeypatch.setattr(t, "stream_write", slow)
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(entered.is_set)  # the paste thread took the first tail
    api.conn.push(results("Hello."), results("Bye."))  # the second leaves the tail as is
    wait_for(lambda: session.text == " Hello. Bye.")
    gate.set()
    wait_for(lambda: len(emacs) == 2)
    assert emacs[1] == (" Hello. Bye.", "")
    session.finish()


def test_the_last_words_after_the_stop_clear_the_tail(api, emacs, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    gate, entered = threading.Event(), threading.Event()
    write = t.stream_write

    def slow(text, route, kitty_window=None, tail=None):
        if not emacs:
            entered.set()
            gate.wait(5)  # Emacs is busy with the first tail
        return write(text, route, kitty_window, tail)

    monkeypatch.setattr(t, "stream_write", slow)
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(entered.is_set)  # the paste thread took the first tail
    api.conn.push(results("Send twenty"))  # "twenty" held: the tail shows 20
    wait_for(lambda: session._queued_tail == " 20")

    def release():
        wait_for(lambda: session._ended)
        gate.set()

    threading.Thread(target=release, daemon=True).start()
    session.finish()  # writes the held 20 as text
    assert emacs[1:] == [(" Send 20", "")]


def test_a_failure_clears_the_tail(api, emacs):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    api.conn.push(realtime.RealtimeError("connection lost: OSError"))
    wait_for(lambda: len(emacs) == 2)
    assert emacs[1] == ("", "") and session.tail == ""
    session.finish()


def test_an_unchanged_tail_is_not_sent_again(api, emacs):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    api.conn.push(interim("Hello"), {"type": "SpeechStarted"}, results("Hello."))
    wait_for(lambda: len(emacs) == 2)
    session.finish()
    assert emacs == [("", " Hello"), (" Hello.", "")]


def test_a_held_number_shows_in_the_tail(api, emacs, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Send twenty"))
    wait_for(lambda: emacs == [(" Send", " 20")])
    api.conn.push(interim("two"))
    wait_for(lambda: emacs[-1] == ("", " 22"))
    session.finish()


def test_the_tail_gets_the_replacements(api, emacs):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("install onyx"))
    wait_for(lambda: emacs == [("", " install onnx")])
    session.finish()


def test_a_tail_left_at_the_stop_is_removed_with_the_last_words(api, emacs):
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    api.conn.at_commit = [results("Hello."), METADATA]
    session.finish()
    assert emacs[-1] == (" Hello.", "")


@pytest.mark.parametrize("output", ["kitty", "type", "paste"])
def test_other_outputs_never_get_a_tail(api, emacs, output, monkeypatch):
    api.env.config.stream_output = output
    monkeypatch.setattr(t, "choose_route", lambda: output)
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"), results("Hello."))
    wait_for(lambda: emacs)
    session.finish()
    assert emacs == [(" Hello.", None)]


def test_auto_with_another_route_stops_sending_tails(api, emacs, monkeypatch):
    monkeypatch.setattr(t, "choose_route", lambda: "kitty")
    session = t.DeepgramRealtimeSession()
    api.conn.push(results("Hello."))
    wait_for(lambda: session.route == "kitty")
    api.conn.push(interim("more"), results("More."))
    wait_for(lambda: len(emacs) == 2)
    session.finish()
    assert emacs == [(" Hello.", None), (" More.", None)]


def test_a_tail_writes_by_the_route_it_was_shown_for(api, emacs, monkeypatch):
    # Emacs had the focus when the tail was checked; a shell pane got it
    # just after: the route stays the one asked, not a second answer.
    answers = ["emacs", "kitty"]
    monkeypatch.setattr(t, "choose_route", lambda: answers.pop(0))
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: emacs == [("", " Hello")])
    assert session.route == "emacs" and answers == ["kitty"]
    session.finish()


def test_an_interim_result_pins_no_kitty_window(api, emacs, monkeypatch):
    # The recording's kitty window lost the focus; the words must still go
    # there, so only the first text after the stop pins the window, after
    # refocusing.
    events = []
    monkeypatch.setattr(t, "choose_route", lambda: events.append("route") or "kitty")
    monkeypatch.setattr(t, "kitty_window", lambda *a: events.append("pin") or (None, "s", 9))
    monkeypatch.setattr(t, "window_is_kitty", lambda window: True)
    monkeypatch.setattr(
        t, "refocus", lambda session, pinning=False: events.append(("refocus", pinning))
    )
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: events == ["route"])  # Emacs? No: no tail, no pinning
    api.conn.push(interim("Hello there"))
    time.sleep(0.2)
    api.conn.at_commit = [results("Hello there."), METADATA]
    session.finish()
    assert events == ["route", ("refocus", True), "route", "pin"]
    assert emacs == [(" Hello there.", None)]


def test_no_stream_tail_sends_no_tail(api, emacs):
    api.env.config.stream_tail = False
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"), results("Hello."))
    wait_for(lambda: emacs)
    session.finish()
    assert emacs == [(" Hello.", None)]


# --- the pre-recorded endpoint, for retry with final_engine api ---


class Answer:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.text = json.dumps(
            body
            if body is not None
            else {
                "results": {
                    "channels": [{"alternatives": [{"transcript": "Hello there."}]}]
                }
            }
        )


@pytest.fixture
def rest(monkeypatch):
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            api=None,
            api_url="https://api.deepgram.com/v1/listen",
            api_model="nova-3",
            language="en",
            api_vocabulary=False,
            vocabulary=[],
        ),
        raising=False,
    )
    monkeypatch.setenv("TT_DEEPGRAM_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_DEEPGRAM_KEY"))
    sent = argparse.Namespace(calls=[], answer=Answer())

    def post(url, data=None, headers=None, auth=None, timeout=None, **kw):
        request = argparse.Namespace(headers=dict(headers or {}))
        if auth is not None:
            auth(request)
        sent.calls.append((url, data, request.headers, kw))
        return sent.answer

    monkeypatch.setattr(t.requests, "post", post)
    return sent


def test_retry_sends_the_wav_as_the_body_to_deepgram(rest):
    assert t.transcribe_api(io.BytesIO(b"RIFF....WAVE")) == "Hello there."
    [(url, data, headers, extra)] = rest.calls
    assert url == d.listen_url("https://api.deepgram.com/v1/listen", "nova-3", "en")
    assert data == b"RIFF....WAVE" and extra == {}  # no multipart form
    assert headers == {"Content-Type": "audio/wav", "Authorization": f"Token {KEY}"}


def test_retry_sends_the_vocabulary_as_keyterm(rest):
    t.config.api_vocabulary, t.config.vocabulary = True, ["ONNX"]
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert "keyterm=ONNX" in rest.calls[0][0]


def test_a_refused_key_is_read_again(rest, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    rest.answer = Answer(401)
    with pytest.raises(
        RuntimeError, match="API refused the key \\(HTTP 401\\)"
    ) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert forgotten == [True] and KEY not in str(error.value)


def test_a_server_error_names_the_url_without_its_query(rest):
    t.config.api_url = "https://api.deepgram.com/v1/listen?tag=secret"
    rest.answer = Answer(400)
    with pytest.raises(RuntimeError) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert (
        str(error.value)
        == "API at https://api.deepgram.com/v1/listen answered HTTP 400"
    )


def test_a_refused_setting_is_named(rest):
    rest.answer = Answer(
        400, body={"err_code": "INVALID_QUERY_PARAMETER", "err_msg": "Bad language: xx\n"}
    )
    with pytest.raises(RuntimeError) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert str(error.value) == (
        "API at https://api.deepgram.com/v1/listen answered HTTP 400: Bad language: xx"
    )


def test_a_refusal_that_echoes_the_key_does_not_log_it(rest):
    rest.answer = Answer(400, body={"err_msg": f"bad key {KEY}"})
    with pytest.raises(RuntimeError) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert str(error.value).endswith("answered HTTP 400: bad key [redacted]")


def test_a_dictation_without_results_chooses_no_route(api, emacs, monkeypatch):
    chosen = []
    monkeypatch.setattr(t, "choose_route", lambda: chosen.append(1) or "kitty")
    session = t.DeepgramRealtimeSession()
    session.finish()
    assert chosen == [] and emacs == []


def test_an_answer_without_a_transcript_is_an_error(rest):
    rest.answer = Answer(body={"err": "x"})
    with pytest.raises(RuntimeError, match="the answer holds no transcript"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


def test_deepgram_needs_a_key(rest, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    with pytest.raises(RuntimeError, match="Deepgram needs an API key"):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_key_never_goes_over_plain_http(rest):
    t.config.api_url = "http://api.deepgram.com/v1/listen"
    with pytest.raises(
        RuntimeError, match="refusing to send the API key over plain http"
    ):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_api_vocabulary_line_for_deepgram():
    url = "https://api.deepgram.com/v1/listen"
    assert (
        t.api_vocabulary_line(url, ["A", "B"]) == "API vocabulary: 2 terms as keyterm"
    )
    terms = [str(i) for i in range(60)]
    assert (
        t.api_vocabulary_line(url, terms)
        == "API vocabulary: 50 terms as keyterm; the other 10 don't fit"
    )
    assert (
        t.api_vocabulary_line(url, [])
        == "API vocabulary: none sent, text.vocabulary is empty"
    )
    assert t.api_vocabulary_line(url, ["x" * 1001]) == "API vocabulary: none sent, the first term is too long"


# --- start-up ---


@pytest.fixture
def cloud(monkeypatch):
    """The api/deepgram-live profile with only the realtime extra installed."""
    settings = {
        "api": None,
        "stream": True,
        "stream_engine": "deepgram-realtime",
        "final_engine": "api",
        "api_url": "https://api.deepgram.com/v1/listen",
        "api_model": "nova-3",
        "api_key_env": None,
        "api_key_command": "gopass show -o some/key",
        "api_vocabulary": False,
        "realtime_model": realtime.DEFAULT_MODEL,
        "realtime_url": realtime.DEFAULT_URL,
        "deepgram_realtime_model": d.DEFAULT_MODEL,
        "deepgram_realtime_url": d.DEFAULT_URL,
        "stream_interval": 1.0,
        "model": "base",
        "cpu_threads": 1,
    }
    monkeypatch.setattr(t, "config", argparse.Namespace(**settings), raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    monkeypatch.setattr(t, "beep_error", lambda: None)
    for extra, module in engines.EXTRA_MODULE.items():
        stub = None  # the import fails
        if extra == "realtime":
            stub = types.ModuleType(module)
            stub.__spec__ = importlib.machinery.ModuleSpec(module, None)
        monkeypatch.setitem(sys.modules, module, stub)
    for name in ("websockets.sync", "websockets.sync.client"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    return t.config


def test_the_deepgram_live_profile_loads_no_local_model(cloud, monkeypatch, capsys):
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.print_banner(t.resolve_engines())  # no faster-whisper: no exit either
    t.load_whisper_model()  # importing faster_whisper would fail
    assert (cloud.stream_engine, cloud.final_engine) == ("deepgram-realtime", "api")
    assert t.whisper_model is None and loaded == []
    out = capsys.readouterr().out
    assert "No local model: deepgram-realtime streams, the API retries" in out
    assert (
        "Streaming: types while you speak (deepgram-realtime, nova-3 at wss://api.deepgram.com/v1/listen)"
        in out
    )
    assert (
        "Retry and recordings the stream wrote nothing for: API nova-3 (https://api.deepgram.com/v1/listen)"
        in out
    )
    assert "Warning" not in out


def test_the_banner_names_nova_3_for_retry_without_api_model(cloud, capsys):
    cloud.api_model = None
    t.print_banner()
    assert "API nova-3 (https://api.deepgram.com/v1/listen)" in capsys.readouterr().out


def test_the_recording_starts_a_deepgram_session(cloud, monkeypatch):
    made = []
    monkeypatch.setattr(
        t, "DeepgramRealtimeSession", lambda: made.append("deepgram") or "session"
    )
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    cloud.silence_stop_s = cloud.max_s = 0
    t.start_recording()
    assert made == ["deepgram"] and t.session == "session"


def test_without_a_key_it_falls_back_at_start(cloud, monkeypatch):
    cloud.api_key_command = None
    stub = types.ModuleType("faster_whisper")
    stub.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", stub)
    warning = t.resolve_engines()
    assert cloud.stream_engine == "whisper"
    assert "stream_engine deepgram-realtime needs an API key" in warning


def test_the_banner_names_the_vocabulary_sent_as_keyterm(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX", "LiveKit"]
    t.print_banner()
    out = capsys.readouterr().out
    assert "Realtime vocabulary: 2 terms as keyterm" in out
    assert "API vocabulary: 2 terms as keyterm" in out


def parse(monkeypatch, transcription):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_the_deepgram_settings_default(monkeypatch):
    args = parse(monkeypatch, {"stream_engine": "deepgram-realtime"})
    assert (args.deepgram_realtime_model, args.deepgram_realtime_url) == (
        "nova-3",
        "wss://api.deepgram.com/v1/listen",
    )


def test_null_deepgram_settings_are_the_defaults(monkeypatch):
    args = parse(
        monkeypatch, {"deepgram_realtime_model": None, "deepgram_realtime_url": None}
    )
    assert (args.deepgram_realtime_model, args.deepgram_realtime_url) == (
        d.DEFAULT_MODEL,
        d.DEFAULT_URL,
    )


@pytest.mark.parametrize("key", ["deepgram_realtime_url", "deepgram_realtime_model"])
@pytest.mark.parametrize("value", [False, 0, ""])
def test_a_deepgram_setting_that_is_not_text_is_a_config_error(
    monkeypatch, capsys, key, value
):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "deepgram-realtime", key: value})
    assert f"transcription.{key} must be text" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    ["ws://example.com/v1/listen", "https://api.deepgram.com/v1/listen", "wss://[::1"],
)
def test_a_deepgram_url_the_key_may_not_go_to_is_a_config_error(
    monkeypatch, capsys, url
):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {"stream_engine": "deepgram-realtime", "deepgram_realtime_url": url},
        )
    assert (
        "transcription.deepgram_realtime_url must be a wss:// URL"
        in capsys.readouterr().err
    )


def test_the_deepgram_url_is_not_checked_for_another_engine(monkeypatch):
    args = parse(
        monkeypatch,
        {"stream_engine": "whisper", "deepgram_realtime_url": "ws://example.com/x"},
    )
    assert args.stream_engine == "whisper"


# --- the real client against a local server playing the API ---


@pytest.fixture
def local_api(api, monkeypatch):
    """A WebSocket server playing Deepgram: an interim result per message,
    "heard N samples" as the final one after CloseStream, then Metadata,
    then it closes."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        samples = 0
        for message in socket:
            if isinstance(message, bytes):
                seen["messages"].append("audio")
                samples += len(message) // 2
                socket.send(json.dumps(interim(f"so far {samples}")))
                continue
            event = json.loads(message)
            seen["messages"].append(event["type"])
            if event["type"] == "CloseStream":
                socket.send(
                    json.dumps(results(f"heard {samples} samples", speech_final=True))
                )
                socket.send(json.dumps(METADATA))
                return  # the server closes

    def process_request(connection, request):
        seen["authorization"] = request.headers.get("Authorization")
        seen["path"] = request.path

    server = serve(handle, "localhost", 0, process_request=process_request)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.deepgram_realtime_url = f"ws://localhost:{port}/v1/listen"
    yield seen
    server.shutdown()


def test_a_dictation_through_a_real_websocket(api, local_api):
    session = t.DeepgramRealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " heard 3200 samples"
    assert local_api["authorization"] == f"Token {KEY}"
    path = urllib.parse.urlsplit(local_api["path"])
    assert path.path == "/v1/listen"
    assert dict(urllib.parse.parse_qsl(path.query))["model"] == "nova-3"
    assert "audio" in local_api["messages"]
    assert local_api["messages"][-1] == "CloseStream"
    assert api.history.pending is None and session.failure is None


def test_a_close_frame_reason_reaches_the_log(api, monkeypatch, capsys):
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)

    def handle(socket):
        socket.recv()
        socket.close(1011, "NET-0001 no audio received")

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api.env.config.deepgram_realtime_url = (
        f"ws://localhost:{server.socket.getsockname()[1]}/v1/listen"
    )
    try:
        session = t.DeepgramRealtimeSession()
        add_audio(0.1)
        wait_for(lambda: session.failure is not None)
        session.finish()
    finally:
        server.shutdown()
    assert (
        session.failure
        == "connection lost: ConnectionClosedError (1011 NET-0001 no audio received)"
    )


def test_the_key_never_reaches_the_output(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    api.env.config.deepgram_realtime_url = "ws://localhost:9/v1/listen"
    t.transcribe_and_paste(LOUD, t.DeepgramRealtimeSession())
    out = capsys.readouterr()
    assert (
        "deepgram-realtime failed: could not connect to ws://localhost:9/v1/listen"
        in out.out
    )
    assert KEY not in out.out + out.err + repr(api.shown)


def test_a_tail_whose_route_timed_out_keeps_the_recording_unwritten(api, emacs, monkeypatch):
    """#117: X didn't answer for the first (interim) result; when it answers
    again for the final one, the window it couldn't name gets nothing."""
    answers = ["none", "kitty"]
    monkeypatch.setattr(t, "choose_route", lambda: answers.pop(0))
    routes = []
    monkeypatch.setattr(
        t, "stream_write", lambda text, route, kitty_window=None, tail=None: routes.append(route)
    )
    session = t.DeepgramRealtimeSession()
    api.conn.push(interim("Hello"))
    wait_for(lambda: session.route == "none")
    api.conn.push(results("Hello."))
    session.finish()
    assert routes == ["none"]  # stream_write writes nothing by it
    assert answers == ["kitty"]  # not asked again
