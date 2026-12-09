"""OpenAI Realtime transcription without the network (#126). No display needed.

The events, the resampling and the turn ordering are checked here; the
session that sends and writes them is in test_realtime_session.py.
"""

import base64
import json
import threading

import numpy as np
import pytest

from talktype import realtime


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


def committed(item, previous=None):
    return {
        "type": "input_audio_buffer.committed",
        "item_id": item,
        "previous_item_id": previous,
    }


def feed(transcript, *events):
    return "".join(transcript.handle(event) for event in events)


# --- events sent ---


def test_the_session_update_is_a_ga_transcription_session():
    event = realtime.session_update("gpt-4o-mini-transcribe", "de", "Glossary: ONNX.")
    assert event["type"] == "session.update"
    session = event["session"]
    assert session["type"] == "transcription"
    audio = session["audio"]["input"]
    assert audio["format"] == {"type": "audio/pcm", "rate": 24000}
    assert audio["transcription"] == {
        "model": "gpt-4o-mini-transcribe",
        "language": "de",
        "prompt": "Glossary: ONNX.",
    }
    assert audio["turn_detection"]["type"] == "server_vad"
    json.dumps(event)  # goes out as JSON


def test_no_language_and_no_prompt_send_neither():
    transcription = realtime.session_update("gpt-4o-transcribe")["session"]["audio"][
        "input"
    ]["transcription"]
    assert transcription == {"model": "gpt-4o-transcribe"}


@pytest.mark.parametrize("model", realtime.NO_VAD_MODELS)
def test_models_without_vad_get_none_and_a_language_list(model):
    audio = realtime.session_update(model, "en")["session"]["audio"]["input"]
    assert audio["turn_detection"] is None
    assert audio["transcription"]["languages"] == ["en"]
    assert "language" not in audio["transcription"]


def test_gpt_realtime_whisper_gets_no_prompt():
    transcription = realtime.session_update(
        "gpt-realtime-whisper", None, "Glossary: X."
    )["session"]["audio"]["input"]["transcription"]
    assert "prompt" not in transcription


def test_the_session_update_does_not_share_the_vad_settings():
    realtime.session_update("gpt-4o-mini-transcribe")["session"]["audio"]["input"][
        "turn_detection"
    ]["threshold"] = 0.9
    assert realtime.VAD["threshold"] == 0.5


def test_append_carries_the_audio_as_base64():
    event = realtime.append(b"\x01\x02\x03\x04")
    assert event["type"] == "input_audio_buffer.append"
    assert base64.b64decode(event["audio"]) == b"\x01\x02\x03\x04"


def test_the_last_commit_has_its_own_event_id():
    assert realtime.commit() == {
        "type": "input_audio_buffer.commit",
        "event_id": realtime.FINAL_COMMIT_ID,
    }


def test_the_default_url_opens_a_transcription_session_without_a_model():
    assert (
        realtime.DEFAULT_URL == "wss://api.openai.com/v1/realtime?intent=transcription"
    )
    assert "model=" not in realtime.DEFAULT_URL


# --- audio ---


def test_pcm16_is_little_endian_and_clipped():
    pcm = realtime.pcm16(np.array([0.0, 0.5, -1.0, 2.0, -2.0], np.float32))
    samples = np.frombuffer(pcm, "<i2")
    assert samples.tolist() == [0, 16383, -32767, 32767, -32767]
    assert pcm[2:4] == (16383).to_bytes(2, "little", signed=True)


def test_pcm16_takes_the_recorded_column_shape():
    assert len(realtime.pcm16(np.zeros((800, 1), np.float32))) == 1600


def test_resampling_makes_three_samples_of_two():
    out = realtime.Resampler(16000, 24000).feed(np.zeros(16000, np.float32))
    assert len(out) == 23999  # the last one would lie after the last input sample


def test_resampling_interpolates_linearly():
    out = realtime.Resampler(16000, 24000).feed(
        np.array([0.0, 0.3, 0.6, 0.9], np.float32)
    )
    np.testing.assert_allclose(out, [0.0, 0.2, 0.4, 0.6, 0.8], atol=1e-6)


