"""MistralRealtimeSession: Voxtral Realtime while you speak (#132).

The fake connection of test_realtime_session stands in for the WebSocket,
answering input_audio.end instead of OpenAI's commit; the last tests run
the real client against a local server playing the API. What the session
shares with RealtimeSession (the deadline after the stop, a stalled
network, the key read late) is tested there.
"""

import argparse
import base64
import importlib.machinery
import json
import os
import sys
import threading
import time
import types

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

from talktype import apikey, engines, numerals, realtime  # noqa: E402
from talktype import mistral_realtime as m  # noqa: E402
import talktype.app as t  # noqa: E402


def delta(text):
    return {"type": "transcription.text.delta", "text": text}


def done(text):
    return {
        "type": "transcription.done",
        "text": text,
        "model": m.DEFAULT_MODEL,
        "language": None,
    }


CREATED = {"type": "session.created", "session": {}}


class MistralConnection(FakeConnection):
    """Voxtral Realtime: session.created first; at_commit answers input_audio.end."""

    def __init__(self, at_commit=(), created=True):
        super().__init__(at_commit)
        if created:
            self.push(CREATED)

    def send(self, event):
        self.sent.append(event)
        if event["type"] == "input_audio.end":
            self.push(*self.at_commit)

    def audio(self):
        pcm = b"".join(
            base64.b64decode(e["audio"])
            for e in self.sent
            if e["type"] == "input_audio.append"
        )
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.mistral_realtime_url = m.DEFAULT_URL
    config.mistral_realtime_model = m.DEFAULT_MODEL
    config.mistral_realtime_delay_ms = m.DEFAULT_DELAY_MS
    conn = MistralConnection()
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened

    def connect(url, key, timeout=10):
        opened.append((url, key))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    return realtime_api


URL = m.url(m.DEFAULT_URL, m.DEFAULT_MODEL)


def test_words_are_written_while_you_speak(api):
    session = t.MistralRealtimeSession()
    add_audio()
    api.conn.push(delta("Hello"))
    wait_for(lambda: typed(api) == " Hello")  # before the stop
    api.conn.push(delta(" world"))
    wait_for(lambda: typed(api) == " Hello world")
    api.conn.at_commit = [delta("."), done("Hello world.")]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world."
    assert api.history.entries == [("Hello world.", "Hello world.")]
    assert api.history.pending is None
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_the_session_is_set_up_and_the_audio_ended(api):
    api.env.config.language = "de"
    api.env.config.mistral_realtime_delay_ms = 960
    session = t.MistralRealtimeSession()
    api.conn.at_commit = [done("")]
    session.finish()
    assert api.opened == [(URL, KEY)]
    assert api.conn.sent[0] == m.session_update(960, "de")
    assert api.conn.sent[-1] == m.end()


def test_nothing_is_sent_before_the_session_is_created(api, monkeypatch):
    late = MistralConnection(at_commit=[done("")], created=False)
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: late)
    session = t.MistralRealtimeSession()
    add_audio()
    time.sleep(4 * t.REALTIME_SEND_S)
    assert late.sent == []
    late.push(CREATED)
    wait_for(lambda: late.sent)
    assert late.sent[0]["type"] == "session.update"
    session.finish()
    assert session.failure is None


def test_an_error_instead_of_the_session_fails_at_once(api, monkeypatch):
    refused = MistralConnection(created=False)
    refused.push({"type": "error", "error": {"message": "Invalid model: x", "code": 1003}})
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: refused)
    session = t.MistralRealtimeSession()
    wait_for(lambda: session.failure is not None)
    assert session.failure == "Invalid model: x (1003)" and refused.sent == []
    session.finish()


def test_no_session_fails_while_still_recording(api, monkeypatch):
    monkeypatch.setattr(t, "MISTRAL_SESSION_S", 0.2)
    silent = MistralConnection(created=False)
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: silent)
    session = t.MistralRealtimeSession()
    wait_for(lambda: ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") in api.shown)
    assert session.failure == "no session from the server within 0.2 s"
    t.transcribe_and_paste(LOUD, session)
    assert silent.sent == [] and api.history.pending is not None


def test_text_before_the_session_is_written(api, monkeypatch):
    early = MistralConnection(created=False)
    early.push(delta("Early"), CREATED)
    early.at_commit = [done("Early words.")]
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: early)
    session = t.MistralRealtimeSession()
    assert session.finish() == "Early words."
    assert typed(api) == " Early words." and session.failure is None


