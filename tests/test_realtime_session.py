"""RealtimeSession: OpenAI's Realtime API while you speak (#126).

A fake connection stands in for the WebSocket, so no test reaches the
network; the last tests run the real client against a local server. The
routes are recorded instead of typing (test_replacements_session's env).
"""

import argparse
import importlib.machinery
import json
import os
import queue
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

from test_nemotron_pending import LOUD, PendingHistory  # noqa: E402
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

from talktype import apikey, engines, numerals, realtime  # noqa: E402
import talktype.app as t  # noqa: E402

KEY = "sk-test-not-a-real-key"
REAL_CONNECT = realtime.connect  # the api fixture replaces it


def committed(item):
    return {"type": "input_audio_buffer.committed", "item_id": item}


def delta(item, text):
    return {
        "type": "conversation.item.input_audio_transcription.delta",
        "item_id": item,
        "delta": text,
    }


def completed(item, text):
    return {
        "type": "conversation.item.input_audio_transcription.completed",
        "item_id": item,
        "transcript": text,
    }


def stopped(item):
    return {"type": "input_audio_buffer.speech_stopped", "item_id": item, "audio_end_ms": 900}


def turn(item, text):
    return [committed(item), delta(item, text), completed(item, text)]


EMPTY_COMMIT = {
    "type": "error",
    "error": {
        "code": "input_audio_buffer_commit_empty",
        "message": "empty",
        "event_id": realtime.FINAL_COMMIT_ID,
    },
}


class FakeConnection:
    """The Realtime API: records what is sent; the test (or at_commit) answers."""

    def __init__(self, at_commit=()):
        self.sent = []
        self.inbox = queue.Queue()
        self.at_commit = list(at_commit)  # events answering the last commit
        self.closed = False

    def send(self, event):
        self.sent.append(event)
        if event["type"] == "input_audio_buffer.commit":
            self.push(*self.at_commit)

    def push(self, *events):
        for event in events:
            self.inbox.put(event)

    def recv(self, timeout=None):
        try:
            event = self.inbox.get(timeout=timeout)
        except queue.Empty:
            raise realtime.RealtimeError(f"no answer within {timeout:g} s", timeout=True) from None
        if isinstance(event, Exception):
            raise event
        return event

    def close(self):
        self.closed = True
        self.inbox.put(None)

    def abort(self):
        self.aborted = True
        self.close()

    def audio(self):
        """The audio sent, as 16-bit samples."""
        import base64

        pcm = b"".join(
            base64.b64decode(e["audio"])
            for e in self.sent
            if e["type"] == "input_audio_buffer.append"
        )
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(env, monkeypatch):  # noqa: F811
    """A fake connection, opened by RealtimeSession through realtime.connect."""
    env.config.realtime_url = realtime.DEFAULT_URL
    env.config.realtime_model = "gpt-4o-mini-transcribe"
    env.config.retry_hotkey = "scroll_lock"
    env.config.api_vocabulary = False
    monkeypatch.setenv("TALKTYPE_TEST_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TALKTYPE_TEST_KEY"))
    history = PendingHistory()
    monkeypatch.setattr(t, "history", history)
    shown, beeps = [], []
    monkeypatch.setattr(
        t, "show_status", lambda status, detail="": shown.append((status, detail))
    )
    monkeypatch.setattr(t, "beep_error", lambda: beeps.append("error"))
    conn = FakeConnection()
    opened = []

    def connect(url, key, timeout=10):
        opened.append((url, key))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    conn.refuse = None
    monkeypatch.setattr(t.realtime, "connect", connect)
    return argparse.Namespace(
        conn=conn, opened=opened, env=env, history=history, shown=shown, beeps=beeps
    )


def typed(api):
    return "".join(text for text, _ in api.env.written)


def test_words_are_written_while_you_speak(api):
    session = t.RealtimeSession()
    add_audio()
    api.conn.push(committed("a"), delta("a", "Hello"))
    wait_for(lambda: typed(api) == " Hello")  # before the stop
    api.conn.push(delta("a", " world"), completed("a", "Hello world"))
    api.conn.at_commit = [EMPTY_COMMIT]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world"
    assert api.history.entries == [("Hello world", "Hello world")]
    assert api.history.pending is None
    assert api.beeps == [] and api.conn.closed


