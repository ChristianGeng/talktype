"""The timing line of a cloud dictation (#189): where the time went.

One `[stream] timing ENGINE: …` line per cloud session, in milliseconds
after the record key: the key, the connection, the setup's answer, the
first audio sent (and how much recorded audio went out at once), the first
text heard and written, the stop and the answer. No text, no key, no URL.
`t.stream_clock` is talktype.app's own clock (never time.monotonic, #108);
a test sets it before each step.
"""

import os
import re
import threading

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_realtime_session import (  # noqa: E402,F401
    EMPTY_COMMIT,
    KEY,
    api,
    committed,
    completed,
    delta,
    typed,
)
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

import talktype.app as t  # noqa: E402

FIELDS = [
    "key",
    "connected",
    "setup answered",
    "first audio sent",
    "first text",
    "first written",
    "stop",
    "last text",
    "answered",
]


@pytest.fixture
def clock(monkeypatch):
    """talktype.app's stream clock, set by the test: now[0] seconds."""
    now = [100.0]
    monkeypatch.setattr(t, "stream_clock", lambda: now[0])
    return now


@pytest.fixture
def lines(monkeypatch):
    logged = []
    monkeypatch.setattr(t, "log_stream", logged.append)
    return logged


def timing(lines):
    found = [line for line in lines if line.startswith("timing ")]
    assert len(found) == 1, lines
    return found[0]


def field_names(line):
    body = line.split(": ", 1)[1]
    return [re.match(r"([a-z ]+?) (?:\d|–)", part).group(1) for part in body.split(", ")]


def gated_connect(monkeypatch, api):
    """realtime.connect waits for the returned gate."""
    gate = threading.Event()
    connect = t.realtime.connect

    def slow(url, key, timeout=10):
        gate.wait(5)
        return connect(url, key)

    monkeypatch.setattr(t.realtime, "connect", slow)
    return gate


def test_one_line_with_every_step_in_order(api, clock, lines, monkeypatch):
    gate = gated_connect(monkeypatch, api)
    session = t.RealtimeSession()  # the record key: 100.0
    add_audio(0.3)
    add_audio(0.3)  # recorded while connecting: 0.6 s go out at once
    clock[0] = 100.812
    gate.set()
    wait_for(
        lambda: any(e["type"] == "input_audio_buffer.append" for e in api.conn.sent)
    )
    clock[0] = 101.930
    api.conn.push(committed("a"), delta("a", "Hello"))
    wait_for(lambda: typed(api) == " Hello")
    clock[0] = 105.200
    api.conn.at_commit = [completed("a", "Hello world"), EMPTY_COMMIT]
    session.finish()
    line = timing(lines)
    assert line == (
        "timing openai-realtime: key 0 ms, connected 812 ms, setup answered –, "
        "first audio sent 812 ms (backlog 0.6 s), first text 1930 ms, "
        "first written 1930 ms, stop 5200 ms, last text 5200 ms, answered 5200 ms"
    )
    assert field_names(line) == FIELDS


def test_the_line_holds_no_text_no_key_no_url(api, clock, lines):
    session = t.RealtimeSession()
    add_audio(0.1)
    api.conn.push(committed("a"), delta("a", "secret words"))
    wait_for(lambda: typed(api) == " secret words")
    api.conn.at_commit = [completed("a", "secret words"), EMPTY_COMMIT]
    session.finish()
    line = timing(lines)
    for leak in ("secret", "words", KEY, "wss://", "api.openai.com", "?"):
        assert leak not in line


def test_a_failed_connect_says_so_with_the_times_known(api, clock, lines):
    api.conn.refuse = t.realtime.RealtimeError("connection refused")
    session = t.RealtimeSession()
    clock[0] = 101.0
    session.finish()
    line = timing(lines)
    assert line.startswith("timing openai-realtime: key 0 ms, connected –,")
    assert "stop 1000 ms" in line
    assert line.endswith(", failed before connecting")