def test_other_events_do_not_extend_the_wait_for_the_session(api, monkeypatch):
    monkeypatch.setattr(t, "MISTRAL_SESSION_S", 0.4)
    chatty = MistralConnection(created=False)
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: chatty)
    session = t.MistralRealtimeSession()

    def chatter():
        for _ in range(8):
            time.sleep(0.1)
            chatty.push({"type": "transcription.language", "audio_language": "en"})

    threading.Thread(target=chatter, daemon=True).start()
    started = time.monotonic()
    wait_for(lambda: session.failure is not None)
    assert time.monotonic() - started < 0.7
    assert session.failure == "no session from the server within 0.4 s"
    session.finish()


class Chatty(MistralConnection):
    """A server whose events never run out, never session.created."""

    def recv(self, timeout=None):
        time.sleep(0.02)
        return {"type": "transcription.language", "audio_language": "en"}


def test_a_connection_lost_at_the_deadline_says_so(api, monkeypatch):
    monkeypatch.setattr(t, "MISTRAL_SESSION_S", 0.1)

    class Lost(MistralConnection):
        def recv(self, timeout=None):
            time.sleep(0.2)  # past the deadline
            raise realtime.RealtimeError("connection lost: ConnectionClosedError")

    lost = Lost(created=False)
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: lost)
    session = t.MistralRealtimeSession()
    wait_for(lambda: session.failure is not None)
    assert session.failure == "connection lost: ConnectionClosedError"
    session.finish()


def test_events_always_waiting_do_not_extend_the_wait_either(api, monkeypatch):
    monkeypatch.setattr(t, "MISTRAL_SESSION_S", 0.3)
    chatty = Chatty(created=False)
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: chatty)
    session = t.MistralRealtimeSession()
    wait_for(lambda: session.failure is not None)
    assert session.failure == "no session from the server within 0.3 s"
    session.finish()


def test_the_pause_after_words_counts_from_the_words(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.MistralRealtimeSession()
    connected(api)
    time.sleep(1.2)  # no audio sent meanwhile
    api.conn.push(delta("I owe you twenty"))
    wait_for(lambda: session._transcript.text == "I owe you twenty")
    add_audio(1.2)  # goes out at once: not 1.2 s of pause since "twenty"
    wait_for(lambda: len(api.conn.audio()) == 1.2 * 16000)
    time.sleep(2 * t.REALTIME_SEND_S)
    assert typed(api) == " I owe you"
    api.conn.push(delta(" two"))
    api.conn.at_commit = [done("I owe you twenty two")]
    session.finish()
    assert typed(api) == " I owe you 22"


def test_the_vocabulary_sent_is_capped_at_100_terms(api, capsys):
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = [f"term{i}" for i in range(120)]
    session = t.MistralRealtimeSession()
    api.conn.at_commit = [done("")]
    session.finish()
    assert api.conn.sent[0]["session"]["context_bias"] == [f"term{i}" for i in range(100)]
    assert t.mistral_vocabulary_line(api.env.config.vocabulary) == (
        "Realtime vocabulary: 100 terms as context_bias; the other 20 don't fit"
    )


def test_a_transcript_ended_before_the_audio_keeps_the_recording(api):
    session = t.MistralRealtimeSession()
    add_audio()
    api.conn.push(delta("Send the"), done("Send the report"))  # "to Anna" not sent yet
    wait_for(lambda: session.failure is not None)
    add_audio()
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "the server ended the transcript before the audio"
    assert typed(api) == " Send the report"
    assert api.history.pending is not None  # for the retry key
    assert [e["type"] for e in api.conn.sent].count("input_audio.end") == 0


def test_the_vocabulary_goes_as_context_bias_with_api_vocabulary(api):
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    session = t.MistralRealtimeSession()
    api.conn.at_commit = [done("")]
    session.finish()
    assert api.conn.sent[0]["session"]["context_bias"] == ["ONNX", "LiveKit"]


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    session = t.MistralRealtimeSession()
    api.conn.at_commit = [done("")]
    session.finish()
    assert "context_bias" not in api.conn.sent[0]["session"]


def test_the_recording_goes_out_whole_at_16_khz(api):
    session = t.MistralRealtimeSession()
    for _ in range(5):
        add_audio(0.1)  # 0.1 as float: 3276 as PCM16
    api.conn.at_commit = [done("")]
    session.finish()
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600
    assert set(samples.tolist()) == {3276}


def test_audio_recorded_while_connecting_goes_out_in_messages_the_api_takes(
    api, monkeypatch
):
    gate = threading.Event()
    connect = t.realtime.connect

    def slow_connect(url, key, timeout=10):
        gate.wait(5)
        return connect(url, key)

    monkeypatch.setattr(t.realtime, "connect", slow_connect)
    session = t.MistralRealtimeSession()
    for _ in range(10):
        add_audio(1.0)
    gate.set()
    api.conn.at_commit = [done("")]
    session.finish()
    appends = [e for e in api.conn.sent if e["type"] == "input_audio.append"]
    assert max(len(base64.b64decode(e["audio"])) for e in appends) <= m.APPEND_BYTES
    assert len(api.conn.audio()) == 10 * 16000


def test_the_replacements_apply(api):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("I use"), delta(" cloud"), delta(" code"), delta(" daily"))
    api.conn.at_commit = [done("I use cloud code daily")]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " I use Claude Code daily"
    assert api.history.entries == [
        ("I use Claude Code daily", "I use cloud code daily")
    ]