def test_the_session_is_set_up_and_the_key_sent_once(api):
    api.env.config.language = "de"
    session = t.RealtimeSession()
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert api.opened == [(realtime.DEFAULT_URL, KEY)]
    first = api.conn.sent[0]
    assert first == realtime.session_update("gpt-4o-mini-transcribe", "de")
    assert api.conn.sent[-1] == realtime.commit()


def test_the_vocabulary_goes_as_the_prompt_with_api_vocabulary(api):
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    session = t.RealtimeSession()
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    prompt = api.conn.sent[0]["session"]["audio"]["input"]["transcription"]["prompt"]
    assert prompt == "Glossary: ONNX, LiveKit."


def test_the_recording_goes_out_whole_at_24_khz(api):
    session = t.RealtimeSession()
    for _ in range(5):
        add_audio(0.1)  # 0.1 as float: 3276 as PCM16
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    samples = api.conn.audio()
    assert len(samples) == 5 * 2400 - 1
    assert set(samples.tolist()) == {3276}


def test_audio_recorded_while_connecting_is_not_lost(api, monkeypatch):
    gate = threading.Event()
    connect = t.realtime.connect

    def slow_connect(url, key, timeout=10):
        gate.wait(5)
        return connect(url, key)

    monkeypatch.setattr(t.realtime, "connect", slow_connect)
    session = t.RealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    gate.set()
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert len(api.conn.audio()) == 2 * 2400 - 1


def test_turns_completing_out_of_order_are_written_in_order(api):
    session = t.RealtimeSession()
    api.conn.push(committed("a"), committed("b"), completed("b", "second."))
    api.conn.at_commit = [completed("a", "First."), EMPTY_COMMIT]
    text = session.finish()
    assert typed(api) == " First. second."
    assert text == "First. second."


def test_the_replacements_apply(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "I use cloud"), *turn("b", "code daily"))
    api.conn.at_commit = [EMPTY_COMMIT]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " I use Claude Code daily"
    assert api.history.entries == [
        ("I use Claude Code daily", "I use cloud code daily")
    ]


def test_a_number_is_written_when_its_turn_ends(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.RealtimeSession()
    api.conn.push(committed("a"), delta("a", "I owe you twenty"))
    wait_for(lambda: typed(api) == " I owe you")  # twenty waits: twenty two?
    api.conn.push(completed("a", "I owe you twenty"))
    wait_for(
        lambda: typed(api) == " I owe you 20"
    )  # the pause: written, still recording
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert typed(api) == " I owe you 20"


def test_the_last_turn_is_awaited_after_the_stop(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "One."))
    api.conn.at_commit = [committed("b"), delta("b", "Two"), completed("b", "Two.")]
    assert session.finish() == "One. Two."
    assert session.failure is None


def test_a_server_commit_just_before_ours_does_not_cut_the_last_turn(api):
    session = t.RealtimeSession()
    # The server's VAD commits a turn right as we commit; ours answers later.
    api.conn.at_commit = [stopped("a"), *turn("a", "One.")]

    def answer_late():
        wait_for(lambda: typed(api) == " One.")
        time.sleep(0.5)
        api.conn.push(*turn("b", "Two."))

    threading.Thread(target=answer_late, daemon=True).start()
    assert session.finish() == "One. Two."


