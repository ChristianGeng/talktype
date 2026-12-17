"""AssemblyAIRealtimeSession: AssemblyAI streaming while you speak (#215).

The fake connection of test_realtime_session stands in for the WebSocket,
answering the Terminate message at the stop with what a test says. The key
goes in the Authorization header alone, never in the URL or a message: the
tests at the end fail if it reaches a message, a log line, an error, a
status, a close reason or a usage record, also with the real client against
a local server. No test here talks to AssemblyAI: the protocol is written
from its documentation (see talktype/assemblyai.py).
"""

import argparse
import json
import os
import threading
import urllib.parse

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import REAL_CONNECT, FakeConnection, typed  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

from talktype import apikey, assemblyai as aa, capabilities, engines, numerals, providers, usage  # noqa: E402
import talktype.app as t  # noqa: E402

KEY = "aaiTestKeyNotReal0123456789abcdefghijklmnopqrstuv"
TERMINATION = {"type": "Termination", "audio_duration_seconds": 1, "session_duration_seconds": 2}


def turn(text, end=False, order=0):
    return {
        "type": "Turn",
        "turn_order": order,
        "end_of_turn": end,
        "turn_is_formatted": True,
        "transcript": text,
        "words": [],
    }


class AssemblyConnection(FakeConnection):
    """AssemblyAI: binary audio, and the Terminate message answered by at_end."""

    def send(self, event):
        self.sent.append(event)
        if event == aa.terminate():
            self.push(*self.at_end)

    def audio_chunks(self):
        return [e for e in self.sent if isinstance(e, bytes)]


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.assemblyai_realtime_url = aa.DEFAULT_URL
    config.assemblyai_realtime_model = aa.DEFAULT_MODEL
    config.stream_tail = False
    config.stream_engine = "assemblyai-realtime"
    monkeypatch.setenv("TALKTYPE_TEST_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TALKTYPE_TEST_KEY"))
    conn = AssemblyConnection()
    conn.at_end = [TERMINATION]
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened
    opened.clear()

    def connect(url, key, timeout=10, scheme="Bearer", header=None, in_url=False):
        opened.append((url, key, scheme, header, in_url))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    return realtime_api


def test_final_turns_are_written_while_you_speak(api):
    session = t.AssemblyAIRealtimeSession()
    add_audio()
    api.conn.push(turn("Hello wor"), turn("Hello world.", end=True))
    wait_for(lambda: typed(api) == " Hello world.")  # before the stop
    api.conn.at_end = [turn("Bye.", end=True, order=1), TERMINATION]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world. Bye."
    assert api.history.entries == [("Hello world. Bye.", "Hello world. Bye.")]
    assert api.history.pending is None and not session.uncertain_end
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_partial_turns_are_never_typed(api):
    session = t.AssemblyAIRealtimeSession()
    api.conn.at_end = [TERMINATION]
    api.conn.push(turn("Maybe"), turn("Maybe this"))
    wait_for(lambda: session._transcript.interim == "Maybe this")
    assert typed(api) == ""
    # Termination with a turn left open: its words are written, uncertain.
    assert session.finish() == "Maybe this"
    assert session.uncertain_end


def test_the_key_goes_as_the_authorization_header_alone_and_the_url_holds_the_settings(api):
    api.env.config.language = "de-AT"
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    session = t.AssemblyAIRealtimeSession()
    session.finish()
    ((url, key, scheme, header, in_url),) = api.opened
    assert (key, header, in_url) == (KEY, "Authorization", False)
    assert KEY not in url
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert query["speech_model"] == aa.DEFAULT_MODEL
    assert query["language_codes"] == '["de"]'
    assert json.loads(query["keyterms_prompt"]) == ["ONNX", "LiveKit"]
    assert query["encoding"] == "pcm_s16le" and query["sample_rate"] == "16000"
    assert api.conn.sent == [aa.terminate()]  # nothing is sent before the audio


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.AssemblyAIRealtimeSession().finish()
    assert "keyterms_prompt" not in api.opened[0][0]