def speak(seconds):
    """Record `seconds` of audio as the microphone does: in real time."""
    for _ in range(round(seconds / 0.05)):
        add_audio(0.05)
        time.sleep(0.05)


def connected(api):
    wait_for(lambda: api.conn.sent)  # set up: the pause counts from here


def test_a_number_is_written_after_a_pause_while_recording(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.MistralRealtimeSession()
    connected(api)
    api.conn.push(delta("I owe you twenty"))
    wait_for(lambda: typed(api) == " I owe you")  # twenty waits: twenty two?
    speak(0.5)
    assert typed(api) == " I owe you"  # half a second is no pause yet
    speak(0.6)
    wait_for(lambda: typed(api) == " I owe you 20")  # the pause: written, still recording
    api.conn.at_commit = [done("I owe you twenty")]
    session.finish()
    assert typed(api) == " I owe you 20"


def test_words_end_the_pause(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.MistralRealtimeSession()
    connected(api)
    speak(0.8)  # silence before speaking counts for nothing then
    api.conn.push(delta("twenty"))
    wait_for(lambda: session._transcript.text == "twenty")
    speak(0.5)
    time.sleep(2 * t.REALTIME_SEND_S)
    assert typed(api) == ""  # held: 0.5 s since the words
    api.conn.push(delta(" two"))
    api.conn.at_commit = [done("twenty two")]
    session.finish()
    assert typed(api) == " 22"


def test_audio_recorded_while_connecting_is_no_pause(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    gate = threading.Event()
    connect = t.realtime.connect

    def slow_connect(url, key, timeout=10):
        gate.wait(5)
        return connect(url, key)

    monkeypatch.setattr(t.realtime, "connect", slow_connect)
    session = t.MistralRealtimeSession()
    api.conn.push(delta("I owe you twenty"))  # read right after the set-up
    add_audio(3.0)
    gate.set()
    wait_for(lambda: len(api.conn.audio()) == 3 * 16000)  # the backlog went out at once
    time.sleep(2 * t.REALTIME_SEND_S)
    assert typed(api) == " I owe you"  # the model has not heard it yet
    api.conn.push(delta(" two"))
    api.conn.at_commit = [done("I owe you twenty two")]
    session.finish()
    assert typed(api) == " I owe you 22"


def test_a_failure_stops_a_backlog_going_out(api, monkeypatch):
    gate = threading.Event()
    connect = t.realtime.connect

    def slow_connect(url, key, timeout=10):
        gate.wait(5)
        return connect(url, key)

    monkeypatch.setattr(t.realtime, "connect", slow_connect)
    session = t.MistralRealtimeSession()
    send = api.conn.send

    def failing_after_one_append(event):
        send(event)
        if event["type"] == "input_audio.append":
            session._fail("connection lost: ConnectionClosedError")

    api.conn.send = failing_after_one_append
    add_audio(3.0)  # three messages
    gate.set()
    session.finish()
    assert [e["type"] for e in api.conn.sent].count("input_audio.append") == 1


def test_a_space_ending_the_deltas_is_not_doubled_by_done(api):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("Please"), delta(" send"), delta(" "))
    api.conn.at_commit = [done("Please send 22.")]
    assert session.finish() == "Please send 22."
    assert typed(api) == " Please send 22."


def test_done_adds_what_the_deltas_missed(api):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("Send it"))
    api.conn.at_commit = [done("Send it now.")]
    assert session.finish() == "Send it now."
    assert typed(api) == " Send it now."


def test_no_answer_after_the_stop_keeps_the_recording(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.MistralRealtimeSession()
    api.conn.push(delta("Half"))
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.2 s after the stop"
    assert typed(api) == " Half"
    assert api.history.pending is not None  # for the retry key
    assert api.history.entries == [("Half", "Half")]
    assert ("❌ STREAM FAILED", "scroll_lock retries all of it") in api.shown
    assert api.beeps == ["error"]


def test_a_lost_connection_mid_dictation_keeps_the_recording_for_retry(api, capsys):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("Written."))
    api.conn.push(realtime.RealtimeError("connection lost: ConnectionClosedError"))
    wait_for(
        lambda: ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") in api.shown
    )
    sent = len(api.conn.sent)
    add_audio()
    time.sleep(4 * t.REALTIME_SEND_S)  # a sender still running would send it
    t.transcribe_and_paste(LOUD, session)
    assert len(api.conn.sent) == sent  # nothing more sent, no end
    assert typed(api) == " Written."
    assert api.history.pending is not None
    assert api.beeps == ["error"]
    assert "mistral-realtime failed: connection lost" in capsys.readouterr().out


def test_failing_before_any_word_with_final_engine_api_asks_the_api(
    api, monkeypatch, capsys
):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError(
        "could not connect to wss://api.mistral.ai/v1/audio/transcriptions/realtime: OSError"
    )
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "hello there")
    t.transcribe_and_paste(LOUD, t.MistralRealtimeSession())
    assert typed(api) == " hello there"
    assert api.history.entries == [("hello there", "hello there")]
    assert "mistral-realtime wrote nothing; asking the API" in capsys.readouterr().out


