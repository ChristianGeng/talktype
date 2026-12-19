"""GladiaRealtimeSession: Gladia real-time while you speak (#216).

An HTTP request comes first (`POST /v2/live`, the key in `x-gladia-key`),
then a WebSocket at the URL it answers with. Both are faked here: no test
reaches the network. The key goes only in the init request's header, the
token only in the WebSocket URL: the tests at the end fail if either
reaches a message, a log line, an error, a status, a close reason or a
usage record, also with the real client against a local server.
"""

import argparse
import json
import os
import threading
import time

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

from talktype import apikey, capabilities, engines, gladia as gl, providers, usage  # noqa: E402
import talktype.app as t  # noqa: E402

KEY = "gladiaTestKeyNotReal0123456789abcdefghijklmnop"
TOKEN = "tokenNotRealABCDEF"
WS_URL = f"wss://api.gladia.io/v2/live?token={TOKEN}"


def utt(text, final=True, id="00_00000001"):
    return {
        "type": "transcript",
        "data": {"id": id, "is_final": final, "utterance": {"text": text, "language": "de"}},
    }


POST_FINAL = {"type": "post_final_transcript", "data": {"metadata": {}}}


class Answer:
    """What requests.post returns."""

    def __init__(self, status=201, body=None, text=None):
        self.status_code = status
        self._body = {"id": "abc", "url": WS_URL} if body is None else body
        if text is None:
            text = "not json" if isinstance(self._body, Exception) else json.dumps(self._body)
        self.text = text
        self.encoding = "utf-8"
        self.closed = threading.Event()

    def iter_content(self, chunk_size=1):
        yield self.text.encode()

    def close(self):
        self.closed.set()


class GladiaConnection(FakeConnection):
    """Gladia: binary audio, and stop_recording answered by at_end."""

    def send(self, event):
        self.sent.append(event)
        if event == gl.end():
            self.push(*self.at_end)

    def audio(self):
        pcm = b"".join(e for e in self.sent if isinstance(e, bytes))
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.gladia_realtime_url = gl.DEFAULT_URL
    config.gladia_realtime_model = gl.DEFAULT_MODEL
    config.stream_tail = False
    config.stream_engine = "gladia-realtime"
    monkeypatch.setenv("TALKTYPE_TEST_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TALKTYPE_TEST_KEY"))
    conn = GladiaConnection()
    conn.at_end = [POST_FINAL]
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened
    opened.clear()
    posts = []
    realtime_api.posts = posts
    realtime_api.answer = Answer()

    def connect(url, key, timeout=10, scheme="Bearer", header=None, in_url=False):
        opened.append((url, key, scheme, header, in_url))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    def post(url, **kw):
        posts.append((url, kw))
        if isinstance(realtime_api.answer, Exception):
            raise realtime_api.answer
        return realtime_api.answer

    monkeypatch.setattr(t.realtime, "connect", connect)
    monkeypatch.setattr(t.requests, "post", post)
    return realtime_api


def test_a_local_init_never_goes_through_a_proxy(api):
    session = t.GladiaRealtimeSession()
    api.posts.clear()
    session._init("http://127.0.0.1:9/v2/live", KEY)
    session._init("https://api.gladia.io/v2/live", KEY)
    # The session's own connect posts to Gladia from its thread, before or
    # after these two, so check each request by its URL, not by order.
    local = [kw["proxies"] for url, kw in api.posts if "127.0.0.1:9" in url]
    remote = [kw["proxies"] for url, kw in api.posts if url.startswith("https://api.gladia.io/")]
    assert local == [{"no_proxy": "127.0.0.1"}]
    assert remote and all(proxies == {} for proxies in remote)


def test_final_utterances_are_written_while_you_speak(api):
    session = t.GladiaRealtimeSession()
    add_audio()
    api.conn.push(utt("Hallo", final=False), utt("Hallo Welt."))
    wait_for(lambda: typed(api) == " Hallo Welt.")  # before the stop
    api.conn.at_end = [utt("Tschüss.", id="2"), POST_FINAL]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hallo Welt. Tschüss."
    assert api.history.entries == [("Hallo Welt. Tschüss.", "Hallo Welt. Tschüss.")]
    assert api.history.pending is None and not session.uncertain_end
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_partial_utterances_are_never_typed(api):
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("Vielleicht", final=False), utt("Vielleicht dies", final=False))
    wait_for(lambda: session._transcript.interim == "Vielleicht dies")
    assert typed(api) == ""
    assert session.finish() == ""


