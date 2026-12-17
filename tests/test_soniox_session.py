"""SonioxRealtimeSession: Soniox real-time while you speak (#200).

The fake connection of test_realtime_session stands in for the WebSocket,
answering the empty text frame at the stop with what a test says. The key
goes with the connection (Authorization: Bearer), never in a message: the
tests at the end fail if it reaches a message, a log line, an error, a
status, a close reason or a usage record, also with the real client
against a local server. What the session shares with RealtimeSession and
DeepgramRealtimeSession is tested there.
"""

import argparse
import json
import os
import threading
import urllib.parse

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import REAL_CONNECT, FakeConnection, typed  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

from talktype import apikey, capabilities, engines, numerals, providers, soniox as sx, usage  # noqa: E402
import talktype.app as t  # noqa: E402

KEY = "sonioxTestKeyNotReal0123456789abcdefghijklmnop"


def tok(text, final=True):
    return {"text": text, "is_final": final}


def resp(*tokens, **extra):
    return {"tokens": list(tokens), **extra}


FINISHED = resp(finished=True)


class SonioxConnection(FakeConnection):
    """Soniox: the start request, binary audio, and the empty text frame
    answered by at_end."""

    def send(self, event):
        self.sent.append(event)
        if event == "":
            self.push(*self.at_end)

    def audio(self):
        pcm = b"".join(e for e in self.sent if isinstance(e, bytes))
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.soniox_realtime_url = sx.DEFAULT_URL
    config.soniox_realtime_model = sx.DEFAULT_MODEL
    config.stream_tail = False
    config.stream_engine = "soniox-realtime"
    monkeypatch.setenv("TALKTYPE_TEST_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TALKTYPE_TEST_KEY"))
    conn = SonioxConnection()
    conn.at_end = [FINISHED]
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


def test_final_words_are_written_while_you_speak(api):
    session = t.SonioxRealtimeSession()
    add_audio()
    api.conn.push(
        resp(tok("Hello", False)),
        resp(tok("Hello"), tok(" "), tok("world"), tok("."), tok("<end>")),
    )
    wait_for(lambda: typed(api) == " Hello world.")  # before the stop
    api.conn.at_end = [resp(tok("Bye"), tok(".")), FINISHED]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world. Bye."
    assert api.history.entries == [("Hello world. Bye.", "Hello world. Bye.")]
    assert api.history.pending is None and not session.uncertain_end
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_provisional_tokens_are_never_typed(api):
    session = t.SonioxRealtimeSession()
    api.conn.at_end = [FINISHED]
    api.conn.push(resp(tok("Maybe ", False)), resp(tok("Maybe this ", False)))
    wait_for(lambda: session._transcript.interim == "Maybe this")
    assert typed(api) == ""
    # Never final: nothing to write at the end either.
    assert session.finish() == ""


def test_the_key_goes_as_bearer_and_the_start_request_goes_first(api):
    api.env.config.language = "de-AT"
    session = t.SonioxRealtimeSession()
    session.finish()
    ((url, key, scheme, header, in_url),) = api.opened
    assert (url, key, scheme, header, in_url) == (
        sx.DEFAULT_URL,
        KEY,
        "Bearer",
        None,
        False,
    )
    assert api.conn.sent == [sx.start(sx.DEFAULT_MODEL, "de"), ""]
    assert "api_key" not in api.conn.sent[0]


def test_the_model_and_vocabulary_come_from_the_config(api):
    api.env.config.soniox_realtime_model = "stt-rt-v7"
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    t.SonioxRealtimeSession().finish()
    start = api.conn.sent[0]
    assert start["model"] == "stt-rt-v7"
    assert start["context"] == {"terms": ["ONNX", "LiveKit"]}


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.SonioxRealtimeSession().finish()
    assert "context" not in api.conn.sent[0]