def test_a_server_error_event_ends_the_stream(api):
    session = t.MistralRealtimeSession()
    api.conn.push(
        {
            "type": "error",
            "error": {"message": {"detail": "Invalid model"}, "code": 1002},
        }
    )
    wait_for(lambda: session.failure is not None)
    assert session.failure == "Invalid model (1002)"
    session.finish()


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.refuse = realtime.RealtimeError(
        "wss://api.mistral.ai/v1/audio/transcriptions/realtime answered HTTP 401",
        refused=True,
    )
    session = t.MistralRealtimeSession()
    session.finish()
    assert forgotten == [True] and "HTTP 401" in session.failure


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.mistral_realtime_url = (
        "ws://example.com/v1/audio/transcriptions/realtime"
    )
    session = t.MistralRealtimeSession()
    session.finish()
    assert api.opened == []
    assert session.failure == (
        "refusing to send the API key to ws://example.com/v1/audio/transcriptions/realtime; use wss"
    )


def test_a_server_closing_after_done_is_no_failure(api):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("All."))
    api.conn.at_commit = [done("All."), None]  # then the server closes
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None
    assert api.history.pending is None and api.beeps == []


def test_a_server_closing_before_done_is_a_failure(api):
    session = t.MistralRealtimeSession()
    api.conn.push(delta("Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


# --- start-up ---


@pytest.fixture
def cloud(monkeypatch):
    """The api/mistral-live profile with only the realtime extra installed."""
    settings = {
        "api": None,
        "stream": True,
        "stream_engine": "mistral-realtime",
        "final_engine": "api",
        "api_url": "https://api.mistral.ai/v1/audio/transcriptions",
        "api_model": "voxtral-mini-transcribe-3",
        "api_key_env": None,
        "api_key_command": "gopass show -o some/key",
        "api_vocabulary": False,
        "realtime_model": realtime.DEFAULT_MODEL,
        "realtime_url": realtime.DEFAULT_URL,
        "mistral_realtime_model": m.DEFAULT_MODEL,
        "mistral_realtime_url": m.DEFAULT_URL,
        "mistral_realtime_delay_ms": m.DEFAULT_DELAY_MS,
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


def test_the_mistral_live_profile_loads_no_local_model(cloud, monkeypatch, capsys):
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.print_banner(t.resolve_engines())  # no faster-whisper: no exit either
    t.load_whisper_model()  # importing faster_whisper would fail
    assert (cloud.stream_engine, cloud.final_engine) == ("mistral-realtime", "api")
    assert t.whisper_model is None and loaded == []
    out = capsys.readouterr().out
    assert "No local model: mistral-realtime streams, the API retries" in out
    assert (
        "Streaming: types while you speak (mistral-realtime, voxtral-mini-transcribe-realtime-3 "
        "at wss://api.mistral.ai/v1/audio/transcriptions/realtime, delay 480 ms)"
    ) in out
    assert (
        "Retry and recordings the stream wrote nothing for: API voxtral-mini-transcribe-3"
        in out
    )
    assert "Warning" not in out


def test_the_recording_starts_a_mistral_session(cloud, monkeypatch):
    made = []
    monkeypatch.setattr(
        t, "MistralRealtimeSession", lambda: made.append("mistral") or "session"
    )
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    cloud.silence_stop_s = cloud.max_s = 0
    t.start_recording()
    assert made == ["mistral"] and t.session == "session"


def test_without_a_key_it_falls_back_at_start(cloud, monkeypatch):
    cloud.api_key_command = None
    stub = types.ModuleType("faster_whisper")
    stub.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", stub)
    warning = t.resolve_engines()
    assert cloud.stream_engine == "whisper"
    assert "stream_engine mistral-realtime needs an API key" in warning


def test_a_broken_realtime_extra_falls_back_at_start(cloud, monkeypatch, capsys):
    cloud.final_engine = None
    monkeypatch.setitem(sys.modules, "websockets.sync.client", None)  # the import fails
    module = types.ModuleType("faster_whisper")
    module.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    module.WhisperModel = lambda *a, **k: "whisper"
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    monkeypatch.setattr(t, "load_hotwords", lambda: None)
    monkeypatch.setattr(t, "whisper_model", None)
    t.resolve_engines()
    t.load_whisper_model()
    assert cloud.stream_engine == "whisper" and t.whisper_model == "whisper"
    assert "stream_engine mistral-realtime failed to load" in capsys.readouterr().out


def test_the_banner_names_the_vocabulary_sent_as_context_bias(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX", "LiveKit"]
    t.print_banner()
    out = capsys.readouterr().out
    assert "Realtime vocabulary: 2 terms as context_bias" in out
    assert "the prompt" not in out.split("API vocabulary")[0]


def test_the_banner_says_when_the_vocabulary_is_empty(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, []
    t.print_banner()
    assert (
        "Realtime vocabulary: none sent, text.vocabulary is empty"
        in capsys.readouterr().out
    )


def parse(monkeypatch, transcription):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_the_mistral_settings_default(monkeypatch):
    args = parse(monkeypatch, {"stream_engine": "mistral-realtime"})
    assert (
        args.mistral_realtime_model,
        args.mistral_realtime_url,
        args.mistral_realtime_delay_ms,
    ) == (
        "voxtral-mini-transcribe-realtime-3",
        "wss://api.mistral.ai/v1/audio/transcriptions/realtime",
        480,
    )


def test_null_mistral_settings_are_the_defaults(monkeypatch):
    args = parse(
        monkeypatch,
        {
            "mistral_realtime_model": None,
            "mistral_realtime_url": None,
            "mistral_realtime_delay_ms": None,
        },
    )
    assert (
        args.mistral_realtime_delay_ms == 480
        and args.mistral_realtime_model == m.DEFAULT_MODEL
    )


def test_the_delay_is_configurable(monkeypatch):
    assert (
        parse(
            monkeypatch, {"mistral_realtime_delay_ms": 2400}
        ).mistral_realtime_delay_ms
        == 2400
    )


@pytest.mark.parametrize("value", [0, 100, 1280, True, 480.5])
def test_a_delay_the_api_refuses_is_a_config_error(monkeypatch, capsys, value):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "mistral-realtime", "mistral_realtime_delay_ms": value})
    assert (
        "transcription.mistral_realtime_delay_ms must be 80 to 1200 in steps of 80"
        in capsys.readouterr().err
    )


def test_the_delay_is_not_checked_for_another_engine(monkeypatch):
    args = parse(monkeypatch, {"stream_engine": "whisper", "mistral_realtime_delay_ms": 600})
    assert args.stream_engine == "whisper"


@pytest.mark.parametrize("key", ["mistral_realtime_url", "mistral_realtime_model"])
@pytest.mark.parametrize("value", [False, 0, ""])
def test_a_mistral_setting_that_is_not_text_is_a_config_error(
    monkeypatch, capsys, key, value
):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "mistral-realtime", key: value})
    assert f"transcription.{key} must be text" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    [
        "ws://example.com/rt",
        "https://api.mistral.ai/v1/audio/transcriptions/realtime",
        "wss://[::1",
    ],
)
def test_a_mistral_url_the_key_may_not_go_to_is_a_config_error(
    monkeypatch, capsys, url
):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {"stream_engine": "mistral-realtime", "mistral_realtime_url": url},
        )
    assert (
        "transcription.mistral_realtime_url must be a wss:// URL"
        in capsys.readouterr().err
    )


