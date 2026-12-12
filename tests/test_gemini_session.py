"""GeminiRealtimeSession: Gemini Transcribe Live while you speak (#171).

The fake connection of test_realtime_session stands in for the WebSocket,
answering the setup with setupComplete and the end of the stream with
what a test says. The API key is in the URL's query here: the tests at
the end fail if it reaches a log line, an error, a status or a usage
record, also with the real client against a local server. What the
session shares with RealtimeSession and DeepgramRealtimeSession is tested
there.
"""

import argparse
import base64
import json
import os
import threading
import time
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

from talktype import apikey, capabilities, engines, gemini as gm, providers, usage  # noqa: E402
import talktype.app as t  # noqa: E402

KEY = "AIzaSyTestKeyNotReal0123456789abcdefg"
SETUP_COMPLETE = {"setupComplete": {}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


TURN = {"serverContent": {"turnComplete": True}}


class GeminiConnection(FakeConnection):
    """Gemini: the setup is answered by setupComplete, audioStreamEnd by at_end."""

    def send(self, event):
        self.sent.append(event)
        if "setup" in event:
            self.push(SETUP_COMPLETE)
        elif event.get("realtimeInput", {}).get("audioStreamEnd"):
            self.push(*self.at_end)

    def audio(self):
        pcm = b"".join(
            base64.b64decode(e["realtimeInput"]["audio"]["data"])
            for e in self.sent
            if "audio" in e.get("realtimeInput", {})
        )
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.gemini_realtime_url = gm.DEFAULT_URL
    config.gemini_realtime_model = gm.DEFAULT_MODEL
    config.stream_tail = False
    config.stream_engine = "gemini-realtime"
    config.max_s = 120
    monkeypatch.setenv("TALKTYPE_TEST_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TALKTYPE_TEST_KEY"))
    conn = GeminiConnection()
    conn.at_end = [TURN]
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened
    opened.clear()

    def connect(url, key, timeout=10, scheme="Bearer", header=None, in_url=False):
        opened.append((url, key, header, in_url))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    monkeypatch.setattr(t, "GEMINI_FINAL_GRACE_S", 0.1)
    monkeypatch.setattr(t, "GEMINI_QUIET_GRACE_S", 0.2)
    return realtime_api


def test_final_pieces_are_written_while_you_speak(api):
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(interim("Hello"), final("Hello world."), TURN)
    wait_for(lambda: typed(api) == " Hello world.")  # before the stop
    api.conn.push(interim("Bye"))  # the next turn began before the stop
    wait_for(lambda: session._transcript.last_interim == "Bye")
    api.conn.at_end = [final("Bye."), TURN]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world. Bye."
    assert api.history.entries == [("Hello world. Bye.", "Hello world. Bye.")]
    assert api.history.pending is None and not session.uncertain_end
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_interim_hypotheses_are_never_typed(api):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = []
    api.conn.push(interim("Maybe"), interim("Maybe this"))
    wait_for(lambda: session._transcript.last_interim == "Maybe this")
    assert typed(api) == ""  # while you speak, never
    # Only at the end are the words no final text came for written (#173).
    assert session.finish() == "Maybe this"


def test_the_key_is_in_the_url_only_and_the_setup_goes_first(api):
    api.env.config.language = "de"
    session = t.GeminiRealtimeSession()
    session.finish()
    (url, key, header, in_url), = api.opened
    # The key is in the query and in no header; realtime.connect words its
    # errors with the URL cut at the query (tested below with the real client).
    assert url == gm.connect_url(gm.DEFAULT_URL, KEY) and key == KEY
    assert header is None and in_url
    assert session._url() == gm.DEFAULT_URL  # what is logged: no key
    assert api.conn.sent == [gm.setup(gm.DEFAULT_MODEL, "de"), gm.end()]