@pytest.mark.parametrize(
    "sizes", [[1, 1, 1, 1, 1, 1, 1], [3, 4], [1600, 1601, 7, 1], [2, 0, 5]]
)
def test_blocks_resample_as_the_whole_recording(sizes):
    rng = np.random.default_rng(1)
    audio = rng.uniform(-1, 1, sum(sizes)).astype(np.float32)
    whole = realtime.Resampler(16000, 24000).feed(audio)
    resampler, parts, start = realtime.Resampler(16000, 24000), [], 0
    for size in sizes:
        parts.append(resampler.feed(audio[start : start + size]))
        start += size
    np.testing.assert_array_equal(np.concatenate(parts), whole)


def test_a_long_recording_does_not_drift():
    resampler = realtime.Resampler(16000, 24000)
    made = sum(
        len(resampler.feed(np.zeros(1600, np.float32))) for _ in range(600)
    )  # 60 s
    assert made == 60 * 24000 - 1


# --- the transcript ---


def test_deltas_of_the_open_turn_are_written_at_once():
    transcript = realtime.Transcript()
    assert transcript.handle(committed("a")) == ""
    assert transcript.handle(delta("a", "Hello")) == " Hello"
    assert transcript.handle(delta("a", " world")) == " world"
    assert transcript.handle(completed("a", "Hello world")) == ""
    assert transcript.turns == 1


def test_turns_are_separated_by_a_space():
    transcript = realtime.Transcript()
    text = feed(
        transcript,
        committed("a"),
        delta("a", "One."),
        completed("a", "One."),
        committed("b", "a"),
        delta("b", "Two."),
        completed("b", "Two."),
    )
    assert text == " One. Two."


def test_a_later_turn_waits_for_the_one_before():
    transcript = realtime.Transcript()
    assert (
        feed(
            transcript,
            committed("a"),
            committed("b"),
            delta("b", "second"),
            completed("b", "second"),
        )
        == ""
    )
    assert transcript.handle(delta("a", "first")) == " first"
    assert transcript.handle(completed("a", "first")) == " second"
    assert transcript.done() is False  # no last commit yet


def test_the_completed_transcript_adds_what_the_deltas_missed():
    transcript = realtime.Transcript()
    assert feed(transcript, committed("a"), delta("a", "Hello")) == " Hello"
    assert transcript.handle(completed("a", "Hello world.")) == " world."


def test_a_transcript_differing_from_the_written_deltas_adds_nothing():
    transcript = realtime.Transcript()
    feed(transcript, committed("a"), delta("a", "Hello wor"))
    assert transcript.handle(completed("a", "Hello, world.")) == ""
    assert feed(transcript, committed("b"), delta("b", "Next")) == " Next"


def test_a_turn_without_deltas_is_written_when_complete():
    transcript = realtime.Transcript()
    assert (
        feed(transcript, committed("a"), completed("a", "Whole turn."))
        == " Whole turn."
    )


def test_an_empty_turn_writes_nothing():
    transcript = realtime.Transcript()
    assert (
        feed(
            transcript,
            committed("a"),
            completed("a", ""),
            committed("b"),
            delta("b", "x"),
        )
        == " x"
    )


def test_a_leading_blank_delta_still_gets_one_space():
    transcript = realtime.Transcript()
    assert feed(transcript, committed("a"), delta("a", " "), delta("a", "Hi")) == " Hi"


def test_deltas_before_any_commit_are_written_at_once():
    # Models without turn detection commit only at the stop.
    transcript = realtime.Transcript()
    assert transcript.handle(delta("a", "live")) == " live"
    assert transcript.handle(delta("a", " words")) == " words"
    transcript.committing()
    assert feed(transcript, committed("a"), completed("a", "live words.")) == "."
    assert transcript.done() and transcript.order == ["a"]


def test_deltas_of_an_uncommitted_item_wait_while_a_turn_is_open():
    transcript = realtime.Transcript()
    assert feed(transcript, committed("a"), delta("a", "one")) == " one"
    assert transcript.handle(delta("b", "two")) == ""
    assert transcript.handle(completed("a", "one")) == ""
    assert transcript.handle(committed("b")) == " two"


def stopped(item):
    return {
        "type": "input_audio_buffer.speech_stopped",
        "item_id": item,
        "audio_end_ms": 1000,
    }