def test_a_stop_before_connecting_says_so(api, clock, lines, monkeypatch):
    gate = gated_connect(monkeypatch, api)
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.RealtimeSession()
    clock[0] = 100.5
    session.finish()  # the connection never came within the wait
    gate.set()
    line = timing(lines)
    assert "connected –" in line and "stop 500 ms" in line
    assert line.endswith(", failed before connecting")


def test_no_text_leaves_its_fields_open(api, clock, lines):
    session = t.RealtimeSession()
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    line = timing(lines)
    assert (
        "first text –" in line and "first written –" in line and "last text –" in line
    )
    assert "first audio sent –" in line
    assert not line.endswith(", failed")


def test_a_failed_line_never_breaks_the_dictation(api, clock, monkeypatch):
    def log(message):
        if message.startswith("timing "):
            raise OSError("stdout closed")

    monkeypatch.setattr(t, "log_stream", log)
    session = t.RealtimeSession()
    api.conn.push(committed("a"), completed("a", "Hello."))
    api.conn.at_commit = [EMPTY_COMMIT]
    assert session.finish() == "Hello."


def test_the_setup_answer_is_timed_where_there_is_one(api, clock, lines, monkeypatch):
    """Gemini waits for setupComplete; its key (in the URL) is never logged."""
    from talktype import gemini

    api.env.config.gemini_realtime_url = gemini.DEFAULT_URL
    api.env.config.gemini_realtime_model = gemini.DEFAULT_MODEL
    sent = []

    class Conn:
        def __init__(self):
            import queue

            self.inbox = queue.Queue()

        def send(self, event):
            sent.append(event)
            if "setup" in event:
                clock[0] = 100.390
                self.inbox.put({"setupComplete": {}})
            if event.get("realtimeInput", {}).get("audioStreamEnd"):
                self.inbox.put(
                    {"serverContent": {"inputTranscription": {"text": "Hallo"}}}
                )
                self.inbox.put({"serverContent": {"generationComplete": True}})

        def recv(self, timeout=None):
            return self.inbox.get(timeout=timeout or 5)

        def close(self):
            self.inbox.put(None)

        abort = close

    conn = Conn()
    monkeypatch.setattr(t.realtime, "connect", lambda url, key, **kw: conn)
    session = t.GeminiRealtimeSession()
    clock[0] = 102.0
    session.finish()
    line = timing(lines)
    assert line.startswith(
        "timing gemini-realtime: key 0 ms, connected 0 ms, setup answered 390 ms,"
    )
    assert KEY not in line and "key=" not in line


@pytest.mark.parametrize(
    "session, where",
    [
        ("RealtimeSession", None),
        ("DeepgramRealtimeSession", None),
        ("ElevenLabsRealtimeSession", None),
        ("MistralRealtimeSession", "ready"),  # session.created, before the setup
        ("GeminiRealtimeSession", "setup"),  # setupComplete
    ],
)
def test_which_engines_wait_for_a_setup_answer(session, where):
    assert getattr(t, session).SETUP_ANSWER == where


def test_a_setup_answer_is_shown_only_where_one_came(api, clock, lines):
    session = t.RealtimeSession()  # OpenAI: no answer to wait for
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert "setup answered –" in timing(lines)


def test_the_backlog_is_in_seconds_of_audio_at_any_api_rate(api, clock, lines, monkeypatch):
    """OpenAI gets 24 kHz: the resampled audio is counted at the API's rate."""
    gate = gated_connect(monkeypatch, api)
    session = t.RealtimeSession()
    assert session.RATE == 24000
    add_audio(0.5)
    add_audio(0.5)
    gate.set()
    wait_for(lambda: any(e["type"] == "input_audio_buffer.append" for e in api.conn.sent))
    api.conn.at_commit = [EMPTY_COMMIT]
    session.finish()
    assert "(backlog 1.0 s)" in timing(lines)


def test_the_line_comes_also_when_finish_raises(api, clock, lines, monkeypatch):
    session = t.RealtimeSession()
    api.conn.at_commit = [EMPTY_COMMIT]

    def broken():
        raise RuntimeError("a bug in the flush")

    monkeypatch.setattr(session._transcript, "flush", broken)
    with pytest.raises(RuntimeError):
        session.finish()
    assert timing(lines).startswith("timing openai-realtime:")