def test_the_recording_goes_out_whole_in_chunks_of_20_to_1000_ms(api):
    add_audio(2.5)  # before the connection
    session = t.AssemblyAIRealtimeSession()
    session.finish()
    sizes = [len(c) for c in api.conn.audio_chunks()]
    assert sum(sizes) == int(2.5 * 16000) * 2
    assert all(aa.MIN_BYTES <= s <= 32000 for s in sizes)
    assert api.conn.sent[-1] == {"type": "Terminate"}
    assert session.seconds_sent == pytest.approx(2.5)


def test_a_tiny_last_piece_is_not_sent_alone(api):
    session = t.AssemblyAIRealtimeSession()
    add_audio(0.1)
    wait_for(lambda: api.conn.audio_chunks())
    add_audio(0.005)  # 5 ms: under the 20 ms the server accepts
    session.finish()
    assert all(len(c) >= aa.MIN_BYTES for c in api.conn.audio_chunks())


def test_the_replacements_apply(api):
    session = t.AssemblyAIRealtimeSession()
    api.conn.at_end = [turn("Install on yx now.", end=True), TERMINATION]
    assert session.finish() == "Install on yx now."


def test_a_turn_end_releases_a_held_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("Send twenty", end=True))
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_a_server_error_ends_the_stream_and_says_so(api, capsys):
    session = t.AssemblyAIRealtimeSession()
    api.conn.push({"type": "Error", "error_code": 3007, "error": "Audio Transmission Rate Exceeded"})
    wait_for(lambda: session.failure is not None)
    assert session.failure == "Audio Transmission Rate Exceeded (3007)"
    session.finish()
    assert api.beeps == ["error"]
    assert "assemblyai-realtime failed: Audio Transmission Rate Exceeded" in capsys.readouterr().out


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.AssemblyAIRealtimeSession()
    api.conn.push({"type": "Error", "error_code": 1008, "error": "Unauthorized Connection: Invalid API key"})
    try:
        wait_for(lambda: session.failure is not None)
        wait_for(lambda: forgotten)
    finally:
        session.finish()


def test_a_close_with_unauthorized_connection_reads_the_key_again(api, monkeypatch):
    # No HTTP status: AssemblyAI closes with 1008 after the handshake.
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(None)
    session.finish()
    assert not forgotten  # an ordinary close is not a refused key
    session._fail("connection lost: 1008 Unauthorized Connection: Invalid API key")
    assert forgotten


def test_a_refused_handshake_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    api.conn.refuse = t.realtime.RealtimeError("refused", refused=True)
    session = t.AssemblyAIRealtimeSession()
    session.finish()
    assert forgotten and session.failure == "refused"


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.assemblyai_realtime_url = "ws://example.com/v3/ws"
    session = t.AssemblyAIRealtimeSession()
    session.finish()
    assert api.opened == []
    assert session.failure.startswith("refusing to send the API key to ws://example.com/v3/ws")


def test_a_server_closing_before_termination_is_a_failure(api):
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("Half"), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    # The open turn's words are written at the end, and the recording kept.
    assert session.finish() == "Half"


def test_a_close_after_terminate_without_termination_keeps_the_open_turn(api):
    session = t.AssemblyAIRealtimeSession()
    api.conn.at_end = [turn("Half"), None]
    assert session.finish() == "Half"
    assert session.failure == "the server closed the connection"
    assert session.uncertain_end


def test_no_termination_fails_after_the_deadline(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.3)
    session = t.AssemblyAIRealtimeSession()
    api.conn.at_end = [turn("late", end=True)]
    assert session.finish() == "late"
    assert session.failure == "no transcript within 0.3 s after the stop"


def test_typed_ahead_with_type_interim(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("Das ist "), turn("Das ist ein "))
    wait_for(lambda: typed(api) == " Das")
    api.conn.at_end = [turn("Das ist ein Test.", end=True), TERMINATION]
    assert session.finish() == "Das ist ein Test."
    assert typed(api) == " Das ist ein Test."