def test_the_model_and_vocabulary_come_from_the_config(api):
    api.env.config.gemini_realtime_model = "gemini-3.5-transcribe-live"
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    t.GeminiRealtimeSession().finish()
    setup = api.conn.sent[0]["setup"]
    assert setup["model"] == "models/gemini-3.5-transcribe-live"
    assert setup["inputAudioTranscription"]["customVocabulary"] == ["ONNX", "LiveKit"]


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.GeminiRealtimeSession().finish()
    assert "customVocabulary" not in api.conn.sent[0]["setup"]["inputAudioTranscription"]


def test_the_recording_goes_out_whole_at_16_khz_after_the_setup(api):
    session = t.GeminiRealtimeSession()
    for _ in range(5):
        add_audio(0.1)
    session.finish()
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600 and set(samples.tolist()) == {3276}
    assert "setup" in api.conn.sent[0] and api.conn.sent[-1] == gm.end()
    assert session.seconds_sent == pytest.approx(0.5)


def test_audio_waits_for_setup_complete(api):
    api.conn.send = lambda event: api.conn.sent.append(event)  # no setupComplete yet
    add_audio(0.2)
    session = t.GeminiRealtimeSession()
    time.sleep(0.3)
    assert [list(e) for e in api.conn.sent] == [["setup"]]
    api.conn.push(SETUP_COMPLETE)
    api.conn.at_end = []
    wait_for(lambda: len(api.conn.sent) > 1)
    session.finish()


def test_no_setup_complete_fails_the_stream(api, monkeypatch):
    monkeypatch.setattr(t, "GEMINI_SETUP_S", 0.2)
    api.conn.send = lambda event: api.conn.sent.append(event)
    session = t.GeminiRealtimeSession()
    wait_for(lambda: session.failure is not None)
    assert session.failure == "no setupComplete from the server within 0.2 s"
    session.finish()


def test_an_error_before_setup_complete_fails_the_stream(api):
    api.conn.send = lambda event: api.conn.push(
        {"error": {"message": "bad setup", "status": "INVALID_ARGUMENT"}}
    )
    session = t.GeminiRealtimeSession()
    wait_for(lambda: session.failure is not None)
    assert session.failure == "bad setup (INVALID_ARGUMENT)"
    session.finish()


def test_the_replacements_apply(api):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = [final("Install onyx now."), TURN]
    assert session.finish() == "Install onnx now."


def test_a_turn_end_releases_a_held_number(api, monkeypatch):
    from talktype import numerals

    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.GeminiRealtimeSession()
    api.conn.push(final("Send twenty"), TURN)
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_a_turn_end_after_the_stop_needs_no_wait(api, monkeypatch):
    monkeypatch.setattr(t, "GEMINI_QUIET_GRACE_S", 5)
    monkeypatch.setattr(t, "GEMINI_FINAL_GRACE_S", 5)
    session = t.GeminiRealtimeSession()
    api.conn.at_end = [final("Last."), TURN]
    started = time.monotonic()
    assert session.finish() == "Last."
    assert time.monotonic() - started < 2 and not session.uncertain_end


def test_no_turn_end_after_a_final_piece_ends_by_the_grace_and_keeps_the_recording(
    api, capsys
):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = [final("Last.")]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None and session.uncertain_end
    assert typed(api) == " Last."
    assert api.history.pending is not None and api.beeps == []
    assert "recording kept for the retry key" in capsys.readouterr().out


def test_no_answer_at_all_ends_by_the_quiet_wait(api):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = []
    started = time.monotonic()
    assert session.finish() == ""
    assert time.monotonic() - started < 3
    assert session.failure is None and session.uncertain_end