def test_the_init_request_carries_the_key_as_a_header_and_the_settings(api):
    api.env.config.language = "de-AT"
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    session = t.GladiaRealtimeSession()
    session.finish()
    ((url, kw),) = api.posts
    assert url == gl.DEFAULT_URL
    assert kw["headers"]["x-gladia-key"] == KEY
    assert kw["allow_redirects"] is False and kw["timeout"] > 0
    assert kw["json"] == gl.init_body(gl.DEFAULT_MODEL, "de", ["ONNX", "LiveKit"])
    assert KEY not in json.dumps(kw["json"])


def test_the_websocket_opens_at_the_answered_url_without_a_key_header(api):
    session = t.GladiaRealtimeSession()
    session.finish()
    ((url, key, scheme, header, in_url),) = api.opened
    assert (url, header, in_url) == (WS_URL, None, True)
    assert api.conn.sent == [gl.end()]  # nothing but the stop: the settings went with the init


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.GladiaRealtimeSession().finish()
    assert "realtime_processing" not in api.posts[0][1]["json"]


def test_the_model_comes_from_the_config(api):
    api.env.config.gladia_realtime_model = "solaria-3"
    t.GladiaRealtimeSession().finish()
    assert api.posts[0][1]["json"]["model"] == "solaria-3"


def test_the_recording_goes_out_whole_at_16_khz(api):
    session = t.GladiaRealtimeSession()
    for _ in range(5):
        add_audio(0.1)
    session.finish()
    assert api.conn.sent[-1] == gl.end()
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600
    assert set(samples.tolist()) == {3276}
    assert session.seconds_sent == pytest.approx(0.5)


def test_audio_recorded_while_connecting_goes_out_in_one_second_chunks(api):
    add_audio(2.5)
    session = t.GladiaRealtimeSession()
    session.finish()
    sizes = [len(e) for e in api.conn.sent if isinstance(e, bytes)]
    assert sizes == [gl.CHUNK_BYTES, gl.CHUNK_BYTES, gl.CHUNK_BYTES // 2]


def test_the_replacements_apply(api):
    session = t.GladiaRealtimeSession()
    api.conn.at_end = [utt("Install onyx now."), POST_FINAL]
    assert session.finish() == "Install onnx now."


def test_an_utterance_end_releases_a_held_number(api, monkeypatch):
    from talktype import numerals

    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("Send twenty"))
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_a_server_error_ends_the_stream_and_says_so(api, capsys):
    session = t.GladiaRealtimeSession()
    api.conn.push(
        {"type": "error", "error": {"status_code": 400, "exception": "InvalidArgument", "message": "Unsupported sample rate"}}
    )
    wait_for(lambda: session.failure is not None)
    assert session.failure == "Unsupported sample rate (400 InvalidArgument)"
    session.finish()
    assert api.beeps == ["error"]
    assert "gladia-realtime failed: Unsupported sample rate" in capsys.readouterr().out


def test_a_refused_key_in_the_stream_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.GladiaRealtimeSession()
    api.conn.push({"type": "error", "error": {"status_code": 401, "message": "bad key"}})
    try:
        wait_for(lambda: forgotten)
    finally:
        session.finish()


def test_a_refused_init_request_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    api.answer = Answer(401, {"statusCode": 401, "message": "gladia key not found"})
    session = t.GladiaRealtimeSession()
    session.finish()
    assert forgotten
    assert session.failure == f"{gl.DEFAULT_URL} answered HTTP 401: gladia key not found"
    assert api.opened == []


def test_other_init_failures_fail_the_stream(api):
    api.env.config.credit_fallback = False  # a 402 is a used-up credit otherwise (#153)
    api.answer = Answer(402, {"statusCode": 402, "message": "no credit"})
    session = t.GladiaRealtimeSession()
    session.finish()
    assert session.failure == f"{gl.DEFAULT_URL} answered HTTP 402: no credit"
    assert session.failure is not None and api.beeps == ["error"]


def test_an_unreachable_init_endpoint_names_no_url_query_or_key(api):
    import requests

    api.answer = requests.ConnectionError(f"failed for {KEY} at {WS_URL}")
    session = t.GladiaRealtimeSession()
    session.finish()
    assert session.failure == f"could not reach {gl.DEFAULT_URL}: ConnectionError"


@pytest.mark.parametrize("body", [{}, {"url": "https://x.example/a"}, ValueError("no json")])
def test_an_init_answer_without_a_websocket_url_fails(api, body):
    api.answer = Answer(201, body)
    session = t.GladiaRealtimeSession()
    session.finish()
    assert session.failure and api.opened == []