def test_no_answer_after_the_stop_keeps_the_recording(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.RealtimeSession()
    api.conn.push(committed("a"), delta("a", "Half"))
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.2 s after the stop"
    assert typed(api) == " Half"
    assert api.history.pending is not None  # for the retry key
    assert api.history.entries == [("Half", "Half")]
    assert ("❌ STREAM FAILED", "scroll_lock retries all of it") in api.shown
    assert api.beeps == ["error"]


def test_a_lost_connection_mid_dictation_keeps_the_recording_for_retry(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "Written."))
    api.conn.push(realtime.RealtimeError("connection lost: ConnectionClosedError"))
    wait_for(lambda: ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") in api.shown)
    sent = len(api.conn.sent)
    add_audio()
    time.sleep(4 * t.REALTIME_SEND_S)  # a sender still running would send it
    t.transcribe_and_paste(LOUD, session)
    assert len(api.conn.sent) == sent  # nothing more sent, no commit
    assert typed(api) == " Written."
    assert api.history.pending is not None
    assert ("❌ STREAM FAILED", "scroll_lock retries all of it") in api.shown
    assert api.beeps == ["error"]  # once, when it failed


def test_failing_before_any_word_with_final_engine_api_asks_the_api(api, monkeypatch):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError(
        "could not connect to wss://api.openai.com/v1/realtime: OSError"
    )
    asked = []
    monkeypatch.setattr(
        t, "transcribe_api", lambda wav, kind="final": asked.append(wav) or "hello there"
    )
    session = t.RealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    assert len(asked) == 1
    assert typed(api) == " hello there"
    assert api.history.entries == [("hello there", "hello there")]
    assert api.history.pending is None


def test_failing_before_any_word_keeps_the_recording_for_whisper(api):
    api.conn.refuse = realtime.RealtimeError(
        "could not connect to wss://api.openai.com/v1/realtime: OSError"
    )
    session = t.RealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == ""
    assert api.history.pending is not None and api.history.entries == []
    assert ("❌ STREAM FAILED", "scroll_lock retries it") in api.shown


def test_a_server_error_event_ends_the_stream(api):
    session = t.RealtimeSession()
    api.conn.push(
        {
            "type": "error",
            "error": {"message": "Invalid model", "code": "invalid_value"},
        }
    )
    wait_for(lambda: session.failure is not None)
    assert session.failure == "Invalid model (invalid_value)"
    session.finish()


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.refuse = realtime.RealtimeError(
        "wss://api.openai.com/v1/realtime answered HTTP 401", refused=True
    )
    session = t.RealtimeSession()
    session.finish()
    assert forgotten == [True]
    assert "HTTP 401" in session.failure


def test_without_a_key_nothing_connects(api, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    session = t.RealtimeSession()
    session.finish()
    assert api.opened == []
    assert session.failure.startswith("no API key")


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.realtime_url = "ws://example.com/v1/realtime"
    session = t.RealtimeSession()
    session.finish()
    assert api.opened == []
    assert (
        session.failure
        == "refusing to send the API key to ws://example.com/v1/realtime; use wss"
    )


def test_the_key_never_reaches_the_output(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)  # the real client
    api.env.config.realtime_url = "ws://localhost:9/v1/realtime?intent=transcription"
    session = t.RealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert (
        "openai-realtime failed: could not connect to ws://localhost:9/v1/realtime"
        in out.out
    )
    assert KEY not in out.out + out.err + repr(api.shown)


def test_a_bug_in_the_session_thread_does_not_hang_the_stop(api, monkeypatch):
    monkeypatch.setattr(t.realtime, "session_update", lambda *a: 1 / 0)
    session = t.RealtimeSession()
    session.finish()
    assert session.failure == "unexpected ZeroDivisionError"


def test_a_refused_last_commit_keeps_the_recording(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "Send it"))
    api.conn.at_commit = [
        {"type": "error", "error": {"code": "server_error", "message": "busy", "event_id": realtime.FINAL_COMMIT_ID}}
    ]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "busy (server_error)"
    assert typed(api) == " Send it"
    assert api.history.pending is not None


def test_a_later_turn_completing_first_does_not_cut_a_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.RealtimeSession()
    api.conn.push(committed("a"), delta("a", "I owe you twenty"), committed("b"), completed("b", "Thanks."))
    wait_for(lambda: typed(api) == " I owe you")
    api.conn.push(delta("a", " two"), completed("a", "I owe you twenty two"))
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert typed(api) == " I owe you 22 Thanks."


def test_a_model_without_turns_types_before_the_stop(api):
    api.env.config.realtime_model = "gpt-live-transcribe"
    session = t.RealtimeSession()
    api.conn.push(delta("x", "Live"), delta("x", " words"))
    wait_for(lambda: typed(api) == " Live words")  # nothing committed yet
    api.conn.at_commit = [committed("x"), completed("x", "Live words.")]
    assert session.finish() == "Live words."
    assert api.conn.sent[0]["session"]["audio"]["input"]["turn_detection"] is None


class StallingConnection(FakeConnection):
    """A network that stops taking data: send blocks until abort()."""

    def __init__(self):
        super().__init__()
        self.released = threading.Event()

    def send(self, event):
        if event["type"] != "session.update":
            self.released.wait(10)
            raise realtime.RealtimeError("sending failed: ConnectionClosedError")
        super().send(event)

    def abort(self):
        self.released.set()
        super().abort()


def test_a_stalled_network_does_not_keep_talktype_busy(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.3)
    stalled = StallingConnection()
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, timeout=10: stalled)
    session = t.RealtimeSession()
    add_audio()
    wait_for(lambda: session._fed)  # the sender is blocked in send
    started = time.monotonic()
    t.transcribe_and_paste(LOUD, session)
    assert time.monotonic() - started < 3
    assert session.failure == "sending did not finish within 0.3 s after the stop"
    assert stalled.released.is_set()  # aborted
    assert api.history.pending is not None