def test_a_vad_commit_after_ours_was_sent_is_not_its_answer():
    transcript = realtime.Transcript()
    transcript.committing()
    feed(transcript, stopped("a"), committed("a"), completed("a", "One."))
    assert not transcript.done()  # ours is still to come
    feed(transcript, committed("b"))
    assert not transcript.done()
    feed(transcript, completed("b", "Two."))
    assert transcript.done()


def test_a_refused_last_commit_with_audio_is_an_error():
    transcript = realtime.Transcript()
    transcript.committing()
    transcript.handle(
        {
            "type": "error",
            "error": {
                "code": "server_error",
                "message": "try again",
                "event_id": realtime.FINAL_COMMIT_ID,
            },
        }
    )
    assert transcript.error == "try again (server_error)"
    assert not transcript.done()


def test_line_breaks_and_control_characters_become_spaces():
    transcript = realtime.Transcript()
    text = feed(
        transcript,
        committed("a"),
        delta("a", "rm -rf x\n"),
        completed("a", "rm -rf x\nmore\x1b[A"),
    )
    assert "\n" not in text and "\x1b" not in text
    assert text == " rm -rf x more [A"


def test_turns_count_in_the_order_spoken():
    transcript = realtime.Transcript()
    pieces = [
        transcript.feed(e)
        for e in (committed("a"), committed("b"), completed("b", "two"))
    ]
    assert transcript.turns == 0 and pieces[-1] == []
    assert transcript.feed(completed("a", "one")) == [(" one", True), (" two", True)]
    assert transcript.turns == 2


def test_an_open_turn_piece_does_not_end_the_turn():
    transcript = realtime.Transcript()
    transcript.feed(committed("a"))
    assert transcript.feed(delta("a", "twenty")) == [(" twenty", False)]


def test_a_repeated_commit_event_is_one_turn():
    transcript = realtime.Transcript()
    feed(transcript, committed("a"), committed("a"))
    assert transcript.order == ["a"]


def test_done_after_the_last_commit_is_answered_and_all_turns_complete():
    transcript = realtime.Transcript()
    feed(transcript, committed("a"), delta("a", "one"))
    transcript.committing()
    assert not transcript.done()
    transcript.handle(committed("b"))
    assert not transcript.done()  # two turns still open
    feed(transcript, completed("a", "one"), completed("b", "two"))
    assert transcript.done()


def test_an_empty_last_commit_is_an_answer_not_an_error():
    transcript = realtime.Transcript()
    feed(transcript, committed("a"), completed("a", "all"))
    transcript.committing()
    transcript.handle(
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "code": "input_audio_buffer_commit_empty",
                "message": "buffer too small",
                "event_id": realtime.FINAL_COMMIT_ID,
            },
        }
    )
    assert transcript.error is None
    assert transcript.done()


def test_another_error_ends_the_session():
    transcript = realtime.Transcript()
    transcript.handle(
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "code": "invalid_event",
                "message": "bad",
            },
        }
    )
    assert transcript.error == "bad (invalid_event)"


def test_the_first_error_is_kept():
    transcript = realtime.Transcript()
    transcript.handle({"type": "error", "error": {"message": "first"}})
    transcript.handle({"type": "error", "error": {"message": "second"}})
    assert transcript.error == "first"


def test_a_failed_turn_is_an_error_and_lets_the_next_turn_through():
    transcript = realtime.Transcript()
    text = feed(
        transcript,
        committed("a"),
        committed("b"),
        delta("b", "after"),
        {
            "type": "conversation.item.input_audio_transcription.failed",
            "item_id": "a",
            "error": {"message": "audio unreadable", "code": "x"},
        },
    )
    assert text == " after"
    assert transcript.error == "a turn failed: audio unreadable (x)"


def test_unknown_and_malformed_events_are_ignored():
    transcript = realtime.Transcript()
    for event in (
        {},
        {"type": "session.updated", "session": {}},
        {"type": "input_audio_buffer.speech_started"},
    ):
        assert transcript.handle(event) == ""
    assert transcript.error is None and transcript.order == []


def test_flush_writes_what_is_known_of_open_turns_in_order():
    transcript = realtime.Transcript()
    assert (
        feed(
            transcript,
            committed("a"),
            delta("a", "one"),
            committed("b"),
            delta("b", "two"),
        )
        == " one"
    )
    assert transcript.flush() == " two"
    assert transcript.flush() == ""