def test_a_refused_websocket_handshake_reads_the_key_again(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    api.conn.refuse = t.realtime.RealtimeError("refused", refused=True)
    session = t.GladiaRealtimeSession()
    session.finish()
    assert forgotten and session.failure == "refused"


def test_the_key_never_goes_over_plain_http_to_another_host(api):
    api.env.config.gladia_realtime_url = "http://example.com/v2/live"
    session = t.GladiaRealtimeSession()
    session.finish()
    assert api.posts == []
    assert session.failure == "refusing to send the API key to http://example.com/v2/live; use wss"


def test_a_clean_close_after_the_stop_is_the_answer(api):
    session = t.GladiaRealtimeSession()
    api.conn.at_end = [utt("Rest."), None]
    assert session.finish() == "Rest."
    assert session.failure is None and not session.uncertain_end


def test_a_close_before_the_stop_is_a_failure(api):
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


def test_no_answer_fails_after_the_deadline(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.3)
    session = t.GladiaRealtimeSession()
    api.conn.at_end = [utt("late")]
    assert session.finish() == "late"
    assert session.failure == "no transcript within 0.3 s after the stop"


def test_typed_ahead_with_type_interim(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("Das ist", final=False), utt("Das ist ein", final=False))
    wait_for(lambda: typed(api) == " Das ist")
    api.conn.at_end = [utt("Das ist ein Test."), POST_FINAL]
    assert session.finish() == "Das ist ein Test."
    assert typed(api) == " Das ist ein Test."


def test_typed_words_the_end_leaves_unconfirmed_keep_the_recording(api, monkeypatch):
    api.env.config.type_interim = True
    monkeypatch.setattr(t, "choose_route", lambda: "type")
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("send it", final=False), utt("send it now", final=False))
    wait_for(lambda: typed(api) == " send it")
    api.conn.at_end = [utt("send"), POST_FINAL]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None


def test_the_partial_utterance_is_the_emacs_tail(api, monkeypatch):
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
    session = t.GladiaRealtimeSession()
    api.conn.push(utt("Noch nicht", final=False))
    wait_for(lambda: calls == [("", " Noch nicht")])
    api.conn.push(utt("Noch nicht fertig.", final=True))
    wait_for(lambda: "".join(c[0] for c in calls) == " Noch nicht fertig.")
    assert session.tail == ""  # the final text removes it
    session.finish()


def test_a_slow_dripping_init_fails_at_a_total_deadline(api, monkeypatch):
    monkeypatch.setattr(t, "GLADIA_INIT_S", 0.2)
    release = threading.Event()

    def slow(url, **kw):  # every read is in time, the answer never completes
        release.wait(10)
        return Answer()

    monkeypatch.setattr(t.requests, "post", slow)
    session = t.GladiaRealtimeSession()
    try:
        session.finish()
    finally:
        release.set()
    assert session.failure == f"no answer from {gl.DEFAULT_URL} within 0.2 s"
    assert api.opened == []


def test_a_dripping_init_closes_its_response_and_ends_its_thread(api, monkeypatch):
    monkeypatch.setattr(t, "GLADIA_INIT_S", 0.2)
    answer = Answer()
    stop_server = threading.Event()  # the server never finishes the body

    def drip(chunk_size=1):
        while not stop_server.is_set():
            time.sleep(0.05)
            yield b" "

    answer.iter_content = drip
    monkeypatch.setattr(t.requests, "post", lambda url, **kw: answer)
    session = t.GladiaRealtimeSession()
    try:
        session.finish()
        assert session.failure == f"no answer from {gl.DEFAULT_URL} within 0.2 s"
        assert answer.closed.wait(5)  # the transport is closed, unfinished
        wait_for(lambda: not any(th.name == "gladia-init" for th in threading.enumerate()))
    finally:
        stop_server.set()


def test_seconds_sent_follows_each_chunks_own_length(api):
    add_audio(1.5)
    session = t.GladiaRealtimeSession()
    session.finish()
    assert session.seconds_sent == pytest.approx(1.5)


# --- the key and the token never reach a message, output, status or usage ---


def _all_output(api, out, session):
    return out.out + out.err + repr(api.shown) + (session.failure or "")


def test_the_key_or_token_in_a_server_error_never_reaches_the_output(api, capsys):
    session = t.GladiaRealtimeSession()
    api.conn.push(
        {"type": "error", "error": {"status_code": 400, "message": f"key {KEY} rejected at {WS_URL}"}}
    )
    wait_for(lambda: session.failure is not None)
    session.finish()
    out = capsys.readouterr()
    text = _all_output(api, out, session)
    assert KEY not in text and TOKEN not in text