def test_the_openai_url_is_not_checked_for_mistral(monkeypatch):
    args = parse(
        monkeypatch,
        {"stream_engine": "mistral-realtime", "realtime_url": "ws://example.com/rt"},
    )
    assert args.stream_engine == "mistral-realtime"


# --- the real client against a local server playing the API ---


@pytest.fixture
def local_api(api, monkeypatch):
    """A WebSocket server playing Voxtral Realtime: one delta per append,
    "heard N samples" in all, done after input_audio.end, then it closes."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"events": []}

    def handle(socket):
        try:  # the client must wait for session.created
            socket.recv(timeout=0.3)
            seen["early"] = True
        except TimeoutError:
            seen["early"] = False
        socket.send(json.dumps({"type": "session.created", "session": {}}))
        samples, text = 0, ""
        for message in socket:
            event = json.loads(message)
            seen["events"].append(event["type"])
            if event["type"] == "session.update":
                seen["session"] = event["session"]
                socket.send(
                    json.dumps({"type": "session.updated", "session": event["session"]})
                )
            elif event["type"] == "input_audio.append":
                samples += len(base64.b64decode(event["audio"])) // 2
            elif event["type"] == "input_audio.end":
                text = f"heard {samples} samples"
                socket.send(json.dumps(delta(text)))
                socket.send(json.dumps(done(text)))
                return  # the server closes

    def process_request(connection, request):
        seen["authorization"] = request.headers.get("Authorization")
        seen["path"] = request.path

    server = serve(handle, "localhost", 0, process_request=process_request)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.mistral_realtime_url = (
        f"ws://localhost:{port}/v1/audio/transcriptions/realtime"
    )
    yield seen
    server.shutdown()


def test_a_dictation_through_a_real_websocket(api, local_api):
    session = t.MistralRealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " heard 3200 samples"
    assert local_api["authorization"] == f"Bearer {KEY}"
    assert (
        local_api["path"]
        == f"/v1/audio/transcriptions/realtime?model={m.DEFAULT_MODEL}"
    )
    assert local_api["early"] is False
    assert local_api["events"][0] == "session.update"
    assert local_api["events"][-1] == "input_audio.end"
    assert local_api["session"]["target_streaming_delay_ms"] == 480
    assert api.history.pending is None and session.failure is None


def test_the_key_never_reaches_the_output(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    api.env.config.mistral_realtime_url = (
        "ws://localhost:9/v1/audio/transcriptions/realtime"
    )
    t.transcribe_and_paste(LOUD, t.MistralRealtimeSession())
    out = capsys.readouterr()
    assert (
        "mistral-realtime failed: could not connect to ws://localhost:9/v1/audio/transcriptions/realtime"
        in out.out
    )
    assert KEY not in out.out + out.err + repr(api.shown)


def test_an_unset_key_connects_nowhere(api, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    session = t.MistralRealtimeSession()
    session.finish()
    assert api.opened == [] and session.failure.startswith("no API key")