def test_flush_takes_a_later_completed_turn_whole():
    transcript = realtime.Transcript()
    feed(
        transcript,
        committed("a"),
        delta("a", "one"),
        committed("b"),
        completed("b", "two."),
    )
    assert transcript.flush() == " two."


# --- the connection, against a local WebSocket server ---

@pytest.fixture
def server():
    """A local server; `handle(socket)` answers each connection."""
    # Only these tests need websockets: the pure ones above run without it.
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    seen = {}

    def start(handle, status=None):
        def process_request(connection, request):
            seen["authorization"] = request.headers.get("Authorization")
            seen["path"] = request.path
            if status:
                return connection.respond(status, "no\n")
            return None

        server = serve(handle, "localhost", 0, process_request=process_request)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        started.append(server)
        return f"ws://localhost:{port}/v1/realtime?intent=transcription", seen

    started = []
    yield start
    for server in started:
        server.shutdown()


def test_connect_sends_the_key_as_bearer_and_exchanges_json(server):
    def echo(socket):
        event = json.loads(socket.recv())
        socket.send(json.dumps({"type": "echo", "of": event["type"]}))

    url, seen = server(echo)
    conn = realtime.connect(url, "sk-test")
    conn.send({"type": "session.update"})
    assert conn.recv() == {"type": "echo", "of": "session.update"}
    assert conn.recv() is None  # the server closed
    conn.close()
    assert seen["authorization"] == "Bearer sk-test"
    assert seen["path"] == "/v1/realtime?intent=transcription"


def test_a_server_that_says_nothing_is_a_realtime_error_after_the_timeout(server):
    gate = threading.Event()
    url, _ = server(lambda socket: gate.wait(5))
    conn = realtime.connect(url, "sk-test")
    with pytest.raises(realtime.RealtimeError, match=r"^no answer within 0.2 s$") as error:
        conn.recv(timeout=0.2)
    assert error.value.timeout and not error.value.refused
    gate.set()
    conn.close()


@pytest.mark.parametrize("status,refused", [(401, True), (403, True), (500, False)])
def test_a_refused_handshake_names_the_status_without_the_key_or_query(
    server, status, refused
):
    url, _ = server(lambda socket: None, status=status)
    with pytest.raises(realtime.RealtimeError) as error:
        realtime.connect(url + "&secret=1", "sk-secret")
    assert error.value.refused is refused
    assert f"HTTP {status}" in str(error.value)
    assert "sk-secret" not in str(error.value) and "secret=1" not in str(error.value)


def test_a_server_that_is_not_there_is_a_realtime_error():
    pytest.importorskip("websockets")
    with pytest.raises(realtime.RealtimeError) as error:
        realtime.connect("ws://localhost:9/v1/realtime", "sk-x", timeout=2)
    assert "could not connect to ws://localhost:9/v1/realtime" in str(error.value)


@pytest.mark.parametrize("message", ["not json", "[1, 2]"])
def test_a_malformed_message_is_an_error(server, message):
    url, _ = server(lambda socket: socket.send(message))
    conn = realtime.connect(url, "k")
    with pytest.raises(realtime.RealtimeError, match="malformed message from the server"):
        conn.recv()
    conn.close()


def test_a_key_in_a_server_error_message_is_cut_out():
    transcript = realtime.Transcript()
    transcript.handle({"type": "error", "error": {"message": "Bad key sk-proj-ab12***yz9 given", "code": "x"}})
    assert transcript.error == "Bad key sk-[redacted] given (x)"


def test_redacted_drops_credentials_and_query():
    assert (
        realtime.redacted("wss://u:p@host:1/v1/realtime?intent=transcription")
        == "wss://host:1/v1/realtime"
    )


def test_plain_ws_to_this_machine_bypasses_a_proxy_from_the_environment(server, monkeypatch):
    # The key goes over plain ws only to this machine; a proxy would see it.
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    url, seen = server(lambda socket: None)
    realtime.connect(url, "k", timeout=2).close()
    assert seen["authorization"] == "Bearer k"