def test_typed_words_the_end_leaves_unconfirmed_keep_the_recording(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("their going "), turn("their going home "))
    wait_for(lambda: typed(api) != "")
    api.conn.at_end = [turn("They're going home.", end=True), TERMINATION]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None  # kept for the retry key


def test_typed_words_a_shorter_final_leaves_keep_the_recording(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("call alice now"), turn("call alice now"), turn("call alice now"))
    wait_for(lambda: typed(api) == " call alice")
    api.conn.at_end = [turn("Call.", end=True), TERMINATION]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None


def test_typed_words_an_empty_final_drops_keep_the_recording(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.AssemblyAIRealtimeSession()
    api.conn.push(turn("call alice now"), turn("call alice now"), turn("call alice now"))
    wait_for(lambda: typed(api) == " call alice")
    api.conn.at_end = [turn("", end=True), TERMINATION]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None


# --- the key never reaches a message, output, status or usage ---


def _all_output(api, out, session):
    return out.out + out.err + repr(api.shown) + (session.failure or "")


def test_the_key_never_reaches_the_output_when_the_connection_fails(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)  # the real client
    api.env.config.assemblyai_realtime_url = "ws://localhost:9/v3/ws"
    session = t.AssemblyAIRealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert "assemblyai-realtime failed: could not connect to ws://localhost:9/v3/ws" in out.out
    assert KEY not in _all_output(api, out, session)


def test_the_key_in_a_server_error_never_reaches_the_output(api, capsys):
    session = t.AssemblyAIRealtimeSession()
    api.conn.push({"type": "Error", "error_code": 3006, "error": f"key {KEY} rejected"})
    wait_for(lambda: session.failure is not None)
    session.finish()
    assert KEY not in _all_output(api, capsys.readouterr(), session)


def test_a_short_key_in_a_server_error_never_reaches_the_output(api, capsys, monkeypatch):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    session = t.AssemblyAIRealtimeSession()
    try:
        api.conn.push({"type": "Error", "error_code": 3006, "error": "API key proxy-secret is invalid"})
        wait_for(lambda: session.failure is not None)
    finally:
        session.finish()
    out = capsys.readouterr()
    assert "assemblyai-realtime failed:" in out.out
    assert "proxy-secret" not in _all_output(api, out, session)


def test_the_key_goes_in_the_header_only_and_a_close_reason_with_it_never_shows(api, capsys, monkeypatch):
    """The real client against a server that records every message and
    closes with the key in the reason."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        seen["path"] = socket.request.path
        seen["headers"] = {k.lower(): v for k, v in socket.request.headers.raw_items()}
        try:
            seen["messages"].append(socket.recv(timeout=2))
        except Exception:
            pass
        socket.close(1008, f"Unauthorized Connection: API key {KEY} not valid")

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.assemblyai_realtime_url = f"ws://localhost:{port}/v3/ws"
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    try:
        session = t.AssemblyAIRealtimeSession()
        add_audio(0.3)
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    out = capsys.readouterr()
    assert seen["headers"]["authorization"] == KEY  # no Bearer prefix
    others = {k: v for k, v in seen["headers"].items() if k != "authorization"}
    assert KEY not in json.dumps(others) + seen["path"]
    assert KEY not in "".join(m if isinstance(m, str) else m.decode("latin-1") for m in seen["messages"])
    assert session.failure and KEY not in session.failure
    assert KEY not in _all_output(api, out, session)
    assert forgotten  # "Unauthorized Connection": read the key again next time


def test_the_real_client_sends_audio_and_a_terminate_message_and_reads_termination(api, monkeypatch):
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        while True:
            message = socket.recv()
            seen["messages"].append(message)
            if isinstance(message, str) and json.loads(message) == {"type": "Terminate"}:
                socket.send(json.dumps(turn("Done.", end=True)))
                socket.send(json.dumps(TERMINATION))
                socket.close()
                return

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.assemblyai_realtime_url = f"ws://localhost:{port}/v3/ws"
    try:
        session = t.AssemblyAIRealtimeSession()
        add_audio(0.3)
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    assert session.failure is None
    assert typed(api) == " Done."
    assert all(isinstance(m, bytes) for m in seen["messages"][:-1])
    assert all(aa.MIN_BYTES <= len(m) <= 32000 for m in seen["messages"][:-1])
    assert json.loads(seen["messages"][-1]) == {"type": "Terminate"}


def test_the_usage_record_never_holds_the_key(api):
    session = t.AssemblyAIRealtimeSession()
    add_audio(0.5)
    api.conn.push(turn("Said.", end=True))
    wait_for(lambda: typed(api) == " Said.")
    api.conn.at_end = [{"type": "Termination"}]  # no durations: the audio sent
    session.finish()
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1
    record = records[0]
    assert record["engine"] == "assemblyai-realtime"
    assert record["kind"] == "stream" and record["seconds"] == pytest.approx(0.5)
    assert record["usd_per_min"] == capabilities.ENTRIES["assemblyai-realtime"].cost_per_min
    assert KEY not in usage.usage_file().read_text()


def test_the_usage_records_the_billed_session_time_from_termination(api):
    session = t.AssemblyAIRealtimeSession()
    add_audio(0.5)
    api.conn.push(turn("Said.", end=True))
    wait_for(lambda: typed(api) == " Said.")
    api.conn.at_end = [
        {"type": "Termination", "audio_duration_seconds": 7, "session_duration_seconds": 9}
    ]
    session.finish()
    assert session._transcript.audio_duration_seconds == 7
    assert session._transcript.session_duration_seconds == 9
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1 and records[0]["seconds"] == pytest.approx(9)


def test_without_termination_the_usage_counts_the_audio_sent(api):
    session = t.AssemblyAIRealtimeSession()
    add_audio(0.5)
    api.conn.at_end = []
    session.finish()
    assert session._transcript.session_duration_seconds is None
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1 and records[0]["seconds"] == pytest.approx(0.5)


@pytest.mark.parametrize("bad", [None, "7", True, -1, float("nan")])
def test_a_termination_without_a_usable_duration_keeps_none(bad):
    tr = aa.Transcript()
    tr.committing()
    tr.feed({"type": "Termination", "session_duration_seconds": bad, "audio_duration_seconds": bad})
    assert tr.done()
    assert tr.session_duration_seconds is None and tr.audio_duration_seconds is None


def test_a_later_unusable_duration_keeps_the_earlier_one():
    tr = aa.Transcript()
    tr.feed({"type": "Termination", "session_duration_seconds": 4, "audio_duration_seconds": 3})
    tr.feed({"type": "Termination", "session_duration_seconds": "x", "audio_duration_seconds": None})
    assert tr.session_duration_seconds == 4 and tr.audio_duration_seconds == 3


def test_other_engines_bill_the_audio_sent():
    session = t.RealtimeSession.__new__(t.RealtimeSession)
    session.seconds_sent = 3.5
    assert session.billed_seconds() == 3.5


def test_speech_started_changes_nothing():
    # Seen live, not in the docs: {"type": "SpeechStarted", "timestamp", "confidence"}
    tr = aa.Transcript()
    tr.feed(turn("Hello wor"))
    before = (tr.interim, tr.final_commit, tr.error, tr.uncertain, set(tr.done_turns), tr.gap)
    assert tr.feed({"type": "SpeechStarted", "timestamp": 1234, "confidence": 0.9}) == []
    assert (tr.interim, tr.final_commit, tr.error, tr.uncertain, set(tr.done_turns), tr.gap) == before
    tr.committing()
    assert tr.feed({"type": "SpeechStarted", "timestamp": 1, "confidence": 1}) == []
    assert not tr.done() and tr.session_duration_seconds is None


def test_the_start_up_line(monkeypatch, capsys):
    config = argparse.Namespace(
        stream=True,
        stream_engine="assemblyai-realtime",
        assemblyai_realtime_model=aa.DEFAULT_MODEL,
        assemblyai_realtime_url=aa.DEFAULT_URL,
        api_vocabulary=False,
        final_engine="whisper",
        api=None,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    t.print_banner()
    assert f"(assemblyai-realtime, {aa.DEFAULT_MODEL} at {aa.DEFAULT_URL})" in capsys.readouterr().out


def test_the_vocabulary_line():
    assert t.assemblyai_vocabulary_line([]) == "Realtime vocabulary: none sent, text.vocabulary is empty"
    assert t.assemblyai_vocabulary_line(["a"]) == "Realtime vocabulary: 1 terms as keyterms_prompt"
    assert t.assemblyai_vocabulary_line(["x" * 51]) == (
        "Realtime vocabulary: none sent, every term is over 50 characters"
    )
    many = [f"t{i}" for i in range(103)]
    assert t.assemblyai_vocabulary_line(many) == (
        "Realtime vocabulary: 100 terms as keyterms_prompt; the other 3 don't fit"
    )


def test_the_recording_starts_an_assemblyai_session(monkeypatch):
    import types

    made = []
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(stream=True, stream_engine="assemblyai-realtime", silence_stop_s=0, max_s=0),
        raising=False,
    )
    monkeypatch.setattr(t, "AssemblyAIRealtimeSession", lambda: made.append(1) or "session")
    monkeypatch.setattr(t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.start_recording()
    assert made == [1] and t.session == "session"


# --- engines, capabilities and providers ---


def test_assemblyai_is_a_cloud_stream_engine():
    assert "assemblyai-realtime" in engines.CLOUD and "assemblyai-realtime" in engines.NATIVE
    assert engines.ENGINE_EXTRA["assemblyai-realtime"] == "realtime"
    assert "assemblyai-realtime" in engines.ENGINES


def test_the_capabilities_entry():
    entry = capabilities.ENTRIES["assemblyai-realtime"]
    assert (entry.output, entry.location, entry.vocabulary_hint) == ("phrase", "cloud", "keyterms_prompt")
    assert entry.languages is None and entry.verbatim_switch is None and not entry.takes_prompt
    assert entry.cost_per_min == 0.005  # $0.30 an hour
    assert entry.default_model == aa.DEFAULT_MODEL
    assert entry.model_key == "assemblyai_realtime_model"
    assert entry.price_url and entry.api_docs_url
    assert capabilities.STREAM_URLS["assemblyai-realtime"] == ("assemblyai_realtime_url", aa.DEFAULT_URL)
    setup = capabilities.capabilities_for(
        {
            "transcription": {
                "streaming": True,
                "stream_engine": "assemblyai-realtime",
                "final_engine": "api",
                "api_url": "https://api.openai.com/v1/audio/transcriptions",
            }
        }
    )
    assert setup.stream.name == "assemblyai-realtime" and setup.final is None


def test_a_provider_at_the_assemblyai_host_keys_assemblyai_and_no_other_engine():
    def used(provider, engine):
        config = {"providers": {"a": provider}, "transcription": {"provider": "a"}}
        return providers.stream_url(providers.resolve(config, None), engine)

    key = {"api_key_command": "pass show assemblyai"}
    provider = {"api_url": "https://api.openai.com/v1/audio/transcriptions", "realtime_url": aa.DEFAULT_URL, **key}
    assert used(provider, "assemblyai-realtime") == aa.DEFAULT_URL
    for region in aa.REGION_HOSTS:
        eu = {**provider, "realtime_url": f"wss://{region}/v3/ws"}
        assert used(eu, "assemblyai-realtime") == f"wss://{region}/v3/ws"
    for other in ("openai-realtime", "soniox-realtime", "deepgram-realtime", "gemini-realtime"):
        with pytest.raises(providers.ProviderError):
            used(provider, other)
    with pytest.raises(providers.ProviderError):
        used({"api_url": "https://api.openai.com/v1/audio/transcriptions", **key}, "assemblyai-realtime")