def test_the_recording_goes_out_whole_at_16_khz_after_the_start(api):
    session = t.SonioxRealtimeSession()
    for _ in range(5):
        add_audio(0.1)  # 0.1 as float: 3276 as PCM16
    session.finish()
    assert isinstance(api.conn.sent[0], dict)
    assert api.conn.sent[-1] == ""
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600
    assert set(samples.tolist()) == {3276}
    assert session.seconds_sent == pytest.approx(0.5)


def test_audio_recorded_while_connecting_goes_out_in_one_second_chunks(api):
    add_audio(2.5)  # before the connection
    session = t.SonioxRealtimeSession()
    session.finish()
    sizes = [len(e) for e in api.conn.sent if isinstance(e, bytes)]
    assert sizes == [sx.CHUNK_BYTES, sx.CHUNK_BYTES, sx.CHUNK_BYTES // 2]


def test_the_replacements_apply(api):
    session = t.SonioxRealtimeSession()
    api.conn.at_end = [resp(tok("Install"), tok(" on"), tok("yx"), tok(" now.")), FINISHED]
    assert session.finish() == "Install onnx now."


def test_an_endpoint_releases_a_held_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.SonioxRealtimeSession()
    api.conn.push(resp(tok("Send"), tok(" twenty"), tok("<end>")))
    # An endpoint follows a pause in speech: the number is complete.
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_a_server_error_ends_the_stream_and_says_so(api, capsys):
    api.env.config.credit_fallback = False  # 402 is a used-up credit otherwise (#153)
    session = t.SonioxRealtimeSession()
    api.conn.push(
        {
            "tokens": [],
            "error_code": 402,
            "error_type": "organization_balance_exhausted",
            "error_message": "Organization balance exhausted.",
        }
    )
    wait_for(lambda: session.failure is not None)
    assert (
        session.failure
        == "Organization balance exhausted. (402 organization_balance_exhausted)"
    )
    session.finish()
    assert api.beeps == ["error"]
    assert (
        "soniox-realtime failed: Organization balance exhausted."
        in capsys.readouterr().out
    )


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.SonioxRealtimeSession()
    api.conn.push(
        {"error_code": 401, "error_type": "unauthenticated", "error_message": "bad key"}
    )
    try:
        wait_for(lambda: session.failure is not None)
        wait_for(lambda: forgotten)
    finally:
        session.finish()


def test_a_403_permission_error_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.SonioxRealtimeSession()
    api.conn.push(
        {
            "error_code": 403,
            "error_type": "permission_denied",
            "error_message": "The API key does not have permission for this product",
        }
    )
    try:
        wait_for(lambda: session.failure is not None)
        wait_for(lambda: forgotten)
    finally:
        session.finish()


def test_a_403_permission_error_makes_the_next_dictation_read_the_key_again(
    api, monkeypatch
):
    reads = []
    real = apikey.ApiKey.get

    def counting(self):
        reads.append(1)
        return real(self)

    monkeypatch.setattr(apikey.ApiKey, "get", counting)
    for _ in range(2):
        session = t.SonioxRealtimeSession()
        api.conn.push({"error_code": 403, "error_type": "permission_denied"})
        wait_for(lambda: session.failure is not None)
        session.finish()
    assert len(reads) == 2


def test_an_organization_key_fails_the_stream_at_once_and_opens_no_connection(
    api, capsys, monkeypatch
):
    org = "snx_org_" + "a1B2c3D4" * 5
    monkeypatch.setenv("TALKTYPE_TEST_KEY", org)
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.SonioxRealtimeSession()
    session.finish()
    assert api.opened == [] and api.conn.sent == []
    assert session.failure and "organization key (balance only)" in session.failure
    assert "project key (snx_proj_" in session.failure
    assert forgotten  # fixed in the store: read again next time
    out = capsys.readouterr()
    assert org not in out.out + out.err + session.failure


def test_a_project_key_and_an_unknown_prefix_go_on_as_before(api, monkeypatch):
    for key in ("snx_proj_" + "x" * 30, "oldstylekey0123456789"):
        monkeypatch.setenv("TALKTYPE_TEST_KEY", key)
        t.api_key.forget()
        api.opened.clear()
        t.SonioxRealtimeSession().finish()
        assert len(api.opened) == 1


def test_a_refused_handshake_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    api.conn.refuse = t.realtime.RealtimeError("refused", refused=True)
    session = t.SonioxRealtimeSession()
    session.finish()
    assert forgotten and session.failure == "refused"


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.soniox_realtime_url = "ws://example.com/transcribe-websocket"
    session = t.SonioxRealtimeSession()
    session.finish()
    assert api.opened == []
    assert (
        session.failure
        == "refusing to send the API key to ws://example.com/transcribe-websocket; use wss"
    )


def test_a_server_closing_before_finished_is_a_failure(api):
    session = t.SonioxRealtimeSession()
    api.conn.push(resp(tok("Half")), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    # The final word held back (it might have grown) is written at the end.
    assert session.finish() == "Half"


def test_no_finished_fails_after_the_deadline(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.3)
    session = t.SonioxRealtimeSession()
    api.conn.at_end = [resp(tok("late"))]
    assert session.finish() == "late"
    assert session.failure == "no transcript within 0.3 s after the stop"


def test_finished_before_the_stop_is_no_answer(api):
    # A finished response the stop didn't ask for: the server stops early;
    # its close then fails the stream.
    session = t.SonioxRealtimeSession()
    api.conn.push(FINISHED, None)
    wait_for(lambda: session.failure is not None)
    session.finish()


def test_typed_ahead_with_type_interim(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.SonioxRealtimeSession()
    api.conn.push(resp(tok("Das ist ", False)), resp(tok("Das ist ein ", False)))
    wait_for(lambda: typed(api) == " Das ist")
    api.conn.at_end = [resp(tok("Das ist ein Test"), tok(".")), FINISHED]
    assert session.finish() == "Das ist ein Test."
    assert typed(api) == " Das ist ein Test."


# --- the key never reaches a message, output, status or usage ---


def _all_output(api, out, session):
    return out.out + out.err + repr(api.shown) + (session.failure or "")


def test_the_key_never_reaches_the_output_when_the_connection_fails(
    api, capsys, monkeypatch
):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)  # the real client
    api.env.config.soniox_realtime_url = "ws://localhost:9/transcribe-websocket"
    session = t.SonioxRealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert (
        "soniox-realtime failed: could not connect to ws://localhost:9/transcribe-websocket"
        in out.out
    )
    assert KEY not in _all_output(api, out, session)


def test_the_key_in_a_server_error_never_reaches_the_output(api, capsys):
    session = t.SonioxRealtimeSession()
    api.conn.push(
        {
            "error_code": 400,
            "error_type": "invalid_request",
            "error_message": f"key {KEY} rejected",
        }
    )
    wait_for(lambda: session.failure is not None)
    session.finish()
    out = capsys.readouterr()
    assert KEY not in _all_output(api, out, session)


def test_a_short_key_in_a_server_error_never_reaches_the_output(
    api, capsys, monkeypatch
):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    session = t.SonioxRealtimeSession()
    try:
        api.conn.push(
            {"error_code": 400, "error_message": "API key proxy-secret is invalid"}
        )
        wait_for(lambda: session.failure is not None)
    finally:
        session.finish()
    out = capsys.readouterr()
    assert "soniox-realtime failed:" in out.out
    assert "proxy-secret" not in _all_output(api, out, session)


def test_the_key_goes_in_the_header_only_and_a_close_reason_with_it_never_shows(
    api, capsys, monkeypatch
):
    """The real client against a server that records every message and
    closes with the key in the reason."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        seen["path"] = socket.request.path
        seen["headers"] = {k.lower(): v for k, v in socket.request.headers.raw_items()}
        seen["messages"].append(socket.recv())  # the start request
        socket.close(1008, f"API key {KEY} not valid")

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.soniox_realtime_url = f"ws://localhost:{port}/transcribe-websocket"
    try:
        session = t.SonioxRealtimeSession()
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    out = capsys.readouterr()
    assert seen["headers"]["authorization"] == f"Bearer {KEY}"
    others = {k: v for k, v in seen["headers"].items() if k != "authorization"}
    assert KEY not in json.dumps(others) + seen["path"]
    assert KEY not in "".join(
        m if isinstance(m, str) else m.decode("latin-1") for m in seen["messages"]
    )
    assert json.loads(seen["messages"][0])["model"] == sx.DEFAULT_MODEL
    assert session.failure and KEY not in session.failure
    assert KEY not in _all_output(api, out, session)


def test_the_real_client_ends_with_an_empty_text_frame_and_reads_finished(
    api, capsys, monkeypatch
):
    """The real client against a server speaking Soniox's protocol."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        while True:
            message = socket.recv()
            seen["messages"].append(message)
            if message == "":
                socket.send(json.dumps(resp(tok("Done"), tok("."))))
                socket.send(json.dumps(FINISHED))
                socket.close()
                return

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.soniox_realtime_url = f"ws://localhost:{port}/transcribe-websocket"
    try:
        session = t.SonioxRealtimeSession()
        add_audio(0.3)
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    assert session.failure is None
    assert typed(api) == " Done."
    assert (
        isinstance(seen["messages"][0], str)
        and json.loads(seen["messages"][0])["audio_format"] == "pcm_s16le"
    )
    assert any(isinstance(m, bytes) for m in seen["messages"][1:-1])
    assert seen["messages"][-1] == ""  # a text frame, not '""' and not binary


def test_the_usage_record_never_holds_the_key(api, tmp_path):
    session = t.SonioxRealtimeSession()
    add_audio(0.5)
    api.conn.push(resp(tok("Said"), tok("."), tok("<end>")))
    wait_for(lambda: typed(api) == " Said.")
    session.finish()
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1
    record = records[0]
    assert record["engine"] == "soniox-realtime" and record["provider"] == "soniox"
    assert record["kind"] == "stream" and record["seconds"] == pytest.approx(0.5)
    assert record["usd_per_min"] == capabilities.ENTRIES["soniox-realtime"].cost_per_min
    assert KEY not in usage.usage_file().read_text()


def test_the_start_up_line(monkeypatch, capsys):
    config = argparse.Namespace(
        stream=True,
        stream_engine="soniox-realtime",
        soniox_realtime_model=sx.DEFAULT_MODEL,
        soniox_realtime_url=sx.DEFAULT_URL,
        api_vocabulary=False,
        final_engine="whisper",
        api=None,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    t.print_banner()
    assert (
        f"(soniox-realtime, {sx.DEFAULT_MODEL} at {sx.DEFAULT_URL})"
        in capsys.readouterr().out
    )


def test_the_vocabulary_line():
    assert (
        t.soniox_vocabulary_line([])
        == "Realtime vocabulary: none sent, text.vocabulary is empty"
    )
    assert (
        t.soniox_vocabulary_line(["a"])
        == "Realtime vocabulary: 1 terms as context terms"
    )
    assert t.soniox_vocabulary_line(["x" * sx.TERM_BYTES]) == (
        "Realtime vocabulary: none sent, the first term is too long"
    )
    many = ["x" * 999] * 7
    fit = sx.TERM_BYTES // 1000
    assert t.soniox_vocabulary_line(many) == (
        f"Realtime vocabulary: {fit} terms as context terms; the other {7 - fit} don't fit"
    )


def test_the_recording_starts_a_soniox_session(monkeypatch):
    import types

    made = []
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            stream=True, stream_engine="soniox-realtime", silence_stop_s=0, max_s=0
        ),
        raising=False,
    )
    monkeypatch.setattr(t, "SonioxRealtimeSession", lambda: made.append(1) or "session")
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.start_recording()
    assert made == [1] and t.session == "session"


# --- engines, capabilities and providers ---


def test_soniox_is_a_cloud_stream_engine():
    assert "soniox-realtime" in engines.CLOUD and "soniox-realtime" in engines.NATIVE
    assert engines.ENGINE_EXTRA["soniox-realtime"] == "realtime"
    assert "soniox-realtime" in engines.ENGINES


def test_the_capabilities_entry():
    entry = capabilities.ENTRIES["soniox-realtime"]
    assert (entry.output, entry.location, entry.vocabulary_hint) == (
        "phrase",
        "cloud",
        "context",
    )
    assert entry.detects_language and entry.languages is None
    assert entry.cost_per_min == 0.002
    assert entry.default_model == sx.DEFAULT_MODEL
    assert entry.model_key == "soniox_realtime_model"
    assert not entry.takes_prompt and entry.verbatim_switch is None
    assert capabilities.STREAM_URLS["soniox-realtime"] == (
        "soniox_realtime_url",
        sx.DEFAULT_URL,
    )
    setup = capabilities.capabilities_for(
        {
            "transcription": {
                "streaming": True,
                "stream_engine": "soniox-realtime",
                "final_engine": "api",
                "api_url": "https://api.openai.com/v1/audio/transcriptions",
            }
        }
    )
    assert setup.stream.name == "soniox-realtime" and setup.final is None


def test_a_provider_at_the_soniox_host_keys_soniox_and_no_other_engine():
    def used(provider, engine):
        config = {"providers": {"s": provider}, "transcription": {"provider": "s"}}
        return providers.stream_url(providers.resolve(config, None), engine)

    key = {"api_key_command": "pass show soniox"}
    # Soniox's REST API is not OpenAI-compatible: the provider names the
    # WebSocket URL, its api_url is another provider's or Soniox's own.
    for api_url in ("https://api.openai.com/v1/audio/transcriptions", "https://api.soniox.com/v1"):
        provider = {"api_url": api_url, "realtime_url": sx.DEFAULT_URL, **key}
        assert used(provider, "soniox-realtime") == sx.DEFAULT_URL
        for other in ("openai-realtime", "mistral-realtime", "deepgram-realtime", "elevenlabs-realtime", "gemini-realtime"):
            with pytest.raises(providers.ProviderError):
                used(provider, other)
    # Another host does not key Soniox.
    with pytest.raises(providers.ProviderError):
        used({"api_url": "https://api.openai.com/v1/audio/transcriptions", **key}, "soniox-realtime")
    assert urllib.parse.urlsplit(sx.DEFAULT_URL).hostname == "stt-rt.soniox.com"


def test_the_servers_reason_wins_over_the_closed_connection_it_leaves(api, capsys, monkeypatch):
    """Live, Soniox answers a start request it refuses (no credit) with an
    error response and closes at once (measured 2026-12): the reason, not
    "sending failed", is what the log and the status say."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    error = {
        "tokens": [],
        "error_code": 402,
        "error_type": "organization_balance_exhausted",
        "error_message": "Organization balance exhausted.",
    }

    def handle(socket):
        socket.recv()  # the start request
        socket.send(json.dumps(error))
        socket.close()

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.soniox_realtime_url = f"ws://localhost:{port}/transcribe-websocket"
    try:
        for _ in range(5):
            session = t.SonioxRealtimeSession()
            add_audio(0.1)
            wait_for(lambda: session.failure is not None)
            add_audio(0.1)
            session.finish()
            assert session.failure == "Organization balance exhausted. (402 organization_balance_exhausted)"
    finally:
        server.shutdown()


def test_typed_words_the_end_leaves_unconfirmed_keep_the_recording(api, monkeypatch):
    # #204 review: "send it" typed ahead, Soniox settles only "send".
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.SonioxRealtimeSession()
    api.conn.push(resp(tok("send it ", False)), resp(tok("send it ", False)))
    wait_for(lambda: typed(api) == " send it")
    api.conn.at_end = [resp(tok("send")), FINISHED]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None  # kept for the retry key