def test_a_key_read_after_the_deadline_opens_no_connection(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    gate = threading.Event()
    monkeypatch.setattr(t.api_key, "get", lambda: gate.wait(5) and KEY)
    session = t.RealtimeSession()
    session.finish()
    assert session.failure.startswith("sending did not finish")
    gate.set()
    session._thread.join(5)
    assert api.opened == []  # the key never went out


def test_a_short_failed_recording_is_kept_for_retry(api):
    api.conn.refuse = realtime.RealtimeError("could not connect to wss://api.openai.com/v1/realtime: OSError")
    session = t.RealtimeSession()
    t.transcribe_and_paste(np.full(t.SAMPLE_RATE // 4, 0.05, np.float32), session)  # 250 ms
    assert api.history.pending is not None
    assert ("❌ STREAM FAILED", "scroll_lock retries it") in api.shown


def test_no_last_commit_after_a_failure_during_the_last_append(api):
    session = t.RealtimeSession()
    add_audio()
    wait_for(lambda: api.conn.audio().size)
    send = api.conn.send

    def failing_last_append(event):
        if event["type"] == "input_audio_buffer.append" and session._stop.is_set():
            session._fail("connection lost: ConnectionClosedError")
        send(event)

    api.conn.send = failing_last_append
    add_audio()
    session.finish()
    assert [e["type"] for e in api.conn.sent].count("input_audio_buffer.commit") == 0


def test_a_failed_stream_keeps_its_status_while_queued_words_are_typed(api):
    session = t.RealtimeSession()
    api.conn.push({"type": "error", "error": {"message": "boom"}})
    wait_for(lambda: session.failure is not None)
    api.conn.push(*turn("a", "Late words."))
    session.finish()
    statuses = [status for status, _ in api.shown]
    assert "📝 TYPING" not in statuses[statuses.index("⚠️ STREAM FAILED") :]


def test_the_api_rescue_types_no_line_breaks(api, monkeypatch):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError("could not connect to wss://api.openai.com/v1/realtime: OSError")
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "ls\nrm x")
    t.transcribe_and_paste(LOUD, t.RealtimeSession())
    assert typed(api) == " ls rm x"


def test_the_api_retry_types_no_line_breaks(api, monkeypatch):
    api.env.config.final_engine = "api"
    api.history.pending = t.to_wav(LOUD).read()
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "ls\nrm x")
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert api.env.pasted == [" ls rm x"]


def test_a_failure_still_beeps_when_the_log_is_closed(api, monkeypatch):
    def closed(message):
        raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(t, "log_stream", closed)
    session = t.RealtimeSession()
    api.conn.push({"type": "error", "error": {"message": "boom"}})
    wait_for(lambda: ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") in api.shown)
    assert api.beeps == ["error"]
    session.finish()


def test_a_malformed_event_fails_at_once(api):
    session = t.RealtimeSession()
    api.conn.push({"type": "error", "error": "not an object"})
    wait_for(lambda: session.failure is not None)
    assert session.failure == "unexpected AttributeError in a server event"
    session.finish()


def test_a_failure_after_the_stop_does_not_say_recording_goes_on(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.RealtimeSession()
    session.finish()
    assert ("⚠️ STREAM FAILED", "Kept for the retry key") in api.shown
    assert ("⚠️ STREAM FAILED", "Recording goes on, for the retry key") not in api.shown


def test_a_server_closing_after_the_last_turn_is_no_failure(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "All."))
    api.conn.at_commit = [EMPTY_COMMIT, None]  # then the server closes
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None
    assert api.history.pending is None and api.beeps == []


def test_a_server_closing_before_the_last_turn_is_a_failure(api):
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


def test_words_after_the_stop_check_the_focus_once(api, monkeypatch):
    checked = []
    monkeypatch.setattr(t, "require_focus", lambda live, pinning=False: checked.append(len(api.env.written)))
    session = t.RealtimeSession()
    api.conn.push(*turn("a", "Before."))
    wait_for(lambda: typed(api) == " Before.")
    api.conn.at_commit = [*turn("b", "After.")]
    session.finish()
    assert typed(api) == " Before. After."
    assert checked == [1]  # the focus checked once, before the words after the stop


# --- start-up ---


@pytest.fixture
def cloud(monkeypatch):
    """The cloud profile with only the realtime extra installed."""
    settings = {
        "api": None,
        "stream": True,
        "stream_engine": "openai-realtime",
        "final_engine": "api",
        "api_url": "https://api.openai.com/v1/audio/transcriptions",
        "api_model": "gpt-4o-mini-transcribe",
        "api_key_env": None,
        "api_key_command": "gopass show -o some/key",
        "api_vocabulary": False,
        "realtime_model": realtime.DEFAULT_MODEL,
        "realtime_url": realtime.DEFAULT_URL,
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
    # check_realtime() imports the sync client.
    for name in ("websockets.sync", "websockets.sync.client"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    return t.config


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
    assert cloud.stream_engine == "openai-realtime"
    t.load_whisper_model()
    assert cloud.stream_engine == "whisper" and t.whisper_model == "whisper"
    assert "stream_engine openai-realtime failed to load" in capsys.readouterr().out


def test_the_cloud_profile_loads_no_local_model(cloud, monkeypatch, capsys):
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.print_banner(t.resolve_engines())  # no faster-whisper: no exit either
    t.load_whisper_model()  # importing faster_whisper would fail
    assert (cloud.stream_engine, cloud.final_engine) == ("openai-realtime", "api")
    assert t.whisper_model is None and loaded == []
    out = capsys.readouterr().out
    assert "No local model: openai-realtime streams, the API retries" in out
    assert (
        "Streaming: types while you speak (openai-realtime, gpt-4o-mini-transcribe at wss://api.openai.com/v1/realtime)"
        in out
    )
    assert (
        "Retry and recordings the stream wrote nothing for: API gpt-4o-mini-transcribe"
        in out
    )
    assert "Warning" not in out


def test_openai_realtime_with_final_engine_whisper_loads_whisper(cloud, monkeypatch):
    cloud.final_engine = "whisper"
    module = types.ModuleType("faster_whisper")
    module.WhisperModel = lambda *a, **k: "whisper"
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    monkeypatch.setattr(t, "load_hotwords", lambda: None)
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.load_whisper_model()
    assert t.whisper_model == "whisper" and loaded == []


def test_an_unset_key_variable_falls_back_at_start(cloud, monkeypatch, capsys):
    cloud.api_key_command, cloud.api_key_env = None, "TALKTYPE_TEST_UNSET_KEY"
    monkeypatch.delenv("TALKTYPE_TEST_UNSET_KEY", raising=False)
    for module in ("faster_whisper", "onnx_asr"):
        stub = types.ModuleType(module)
        stub.__spec__ = importlib.machinery.ModuleSpec(module, None)
        monkeypatch.setitem(sys.modules, module, stub)
    warning = t.resolve_engines()
    assert cloud.stream_engine == "parakeet"
    assert "openai-realtime needs an API key" in warning


def test_a_blank_key_command_is_no_key(cloud, monkeypatch):
    cloud.api_key_command = "   "
    for module in ("faster_whisper",):
        stub = types.ModuleType(module)
        stub.__spec__ = importlib.machinery.ModuleSpec(module, None)
        monkeypatch.setitem(sys.modules, module, stub)
    assert "openai-realtime needs an API key" in t.resolve_engines()


def test_a_realtime_client_failing_as_it_loads_falls_back(cloud, monkeypatch, capsys):
    import builtins

    real_import = builtins.__import__

    def failing(name, *args, **kwargs):
        if name == "websockets.sync.client":
            raise RuntimeError("broken install")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", failing)
    cloud.final_engine = None
    module = types.ModuleType("faster_whisper")
    module.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    module.WhisperModel = lambda *a, **k: "whisper"
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    monkeypatch.setattr(t, "load_hotwords", lambda: None)
    monkeypatch.setattr(t, "whisper_model", None)
    t.resolve_engines()
    t.load_whisper_model()
    assert cloud.stream_engine == "whisper"
    assert "openai-realtime failed to load (broken install)" in capsys.readouterr().out


def test_a_set_key_variable_streams_with_openai_realtime(cloud, monkeypatch):
    cloud.api_key_command, cloud.api_key_env = None, "TALKTYPE_TEST_SET_KEY"
    monkeypatch.setenv("TALKTYPE_TEST_SET_KEY", "sk-x")
    assert t.resolve_engines() is None
    assert cloud.stream_engine == "openai-realtime"


def test_the_banner_names_the_vocabulary_sent_to_the_realtime_api(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX", "LiveKit"]
    cloud.final_engine = "whisper"
    t.print_banner()
    out = capsys.readouterr().out
    assert "Realtime vocabulary: 2 terms as the prompt" in out
    assert "no API is in use" not in out


def test_the_banner_claims_no_prompt_the_session_does_not_send(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX"]
    cloud.realtime_url = "wss://api.mistral.ai/v1/realtime"
    t.print_banner()
    assert "Realtime vocabulary: none sent, this realtime_url takes no prompt" in capsys.readouterr().out


def test_the_banner_says_gpt_realtime_whisper_gets_no_prompt(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX"]
    cloud.realtime_model = "gpt-realtime-whisper"
    t.print_banner()
    assert "Realtime vocabulary: none sent, gpt-realtime-whisper takes no prompt" in capsys.readouterr().out


def parse(monkeypatch, transcription):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_the_realtime_settings_default(monkeypatch):
    args = parse(monkeypatch, {"stream_engine": "openai-realtime"})
    assert (args.realtime_model, args.realtime_url) == (
        realtime.DEFAULT_MODEL,
        realtime.DEFAULT_URL,
    )


@pytest.mark.parametrize("key", ["realtime_url", "realtime_model"])
@pytest.mark.parametrize("value", [False, 0, ""])
def test_a_realtime_setting_that_is_not_text_is_a_config_error(monkeypatch, capsys, key, value):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "openai-realtime", key: value})
    assert f"transcription.{key} must be text" in capsys.readouterr().err


def test_null_realtime_settings_are_the_defaults(monkeypatch):
    args = parse(monkeypatch, {"realtime_url": None, "realtime_model": None})
    assert (args.realtime_model, args.realtime_url) == (realtime.DEFAULT_MODEL, realtime.DEFAULT_URL)


def test_the_realtime_model_is_configurable(monkeypatch):
    args = parse(monkeypatch, {"realtime_model": "gpt-4o-transcribe"})
    assert args.realtime_model == "gpt-4o-transcribe"


@pytest.mark.parametrize(
    "url",
    [
        "ws://example.com/v1/realtime",
        "https://api.openai.com/v1/realtime",
        "wss://[::1",
        "wss:///v1/realtime",
    ],
)
def test_a_realtime_url_the_key_may_not_go_to_is_a_config_error(
    monkeypatch, capsys, url
):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "openai-realtime", "realtime_url": url})
    assert "transcription.realtime_url must be a wss:// URL" in capsys.readouterr().err


def test_ws_to_this_machine_is_allowed(monkeypatch):
    args = parse(
        monkeypatch,
        {
            "stream_engine": "openai-realtime",
            "realtime_url": "ws://localhost:8000/v1/realtime",
        },
    )
    assert args.realtime_url == "ws://localhost:8000/v1/realtime"


# --- the real client against a local server playing the API ---

@pytest.fixture
def local_api(api, monkeypatch):
    """A WebSocket server that transcribes each commit as "heard N samples"."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"events": []}

    def handle(socket):
        samples = 0
        for message in socket:
            event = json.loads(message)
            seen["events"].append(event["type"])
            if event["type"] == "input_audio_buffer.append":
                import base64

                samples += len(base64.b64decode(event["audio"])) // 2
            elif event["type"] == "input_audio_buffer.commit":
                socket.send(json.dumps(committed("item_1")))
                socket.send(json.dumps(delta("item_1", f"heard {samples}")))
                socket.send(json.dumps(delta("item_1", " samples")))
                socket.send(json.dumps(completed("item_1", f"heard {samples} samples")))

    def process_request(connection, request):
        seen["authorization"] = request.headers.get("Authorization")

    server = serve(handle, "localhost", 0, process_request=process_request)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.realtime_url = (
        f"ws://localhost:{port}/v1/realtime?intent=transcription"
    )
    yield seen
    server.shutdown()


def test_a_dictation_through_a_real_websocket(api, local_api):
    session = t.RealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " heard 4799 samples"
    assert local_api["authorization"] == f"Bearer {KEY}"
    assert local_api["events"][0] == "session.update"
    assert local_api["events"][-1] == "input_audio_buffer.commit"
    assert api.history.pending is None and session.failure is None