def test_a_short_key_in_a_server_error_never_reaches_the_output(api, capsys, monkeypatch):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    session = t.GladiaRealtimeSession()
    try:
        api.conn.push({"type": "error", "error": {"message": "API key proxy-secret is invalid"}})
        wait_for(lambda: session.failure is not None)
    finally:
        session.finish()
    out = capsys.readouterr()
    assert "gladia-realtime failed:" in out.out
    assert "proxy-secret" not in _all_output(api, out, session)


def test_a_short_key_in_an_init_error_never_reaches_the_output(api, capsys, monkeypatch):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    api.answer = Answer(400, {"message": "API key proxy-secret is invalid"})
    session = t.GladiaRealtimeSession()
    session.finish()
    out = capsys.readouterr()
    assert "gladia-realtime failed:" in out.out
    assert "proxy-secret" not in _all_output(api, out, session)


def test_the_key_never_reaches_the_output_when_the_connection_fails(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)  # the real client
    api.answer = Answer(201, {"id": "x", "url": f"ws://localhost:9/v2/live?token={TOKEN}"})
    session = t.GladiaRealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert "gladia-realtime failed: could not connect to ws://localhost:9/v2/live" in out.out
    text = _all_output(api, out, session)
    assert KEY not in text and TOKEN not in text


def test_a_close_reason_with_the_key_and_the_token_never_shows(api, capsys, monkeypatch):
    """The real client against a server that records every message and
    closes with the key and the token in the reason."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        seen["path"] = socket.request.path
        seen["headers"] = {k.lower(): v for k, v in socket.request.headers.raw_items()}
        socket.close(1008, f"key {KEY} token {TOKEN} not valid")

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.answer = Answer(201, {"id": "x", "url": f"ws://localhost:{port}/v2/live?token={TOKEN}"})
    try:
        session = t.GladiaRealtimeSession()
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    out = capsys.readouterr()
    assert KEY not in json.dumps(seen["headers"]) and KEY not in seen["path"]
    assert "authorization" not in seen["headers"] and "x-gladia-key" not in seen["headers"]
    assert session.failure
    text = _all_output(api, out, session)
    assert KEY not in text and TOKEN not in text


def test_the_real_client_sends_stop_recording_and_reads_post_final_transcript(api, monkeypatch):
    """The real client against a server speaking Gladia's protocol."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        while True:
            message = socket.recv()
            seen["messages"].append(message)
            if isinstance(message, str) and json.loads(message) == {"type": "stop_recording"}:
                socket.send(json.dumps(utt("Fertig.")))
                socket.send(json.dumps(POST_FINAL))
                socket.close()
                return

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.answer = Answer(201, {"id": "x", "url": f"ws://localhost:{port}/v2/live?token={TOKEN}"})
    try:
        session = t.GladiaRealtimeSession()
        add_audio(0.3)
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    assert session.failure is None
    assert typed(api) == " Fertig."
    assert any(isinstance(m, bytes) for m in seen["messages"][:-1])  # binary audio
    assert json.loads(seen["messages"][-1]) == {"type": "stop_recording"}


def test_the_usage_record_never_holds_the_key(api):
    session = t.GladiaRealtimeSession()
    add_audio(0.5)
    api.conn.push(utt("Said."))
    wait_for(lambda: typed(api) == " Said.")
    session.finish()
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1
    record = records[0]
    assert record["engine"] == "gladia-realtime" and record["provider"] == "gladia"
    assert record["kind"] == "stream" and record["seconds"] == pytest.approx(0.5)
    text = usage.usage_file().read_text()
    assert KEY not in text and TOKEN not in text