def test_a_server_error_ends_the_stream_and_says_so(api, capsys):
    session = t.GeminiRealtimeSession()
    api.conn.push({"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    wait_for(lambda: session.failure is not None)
    assert session.failure == "quota (RESOURCE_EXHAUSTED)"
    session.finish()
    assert api.beeps == ["error"]
    assert "gemini-realtime failed: quota" in capsys.readouterr().out


def test_a_refused_key_is_read_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    session = t.GeminiRealtimeSession()
    api.conn.push({"error": {"code": 403, "message": "no", "status": "PERMISSION_DENIED"}})
    try:
        wait_for(lambda: session.failure is not None)
        wait_for(lambda: forgotten)  # the failure shows before the key is forgotten
        assert forgotten
    finally:
        session.finish()


def test_a_short_key_in_a_server_error_never_reaches_the_output(api, capsys, monkeypatch):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    session = t.GeminiRealtimeSession()
    try:
        api.conn.push({"error": {"message": "API key proxy-secret is invalid", "status": "X"}})
        wait_for(lambda: session.failure is not None)
    finally:
        session.finish()
    out = capsys.readouterr()
    assert "gemini-realtime failed:" in out.out
    assert "proxy-secret" not in out.out + out.err + repr(api.shown) + session.failure


def test_a_connect_failure_text_with_a_short_key_is_cut(api, capsys, monkeypatch):
    monkeypatch.setenv("TALKTYPE_TEST_KEY", "proxy-secret")
    api.conn.refuse = t.realtime.RealtimeError("refused for proxy-secret", refused=True)
    session = t.GeminiRealtimeSession()
    session.finish()
    out = capsys.readouterr()
    assert "proxy-secret" not in out.out + out.err + repr(api.shown) + session.failure


def test_interim_text_after_the_stop_keeps_the_stream_open_for_a_later_final(api, monkeypatch):
    monkeypatch.setattr(t, "GEMINI_QUIET_GRACE_S", 0.6)
    session = t.GeminiRealtimeSession()
    api.conn.at_end = []
    threading.Timer(0.4, api.conn.push, (interim("Late"),)).start()
    threading.Timer(0.8, api.conn.push, (final("Late words."), TURN)).start()
    assert session.finish() == "Late words."
    assert not session.uncertain_end and session.failure is None


def test_a_turn_end_from_before_the_stop_does_not_end_the_stream(api):
    session = t.GeminiRealtimeSession()
    add_audio()
    # An earlier turn's end, delivered only after the end message was sent,
    # then the last words and their own turn end.
    api.conn.at_end = [TURN]
    threading.Timer(0.1, api.conn.push, (final("Late words."), TURN)).start()
    assert session.finish() == "Late words."
    assert not session.uncertain_end


def test_a_turn_end_alone_after_the_stop_is_uncertain(api):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = [TURN]  # nothing said after the end: an earlier turn's
    assert session.finish() == ""
    assert session.uncertain_end and session.failure is None


def test_a_clean_close_after_a_final_piece_keeps_the_recording(api, capsys):
    session = t.GeminiRealtimeSession()
    api.conn.at_end = [final("Last."), None]  # closed, no turn end
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None and session.uncertain_end
    assert typed(api) == " Last."
    assert api.history.pending is not None
    assert "recording kept for the retry key" in capsys.readouterr().out


def test_the_quiet_wait_starts_after_the_end_was_sent(api, monkeypatch):
    monkeypatch.setattr(t, "GEMINI_QUIET_GRACE_S", 0.4)
    send = api.conn.send

    def slow(event):
        if event.get("realtimeInput", {}).get("audioStreamEnd"):
            time.sleep(0.6)  # a send that blocks longer than the quiet wait
            send(event)
            return
        send(event)

    api.conn.send = slow
    api.conn.at_end = [final("After the block."), TURN]
    session = t.GeminiRealtimeSession()
    assert session.finish() == "After the block."
    assert not session.uncertain_end


def test_a_refused_handshake_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(1))
    api.conn.refuse = t.realtime.RealtimeError("refused", refused=True)
    session = t.GeminiRealtimeSession()
    session.finish()
    assert forgotten and session.failure == "refused"


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.gemini_realtime_url = "ws://example.com/gemini?key=nope"
    session = t.GeminiRealtimeSession()
    session.finish()
    assert api.opened == []
    assert session.failure == "refusing to send the API key to ws://example.com/gemini; use wss"


def test_a_server_closing_before_the_answer_is_a_failure(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(final("Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


# --- the key never reaches output, status or usage ---


def test_the_key_never_reaches_the_output_when_the_connection_fails(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)  # the real client
    api.env.config.gemini_realtime_url = "ws://localhost:9/ws/gemini"
    session = t.GeminiRealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert "gemini-realtime failed: could not connect to ws://localhost:9/ws/gemini" in out.out
    assert KEY not in out.out + out.err + repr(api.shown) + (session.failure or "")
    assert "key=" not in out.out + out.err + repr(api.shown)


def test_the_key_in_a_server_error_never_reaches_the_output(api, capsys):
    session = t.GeminiRealtimeSession()
    api.conn.push(
        {"error": {"message": f"key {KEY} invalid at {gm.DEFAULT_URL}?key={KEY}", "status": "X"}}
    )
    wait_for(lambda: session.failure is not None)
    session.finish()
    out = capsys.readouterr()
    assert KEY not in out.out + out.err + repr(api.shown) + session.failure


def test_a_close_reason_with_the_key_never_reaches_the_output(api, capsys, monkeypatch):
    """The real client against a server that closes with the key in the reason."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {}

    def handle(socket):
        seen["path"] = socket.request.path
        seen["headers"] = dict(socket.request.headers)
        socket.recv()  # the setup
        socket.close(1008, f"API key {KEY} not valid")

    server = serve(handle, "localhost", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.gemini_realtime_url = f"ws://localhost:{port}/ws/gemini"
    try:
        session = t.GeminiRealtimeSession()
        t.transcribe_and_paste(LOUD, session)
    finally:
        server.shutdown()
    out = capsys.readouterr()
    # The key went in the query, and only there.
    assert urllib.parse.parse_qsl(urllib.parse.urlsplit(seen["path"]).query) == [("key", KEY)]
    assert KEY not in json.dumps({k: v for k, v in seen["headers"].items()}).replace(
        seen["headers"].get("Host", ""), ""
    )
    assert session.failure and KEY not in session.failure
    assert KEY not in out.out + out.err + repr(api.shown)


def test_the_usage_record_never_holds_the_key(api, tmp_path):
    session = t.GeminiRealtimeSession()
    add_audio(0.5)
    api.conn.push(final("Said."), TURN)
    wait_for(lambda: typed(api) == " Said.")
    session.finish()
    t.record_dictation(LOUD, session)
    records = usage.read(usage.usage_file())
    assert len(records) == 1
    record = records[0]
    assert record["engine"] == "gemini-realtime" and record["provider"] == "gemini"
    assert record["kind"] == "stream" and record["seconds"] == pytest.approx(0.5)
    assert record["usd_per_min"] == 0.0064
    assert KEY not in usage.usage_file().read_text() and "key=" not in usage.usage_file().read_text()


def test_the_start_up_line_names_the_url_without_a_query(monkeypatch, capsys):
    config = argparse.Namespace(
        stream=True,
        stream_engine="gemini-realtime",
        gemini_realtime_model=gm.DEFAULT_MODEL,
        gemini_realtime_url=f"{gm.DEFAULT_URL}?key={KEY}",
        max_s=120,
        api_vocabulary=False,
        final_engine="whisper",
        api=None,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    t.print_banner()
    out = capsys.readouterr().out
    assert f"gemini-realtime, {gm.DEFAULT_MODEL} at {gm.DEFAULT_URL})" in out
    assert KEY not in out and "key=" not in out
    assert "at most 10 minutes" not in out


@pytest.mark.parametrize("max_s", [0, 600])
def test_the_start_up_warns_when_the_recording_may_outlast_the_session(
    monkeypatch, capsys, max_s
):
    config = argparse.Namespace(
        stream=True,
        stream_engine="gemini-realtime",
        gemini_realtime_model=gm.DEFAULT_MODEL,
        gemini_realtime_url=gm.DEFAULT_URL,
        max_s=max_s,
        api_vocabulary=False,
        final_engine="whisper",
        api=None,
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "engine_notes_shown", set())
    t.print_banner()
    assert "sessions last at most 10 minutes" in capsys.readouterr().out


def test_the_vocabulary_line():
    assert t.gemini_vocabulary_line([]) == "Realtime vocabulary: none sent, text.vocabulary is empty"
    assert t.gemini_vocabulary_line(["a"]) == "Realtime vocabulary: 1 terms as customVocabulary"
    assert (
        t.gemini_vocabulary_line([f"t{i}" for i in range(1001)])
        == "Realtime vocabulary: 1000 terms as customVocabulary; the other 1 don't fit"
    )


def test_the_recording_starts_a_gemini_session(monkeypatch):
    import types

    made = []
    monkeypatch.setattr(
        t, "config",
        argparse.Namespace(
            stream=True, stream_engine="gemini-realtime", silence_stop_s=0, max_s=0
        ),
        raising=False,
    )
    monkeypatch.setattr(t, "GeminiRealtimeSession", lambda: made.append(1) or "session")
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.start_recording()
    assert made == [1] and t.session == "session"


# --- engines, capabilities and providers ---


def test_gemini_is_a_cloud_stream_engine():
    assert "gemini-realtime" in engines.CLOUD and "gemini-realtime" in engines.NATIVE
    assert engines.ENGINE_EXTRA["gemini-realtime"] == "realtime"
    assert "gemini-realtime" in engines.ENGINES


def test_the_capabilities_entry():
    entry = capabilities.ENTRIES["gemini-realtime"]
    assert (entry.output, entry.location, entry.vocabulary_hint) == (
        "phrase",
        "cloud",
        "customVocabulary",
    )
    assert entry.detects_language and entry.languages is None
    assert entry.cost_per_min == 0.0064
    assert entry.default_model == gm.DEFAULT_MODEL
    assert capabilities.STREAM_URLS["gemini-realtime"] == ("gemini_realtime_url", gm.DEFAULT_URL)
    assert urllib.parse.urlsplit(gm.DEFAULT_URL).hostname == gm.HOST
    setup = capabilities.capabilities_for(
        {"transcription": {"streaming": True, "stream_engine": "gemini-realtime", "final_engine": "api",
                           "api_url": "https://api.openai.com/v1/audio/transcriptions"}}
    )
    assert setup.stream.name == "gemini-realtime" and setup.final is None


def test_a_provider_at_the_google_host_keys_gemini_and_no_other_engine():
    def used(provider, engine):
        config = {
            "providers": {"g": provider},
            "transcription": {"provider": "g"},
        }
        resolved = providers.resolve(config, None)
        return providers.stream_url(resolved, engine)

    key = {"api_key_env": "GEMINI_API_KEY"}
    api = {"api_url": "https://generativelanguage.googleapis.com/v1beta/openai/audio/transcriptions", **key}
    rt = {"api_url": "https://example.com/x", "realtime_url": gm.DEFAULT_URL, **key}
    for provider in (api, rt):
        url = used(provider, "gemini-realtime")
        assert url == gm.DEFAULT_URL
        assert urllib.parse.urlsplit(url).hostname == gm.HOST
        for other in ("openai-realtime", "mistral-realtime", "deepgram-realtime", "elevenlabs-realtime"):
            with pytest.raises(providers.ProviderError):
                used(provider, other)
    # Another host does not key Gemini.
    with pytest.raises(providers.ProviderError):
        used({"api_url": "https://api.openai.com/v1/audio/transcriptions", **key}, "gemini-realtime")


# #173: after a pause the server's final text stops at the first pause; the
# interim text, cumulative for the whole session, holds all of it.
SPOKEN = "front left This is the dummy output module. You can find it in /run/user/1000"
GENERATION = {"serverContent": {"generationComplete": True}}


def cumulative(text):
    words = text.split()
    return [interim(" ".join(words[:n])) for n in range(1, len(words) + 1)]


def test_the_interim_completes_a_final_that_stops_at_the_first_pause(api, capsys):
    session = t.GeminiRealtimeSession()
    add_audio()
    api.conn.push(*cumulative(SPOKEN))
    api.conn.at_end = [final("front left"), GENERATION]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " " + SPOKEN
    assert not session.uncertain_end and session.failure is None
    assert api.history.pending is None
    out = capsys.readouterr().out
    assert "completed the final text from the interim: 12 words added to 2" in out
    assert "dummy" not in out


def test_the_completion_goes_through_replacements(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left Install onyx now."))
    api.conn.at_end = [final("front left"), TURN]
    session.finish()
    assert typed(api) == " front left Install onnx now."


def test_finals_that_match_the_interim_add_nothing(api, capsys):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("Hello world."))
    api.conn.at_end = [final("hello, world"), TURN]  # case and punctuation differ
    session.finish()
    assert typed(api) == " hello, world"
    assert not session.uncertain_end
    assert "completed" not in capsys.readouterr().out


def test_finals_that_differ_from_the_interim_add_nothing_and_are_uncertain(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("Something else entirely"))
    api.conn.at_end = [final("front left"), TURN]
    session.finish()
    assert typed(api) == " front left"
    assert session.uncertain_end and session.failure is None


def test_finals_from_two_turns_are_completed_once(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(final("front left"), TURN)  # a turn before the stop
    wait_for(lambda: typed(api) == " front left")
    # #175: the interim restarts in the next turn, it is compared with that
    # turn's finals only
    api.conn.push(*cumulative("This is the end of it"))
    wait_for(lambda: session._transcript.last_interim == "This is the end of it")
    api.conn.at_end = [final("This is"), TURN]
    session.finish()
    assert typed(api) == " front left This is the end of it"
    assert not session.uncertain_end


def test_the_completion_is_written_after_a_wait_ended_the_stream_too(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left and then more"))
    api.conn.at_end = [final("front left")]  # no turn end: the grace ends it
    session.finish()
    assert typed(api) == " front left and then more"
    assert session.uncertain_end


def test_nothing_is_completed_after_a_failure(api):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left and then more"))
    api.conn.at_end = [final("front left"), {"error": {"message": "boom"}}]
    session.finish()
    assert typed(api) == " front left" and session.failure


def test_a_failure_after_the_answer_adds_nothing(api, monkeypatch):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left and then more"))
    api.conn.at_end = [final("front left"), TURN]
    close = api.conn.close

    def failing_close():
        session._fail("the close failed")  # after the answer, before flush()
        close()

    monkeypatch.setattr(api.conn, "close", failing_close)
    monkeypatch.setattr(api.conn, "abort", failing_close)
    session.finish()
    assert session.failure == "the close failed"
    assert typed(api) == " front left"


def test_a_log_that_raises_neither_loses_the_completion_nor_the_cleanup(api, monkeypatch):
    log_stream = t.log_stream

    def closed(message):  # only the diagnostic fails
        if message.startswith("gemini:"):
            raise ValueError("I/O operation on closed file")
        log_stream(message)

    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left and then more"))
    api.conn.at_end = [final("front left"), TURN]
    monkeypatch.setattr(t, "log_stream", closed)
    session.finish()
    assert typed(api) == " front left and then more"
    assert not session.uncertain_end


def test_the_log_lines_hold_counts_and_no_dictated_text(api, capsys):
    session = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("front left zebra giraffe"))
    api.conn.at_end = [final("front left"), TURN]
    session.finish()
    other = t.GeminiRealtimeSession()
    api.conn.push(*cumulative("kangaroo wombat"))
    api.conn.at_end = [final("front left"), TURN]
    other.finish()
    out = capsys.readouterr().out
    assert "completed the final text from the interim: 2 words added to 2" in out
    assert "nothing added" in out
    assert "zebra" not in out and "giraffe" not in out
    assert "kangaroo" not in out and "wombat" not in out