def test_abort_ends_a_blocked_receive(server):
    gate = threading.Event()
    url, _ = server(lambda socket: gate.wait(5))
    conn = realtime.connect(url, "k")
    results = []
    reader = threading.Thread(target=lambda: results.append(_recv(conn)))
    reader.start()
    conn.abort()
    reader.join(3)
    gate.set()
    assert not reader.is_alive()
    assert results and results[0] in (None, "error")


def _recv(conn):
    try:
        return conn.recv()
    except realtime.RealtimeError:
        return "error"


def test_a_line_break_run_split_across_deltas_keeps_the_rest_of_the_turn():
    transcript = realtime.Transcript()
    text = feed(
        transcript,
        committed("a"),
        delta("a", "First line\n"),
        delta("a", "\nSecond line"),
        completed("a", "First line\n\nSecond line ends here."),
    )
    assert text == " First line  Second line ends here."


def test_a_refusal_when_entering_the_connection_still_counts_as_refused(monkeypatch):
    # A websockets that shakes hands in __enter__ must still report 401 as refused.
    pytest.importorskip("websockets")
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    class Lazy:
        def __enter__(self):
            raise InvalidStatus(Response(401, "Unauthorized", Headers()))

    monkeypatch.setattr("websockets.sync.client.connect", lambda url, **options: Lazy())
    with pytest.raises(realtime.RealtimeError) as error:
        realtime.connect("wss://api.openai.com/v1/realtime?intent=transcription", "sk-x")
    assert error.value.refused
    assert str(error.value) == "wss://api.openai.com/v1/realtime answered HTTP 401"


def test_control_characters_in_an_error_become_spaces():
    tr = realtime.Transcript()
    tr.feed({"type": "error", "error": {"message": "bad\x1b[2Jthing", "code": "c\n"}})
    assert tr.error == "bad [2Jthing (c )"


def test_a_key_in_the_error_code_is_cut_too():
    tr = realtime.Transcript()
    tr.feed({"type": "error", "error": {"message": "bad", "code": "sk-abc123"}})
    assert "abc123" not in tr.error


# --- a lost connection's close frame (#135) ---


class ConnectionClosedError(Exception):
    """Stands in for websockets' error: `rcvd` is the server's close frame."""

    def __init__(self, code=None, reason=""):
        super().__init__()
        self.rcvd = None if code is None else type("Close", (), {"code": code, "reason": reason})()


@pytest.mark.parametrize(
    "error,said",
    [
        (ConnectionClosedError(), "ConnectionClosedError"),
        (ConnectionClosedError(1011, "NET-0001 no audio\n"), "ConnectionClosedError (1011 NET-0001 no audio)"),
        (ConnectionClosedError(1008, ""), "ConnectionClosedError (1008)"),
        (ConnectionClosedError(1008, "bad sk-proj_ab_cd-ef12_gh key"), "ConnectionClosedError (1008 bad sk-[redacted] key)"),
        (ConnectionClosedError(1008, "key 0123456789abcdef0123456789abcdef01234567"), "ConnectionClosedError (1008 key [redacted])"),
        (ConnectionClosedError(1008, "id_0123456789abcdef0123456789abcdef01234567"), "ConnectionClosedError (1008 id_[redacted])"),
        (ConnectionClosedError(1011, "x " * 100), "ConnectionClosedError (1011 " + ("x " * 60).strip() + ")"),
    ],
)
def test_a_close_frame_is_named_without_keys(error, said):
    assert realtime._closed(error) == said


def test_a_close_reason_loses_the_key_sent_whatever_its_form():
    key = "abcd1234-efgh5678-ijkl9012-mnop3456"  # no pattern would catch it
    error = ConnectionClosedError(1008, f"bad {key} key")
    assert realtime._closed(error, key) == "ConnectionClosedError (1008 bad [redacted] key)"


def test_the_connection_cuts_its_key_out_of_a_close_reason():
    pytest.importorskip("websockets")
    from websockets.exceptions import ConnectionClosedError as Closed
    from websockets.frames import Close

    key = "abcd1234-efgh5678-ijkl9012-mnop3456"

    class Socket:
        def recv(self, timeout=None):
            raise Closed(Close(1008, f"refused {key}"), None)

    with pytest.raises(realtime.RealtimeError) as error:
        realtime.Connection(Socket(), key).recv()
    assert str(error.value) == "connection lost: ConnectionClosedError (1008 refused [redacted])"