def test_the_start_up_line(monkeypatch, capsys):
    config = argparse.Namespace(
        stream=True,
        stream_engine="gladia-realtime",
        gladia_realtime_model=gl.DEFAULT_MODEL,
        gladia_realtime_url=gl.DEFAULT_URL,
        api_vocabulary=False,
        final_engine="whisper",
        api=None,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    t.print_banner()
    assert f"(gladia-realtime, {gl.DEFAULT_MODEL} at {gl.DEFAULT_URL})" in capsys.readouterr().out


def test_the_vocabulary_line():
    assert t.gladia_vocabulary_line([]) == "Realtime vocabulary: none sent, text.vocabulary is empty"
    assert t.gladia_vocabulary_line(["a"]) == "Realtime vocabulary: 1 terms as custom_vocabulary"
    assert t.gladia_vocabulary_line(["x" * 500]) == "Realtime vocabulary: none sent, the terms are too long"
    many = [f"t{i}" for i in range(gl.MAX_TERMS + 3)]
    assert t.gladia_vocabulary_line(many) == (
        f"Realtime vocabulary: {gl.MAX_TERMS} terms as custom_vocabulary; the other 3 don't fit"
    )


def test_the_recording_starts_a_gladia_session(monkeypatch):
    import types

    made = []
    monkeypatch.setattr(
        t, "config", argparse.Namespace(stream=True, stream_engine="gladia-realtime", silence_stop_s=0, max_s=0), raising=False
    )
    monkeypatch.setattr(t, "GladiaRealtimeSession", lambda: made.append(1) or "session")
    monkeypatch.setattr(t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.start_recording()
    assert made == [1] and t.session == "session"


# --- the URL option ---


def parse(monkeypatch, **trans):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": {"stream_engine": "gladia-realtime", **trans}})
    monkeypatch.setattr("sys.argv", ["talktype"])
    return t.parse_args()


def test_the_default_url_and_model_are_gladias(monkeypatch):
    args = parse(monkeypatch)
    assert (args.gladia_realtime_url, args.gladia_realtime_model) == (gl.DEFAULT_URL, gl.DEFAULT_MODEL)


@pytest.mark.parametrize("url", ["wss://api.gladia.io/v2/live", "http://example.com/v2/live", "ftp://x/y", "https:///x"])
def test_a_url_that_is_not_https_is_a_config_error(monkeypatch, capsys, url):
    with pytest.raises(SystemExit):
        parse(monkeypatch, gladia_realtime_url=url)
    assert "must be an https:// URL" in capsys.readouterr().err


def test_http_to_this_machine_is_accepted(monkeypatch):
    args = parse(monkeypatch, gladia_realtime_url="http://localhost:9/v2/live")
    assert args.gladia_realtime_url == "http://localhost:9/v2/live"


# --- engines, capabilities and providers ---


def test_gladia_is_a_cloud_stream_engine():
    assert "gladia-realtime" in engines.CLOUD and "gladia-realtime" in engines.NATIVE
    assert engines.ENGINE_EXTRA["gladia-realtime"] == "realtime"
    assert "gladia-realtime" in engines.ENGINES


def test_the_capabilities_entry():
    entry = capabilities.ENTRIES["gladia-realtime"]
    assert (entry.output, entry.location, entry.vocabulary_hint) == ("phrase", "cloud", "custom_vocabulary")
    assert entry.detects_language and entry.languages == gl.LANGUAGES
    assert entry.cost_per_min == pytest.approx(0.43 / 60, abs=1e-5)  # EUR 0.43 an hour
    assert entry.model_prices["solaria-3"] == pytest.approx(0.35 / 60, abs=1e-5)
    assert entry.default_model == gl.DEFAULT_MODEL
    assert entry.model_key == "gladia_realtime_model"
    assert not entry.takes_prompt and entry.verbatim_switch is None
    assert entry.price_url and entry.api_docs_url
    assert capabilities.STREAM_URLS["gladia-realtime"] == ("gladia_realtime_url", gl.DEFAULT_URL)
    setup = capabilities.capabilities_for(
        {
            "transcription": {
                "streaming": True,
                "stream_engine": "gladia-realtime",
                "final_engine": "api",
                "api_url": "https://api.openai.com/v1/audio/transcriptions",
            }
        }
    )
    assert setup.stream.name == "gladia-realtime" and setup.final is None


def test_an_init_url_on_this_machine_is_local_and_free():
    entry = capabilities.entry("gladia-realtime", {"gladia_realtime_url": "http://localhost:9/v2/live"})
    assert entry.location == "local" and entry.cost_per_min == 0.0


def test_a_provider_at_the_gladia_host_keys_gladia_and_no_other_engine():
    def used(provider, engine):
        config = {"providers": {"g": provider}, "transcription": {"provider": "g"}}
        return providers.stream_url(providers.resolve(config, None), engine)

    key = {"api_key_command": "pass show gladia"}
    provider = {"api_url": "https://api.gladia.io/v2/pre-recorded", **key}
    assert used(provider, "gladia-realtime") == gl.DEFAULT_URL
    for other in ("openai-realtime", "deepgram-realtime", "soniox-realtime", "elevenlabs-realtime"):
        with pytest.raises(providers.ProviderError):
            used(provider, other)
    with pytest.raises(providers.ProviderError):
        used({"api_url": "https://api.openai.com/v1/audio/transcriptions", **key}, "gladia-realtime")
