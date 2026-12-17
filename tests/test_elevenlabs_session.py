"""ElevenLabsRealtimeSession: ElevenLabs Scribe Realtime while you speak (#134).

The fake connection of test_realtime_session stands in for the WebSocket,
answering the last commit with ElevenLabs' committed transcript; the last
tests run the real client against a local server playing the API. What
the session shares with RealtimeSession and DeepgramRealtimeSession (the
deadline after the stop, a stalled network, the key read late, the Emacs
tail's queue) is tested there.
"""

import argparse
import base64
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

from test_nemotron_pending import LOUD, QUIET  # noqa: E402
from test_realtime_session import KEY, REAL_CONNECT, FakeConnection, typed  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import add_audio, env, wait_for  # noqa: E402,F401

from talktype import apikey, capabilities, elevenlabs as el, engines, numerals, realtime  # noqa: E402
import talktype.app as t  # noqa: E402


def partial(text):
    return {"message_type": "partial_transcript", "text": text}


def committed(text):
    return {"message_type": "committed_transcript", "text": text}


EMPTY = committed("")  # the answer to a commit with nothing left


class ElevenLabsConnection(FakeConnection):
    """ElevenLabs: audio as input_audio_chunk; at_commit answers the commit."""

    def send(self, event):
        self.sent.append(event)
        if event.get("commit"):
            self.push(*self.at_commit)

    def audio(self):
        pcm = b"".join(base64.b64decode(e["audio_base_64"]) for e in self.sent)
        return np.frombuffer(pcm, "<i2")


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.elevenlabs_realtime_url = el.DEFAULT_URL
    config.elevenlabs_realtime_model = el.DEFAULT_MODEL
    config.stream_tail = False
    conn = ElevenLabsConnection(at_commit=[EMPTY])
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened

    def connect(url, key, timeout=10, scheme="Bearer", header=None):
        opened.append((url, key, header))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    monkeypatch.setattr(t, "ELEVENLABS_FINAL_GRACE_S", 0.1)
    return realtime_api


def test_committed_transcripts_are_written_while_you_speak(api):
    session = t.ElevenLabsRealtimeSession()
    add_audio()
    api.conn.push(partial("Hello"))
    api.conn.push(committed("Hello world."))
    wait_for(lambda: typed(api) == " Hello world.")  # before the stop
    api.conn.at_commit = [committed("Bye.")]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Hello world. Bye."
    assert api.history.entries == [("Hello world. Bye.", "Hello world. Bye.")]
    # "Bye." ended by the grace, so the recording stays for the retry key.
    assert api.history.pending is not None
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_partial_transcripts_are_never_typed(api):
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(partial("Maybe"), partial("Maybe this"))
    assert session.finish() == ""
    assert typed(api) == ""


def test_the_url_has_the_settings_and_the_key_goes_as_xi_api_key(api):
    api.env.config.language = "de"
    session = t.ElevenLabsRealtimeSession()
    session.finish()
    assert api.opened == [
        (el.stream_url(el.DEFAULT_URL, "scribe_v2_realtime", "de"), KEY, "xi-api-key")
    ]
    assert api.conn.sent == [el.commit()]  # no set-up message, no audio


def test_the_model_comes_from_the_config(api):
    api.env.config.elevenlabs_realtime_model = "scribe_v3_live"
    t.ElevenLabsRealtimeSession().finish()
    assert ("model_id", "scribe_v3_live") in urllib.parse.parse_qsl(
        urllib.parse.urlsplit(api.opened[0][0]).query
    )


def test_the_vocabulary_goes_as_keyterms_with_api_vocabulary(api):
    api.env.config.api_vocabulary = True
    api.env.config.vocabulary = ["ONNX", "LiveKit"]
    t.ElevenLabsRealtimeSession().finish()
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(api.opened[0][0]).query)
    assert [v for k, v in query if k == "keyterms"] == ["ONNX", "LiveKit"]


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["ONNX"]
    t.ElevenLabsRealtimeSession().finish()
    assert "keyterms" not in api.opened[0][0]


def test_the_recording_goes_out_whole_at_16_khz(api):
    session = t.ElevenLabsRealtimeSession()
    for _ in range(5):
        add_audio(0.1)  # 0.1 as float: 3276 as PCM16
    session.finish()
    samples = api.conn.audio()
    assert len(samples) == 5 * 1600
    assert set(samples.tolist()) == {3276}
    assert api.conn.sent[-1] == el.commit()
    assert session.seconds_sent == pytest.approx(0.5)


def test_audio_recorded_while_connecting_goes_out_in_one_second_chunks(
    api, monkeypatch
):
    gate = threading.Event()

    def slow(url, key, timeout=10, scheme="Bearer", header=None):
        gate.wait(5)
        return api.conn

    monkeypatch.setattr(t.realtime, "connect", slow)
    session = t.ElevenLabsRealtimeSession()
    add_audio(2.5)
    gate.set()
    session.finish()
    sizes = [
        len(base64.b64decode(e["audio_base_64"]))
        for e in api.conn.sent
        if not e["commit"]
    ]
    assert sizes == [32000, 32000, 16000]


def test_the_replacements_apply(api):
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("Install onyx now.")]
    assert session.finish() == "Install onnx now."


def test_a_commit_releases_a_held_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Send twenty"))
    # A commit follows a second without speech: the number is complete.
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_the_last_words_wait_for_the_grace_after_the_stop(api, monkeypatch):
    monkeypatch.setattr(t, "ELEVENLABS_FINAL_GRACE_S", 0.3)
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("Last.")]
    started = time.monotonic()
    assert session.finish() == "Last."
    took = time.monotonic() - started
    assert 0.3 <= took < 2  # the timer woke finish(), not the deadline
    assert session.failure is None


def test_an_end_by_the_grace_keeps_the_recording(api, capsys):
    """No answer to the last commit, only a transcript the VAD may have
    committed: the text is typed, and the recording stays for the retry
    key in case words after it never came."""
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("Last.")]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None and session.uncertain_end
    assert typed(api) == " Last."
    assert api.history.pending is not None
    assert api.beeps == []
    assert "recording kept for the retry key" in capsys.readouterr().out


def test_an_end_by_the_grace_keeps_a_quiet_recording(api):
    """Too quiet for the local check, but ElevenLabs heard words in it."""
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("Whispered.")]
    t.transcribe_and_paste(QUIET, session)
    assert session.uncertain_end
    assert typed(api) == " Whispered."
    assert api.history.pending is not None


def test_an_answer_clears_the_recording(api):
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Said."))
    wait_for(lambda: typed(api) == " Said.")
    t.transcribe_and_paste(LOUD, session)
    assert not session.uncertain_end
    assert api.history.pending is None


def test_a_receive_error_while_settling_is_a_failure(api, monkeypatch):
    """Only a clean close ends the settling; a broken connection may have
    lost the last words."""
    monkeypatch.setattr(t, "ELEVENLABS_FINAL_GRACE_S", 5)
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [
        committed("One."),
        realtime.RealtimeError("the connection broke (1006)"),
    ]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "the connection broke (1006)"
    assert typed(api) == " One."
    assert api.history.pending is not None
    assert api.beeps == ["error"]


def test_an_empty_answer_needs_no_grace(api, monkeypatch):
    monkeypatch.setattr(t, "ELEVENLABS_FINAL_GRACE_S", 5)
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Said."))
    wait_for(lambda: typed(api) == " Said.")
    started = time.monotonic()
    assert session.finish() == "Said."
    assert time.monotonic() - started < 2


def test_a_crossed_vad_commit_keeps_the_words_after_it(api, monkeypatch):
    """The VAD's transcript of "One." comes after the last commit; the last
    words follow it, and are typed, not lost."""
    monkeypatch.setattr(t, "ELEVENLABS_FINAL_GRACE_S", 0.3)
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("One.")]

    def later():
        time.sleep(0.1)
        api.conn.push(partial("Two"))
        time.sleep(0.4)  # longer than the grace: the partial says more comes
        api.conn.push(committed("Two."))

    threading.Thread(target=later, daemon=True).start()
    assert session.finish() == "One. Two."
    assert typed(api) == " One. Two."


def test_no_answer_after_the_stop_keeps_the_recording(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Half."))
    api.conn.at_commit = []
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.2 s after the stop"
    assert typed(api) == " Half."
    assert api.history.pending is not None  # for the retry key
    assert api.beeps == ["error"]


def test_quota_exceeded_ends_the_stream_and_says_so(api, capsys):
    api.env.config.credit_fallback = False  # the switch off: the old failure (#153)
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Written."))
    api.conn.push({"message_type": "quota_exceeded", "error": "Quota exceeded."}, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "Quota exceeded. (quota_exceeded)"
    assert typed(api) == " Written."
    assert api.history.pending is not None
    assert (
        "elevenlabs-realtime failed: Quota exceeded. (quota_exceeded)"
        in capsys.readouterr().out
    )


def test_an_auth_error_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    session = t.ElevenLabsRealtimeSession()
    api.conn.push({"message_type": "auth_error", "error": "Invalid API key"})
    wait_for(lambda: session.failure is not None)
    session.finish()
    assert forgotten and session.failure == "Invalid API key (auth_error)"


def test_a_refused_handshake_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.refuse = realtime.RealtimeError(
        "wss://api.elevenlabs.io/... answered HTTP 401", refused=True
    )
    session = t.ElevenLabsRealtimeSession()
    session.finish()
    assert forgotten == [True] and "HTTP 401" in session.failure


def test_failing_before_any_word_with_final_engine_api_asks_the_api(
    api, monkeypatch, capsys
):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError(
        "could not connect to wss://api.elevenlabs.io/x: OSError"
    )
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "hello there")
    t.transcribe_and_paste(LOUD, t.ElevenLabsRealtimeSession())
    assert typed(api) == " hello there"
    assert (
        "elevenlabs-realtime wrote nothing; asking the API" in capsys.readouterr().out
    )


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.elevenlabs_realtime_url = (
        "ws://example.com/v1/speech-to-text/realtime"
    )
    session = t.ElevenLabsRealtimeSession()
    session.finish()
    assert api.opened == []
    assert (
        session.failure
        == "refusing to send the API key to ws://example.com/v1/speech-to-text/realtime; use wss"
    )


def test_a_server_closing_after_the_answer_is_no_failure(api):
    session = t.ElevenLabsRealtimeSession()
    api.conn.at_commit = [committed("All."), None]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None
    assert api.history.pending is None and api.beeps == []


def test_a_server_closing_before_the_answer_is_a_failure(api):
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed("Half."), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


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


def test_partial_transcripts_show_as_the_tail_until_committed(api, emacs):
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(partial("The quick brown-"))
    wait_for(lambda: emacs == [("", " The quick brown-")])
    api.conn.push(partial("The quick brown fox"))
    wait_for(lambda: emacs[-1] == ("", " The quick brown fox"))
    api.conn.push(committed("The quick brown fox."))
    wait_for(lambda: "".join(c[0] for c in emacs) == " The quick brown fox.")
    assert emacs[-1] == (" The quick brown fox.", "")  # the text removes the tail
    session.finish()


def test_no_stream_tail_sends_no_tail(api, emacs):
    api.env.config.stream_tail = False
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(partial("Hello"), committed("Hello."))
    wait_for(lambda: emacs)
    session.finish()
    assert emacs == [(" Hello.", None)]


# --- the batch API, for retry with final_engine api ---


class Answer:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.text = json.dumps(
            body if body is not None else {"text": "Hello there.", "words": []}
        )


@pytest.fixture
def rest(monkeypatch):
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            api=None,
            api_url="https://api.elevenlabs.io/v1/speech-to-text",
            api_model=None,
            language="en",
            api_vocabulary=False,
            vocabulary=[],
        ),
        raising=False,
    )
    monkeypatch.setenv("TT_ELEVENLABS_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_ELEVENLABS_KEY"))
    usage = []
    monkeypatch.setattr(
        t, "record_usage", lambda kind, entry, seconds: usage.append((kind, entry.name))
    )
    sent = argparse.Namespace(calls=[], answer=Answer(), usage=usage)

    def post(url, files=None, data=None, auth=None, timeout=None, **kw):
        request = argparse.Namespace(headers={})
        if auth is not None:
            auth(request)
        sent.calls.append((url, files, data, request.headers, kw))
        return sent.answer

    monkeypatch.setattr(t.requests, "post", post)
    return sent


def test_retry_sends_the_wav_and_the_form_to_elevenlabs(rest):
    assert t.transcribe_api(io.BytesIO(b"RIFF....WAVE"), kind="retry") == "Hello there."
    [(url, files, data, headers, extra)] = rest.calls
    assert url == "https://api.elevenlabs.io/v1/speech-to-text"
    assert files["file"][0] == "audio.wav" and files["file"][2] == "audio/wav"
    assert data == [("model_id", "scribe_v2"), ("language_code", "en")]
    assert headers == {"xi-api-key": KEY}  # no Authorization header
    assert extra == {"allow_redirects": False}
    assert rest.usage == [("retry", "elevenlabs-api")]


def test_retry_sends_the_model_and_vocabulary(rest):
    t.config.api_model, t.config.api_vocabulary, t.config.vocabulary = (
        "scribe_v3",
        True,
        ["ONNX"],
    )
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls[0][2] == [
        ("model_id", "scribe_v3"),
        ("language_code", "en"),
        ("keyterms", "ONNX"),
    ]


def test_a_refused_key_is_read_again(rest, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    rest.answer = Answer(401)
    with pytest.raises(
        RuntimeError, match="API refused the key \\(HTTP 401\\)"
    ) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert forgotten == [True] and KEY not in str(error.value)
    assert rest.usage == []


def test_a_used_up_quota_is_named(rest):
    rest.answer = Answer(
        400,
        body={
            "detail": {"status": "quota_exceeded", "message": f"Quota exceeded {KEY}"}
        },
    )
    with pytest.raises(RuntimeError) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert str(error.value) == (
        "API at https://api.elevenlabs.io/v1/speech-to-text answered HTTP 400: Quota exceeded [redacted]"
    )


def test_a_redirect_is_not_followed_and_is_an_error(rest):
    rest.answer = Answer(302, body={})
    with pytest.raises(RuntimeError, match="answered HTTP 302"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


def test_an_answer_without_a_transcript_is_an_error(rest):
    rest.answer = Answer(body={"detail": "x"})
    with pytest.raises(RuntimeError, match="the answer holds no transcript"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


def test_elevenlabs_needs_a_key(rest, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    with pytest.raises(RuntimeError, match="ElevenLabs needs an API key"):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_key_never_goes_over_plain_http(rest):
    t.config.api_url = "http://api.elevenlabs.io/v1/speech-to-text"
    with pytest.raises(
        RuntimeError, match="refusing to send the API key over plain http"
    ):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_vocabulary_lines_for_elevenlabs():
    url = "https://api.elevenlabs.io/v1/speech-to-text"
    assert (
        t.api_vocabulary_line(url, ["A", "B"]) == "API vocabulary: 2 terms as keyterms"
    )
    assert (
        t.api_vocabulary_line(url, ["A", "x" * 51])
        == "API vocabulary: 1 terms as keyterms; the other 1 don't fit"
    )
    assert (
        t.api_vocabulary_line(url, [])
        == "API vocabulary: none sent, text.vocabulary is empty"
    )
    assert (
        t.api_vocabulary_line(url, ["x" * 51])
        == "API vocabulary: none sent, no term fits ElevenLabs' limits"
    )


# --- start-up ---


@pytest.fixture
def cloud(monkeypatch):
    """The api/elevenlabs-live profile with only the realtime extra installed."""
    settings = {
        "api": None,
        "stream": True,
        "stream_engine": "elevenlabs-realtime",
        "final_engine": "api",
        "api_url": "https://api.elevenlabs.io/v1/speech-to-text",
        "api_model": "scribe_v2",
        "api_key_env": None,
        "api_key_command": "gopass show -o some/key",
        "api_vocabulary": False,
        "elevenlabs_realtime_model": el.DEFAULT_MODEL,
        "elevenlabs_realtime_url": el.DEFAULT_URL,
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


def test_the_elevenlabs_live_profile_loads_no_local_model(cloud, monkeypatch, capsys):
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.print_banner(t.resolve_engines())  # no faster-whisper: no exit either
    t.load_whisper_model()  # importing faster_whisper would fail
    assert (cloud.stream_engine, cloud.final_engine) == ("elevenlabs-realtime", "api")
    assert t.whisper_model is None and loaded == []
    out = capsys.readouterr().out
    assert "No local model: elevenlabs-realtime streams, the API retries" in out
    assert (
        "Streaming: types while you speak (elevenlabs-realtime, scribe_v2_realtime "
        "at wss://api.elevenlabs.io/v1/speech-to-text/realtime)" in out
    )
    assert (
        "Retry and recordings the stream wrote nothing for: API scribe_v2 "
        "(https://api.elevenlabs.io/v1/speech-to-text)" in out
    )
    assert "Warning" not in out


def test_the_banner_names_scribe_v2_for_retry_without_api_model(cloud, capsys):
    cloud.api_model = None
    t.print_banner()
    assert (
        "API scribe_v2 (https://api.elevenlabs.io/v1/speech-to-text)"
        in capsys.readouterr().out
    )


def test_the_banner_names_the_vocabulary_sent_as_keyterms(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX", "LiveKit"]
    t.print_banner()
    out = capsys.readouterr().out
    assert "Realtime vocabulary: 2 terms as keyterms" in out
    assert "API vocabulary: 2 terms as keyterms" in out


def test_the_recording_starts_an_elevenlabs_session(cloud, monkeypatch):
    made = []
    monkeypatch.setattr(
        t, "ElevenLabsRealtimeSession", lambda: made.append("elevenlabs") or "session"
    )
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    cloud.silence_stop_s = cloud.max_s = 0
    t.start_recording()
    assert made == ["elevenlabs"] and t.session == "session"


def test_without_a_key_it_falls_back_at_start(cloud, monkeypatch):
    cloud.api_key_command = None
    stub = types.ModuleType("faster_whisper")
    stub.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", stub)
    warning = t.resolve_engines()
    assert cloud.stream_engine == "whisper"
    assert "stream_engine elevenlabs-realtime needs an API key" in warning


def test_the_stream_usage_is_priced_as_elevenlabs(cloud):
    entry = t.stream_entry()
    assert entry.name == "elevenlabs-realtime" and entry.location == "cloud"
    cloud.elevenlabs_realtime_url = "ws://127.0.0.1:9000/v1/speech-to-text/realtime"
    assert t.stream_entry().location == "local"
    assert capabilities.for_api(cloud.api_url).name == "elevenlabs-api"


def parse(monkeypatch, transcription):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_the_elevenlabs_settings_default(monkeypatch):
    for given in (
        {"stream_engine": "elevenlabs-realtime"},
        {"elevenlabs_realtime_model": None, "elevenlabs_realtime_url": None},
    ):
        args = parse(monkeypatch, given)
        assert (args.elevenlabs_realtime_model, args.elevenlabs_realtime_url) == (
            el.DEFAULT_MODEL,
            el.DEFAULT_URL,
        )


@pytest.mark.parametrize(
    "key", ["elevenlabs_realtime_url", "elevenlabs_realtime_model"]
)
@pytest.mark.parametrize("value", [False, 0, ""])
def test_an_elevenlabs_setting_that_is_not_text_is_a_config_error(
    monkeypatch, capsys, key, value
):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "elevenlabs-realtime", key: value})
    assert f"transcription.{key} must be text" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    [
        "ws://example.com/v1/speech-to-text/realtime",
        "https://api.elevenlabs.io/v1/speech-to-text/realtime",
    ],
)
def test_an_elevenlabs_url_the_key_may_not_go_to_is_a_config_error(
    monkeypatch, capsys, url
):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {"stream_engine": "elevenlabs-realtime", "elevenlabs_realtime_url": url},
        )
    assert (
        "transcription.elevenlabs_realtime_url must be a wss:// URL"
        in capsys.readouterr().err
    )


@pytest.mark.parametrize("param", el.UNSUPPORTED)
def test_an_unsupported_url_parameter_is_a_config_error(monkeypatch, capsys, param):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {
                "streaming": True,
                "stream_engine": "elevenlabs-realtime",
                "elevenlabs_realtime_url": f"{el.DEFAULT_URL}?{param}=x",
            },
        )
    err = capsys.readouterr().err
    assert f"transcription.elevenlabs_realtime_url: {param} is not supported" in err


@pytest.mark.parametrize(
    "given",
    [
        {"streaming": False},
        {"streaming": True, "mode": "api", "api_url": "https://api.elevenlabs.io/v1/speech-to-text"},
    ],
)
def test_an_unsupported_url_parameter_is_ignored_without_the_stream(monkeypatch, given):
    args = parse(
        monkeypatch,
        {
            **given,
            "stream_engine": "elevenlabs-realtime",
            "elevenlabs_realtime_url": f"{el.DEFAULT_URL}?entity_redaction=all",
        },
    )
    assert args.stream_engine == "elevenlabs-realtime"


def test_the_elevenlabs_url_is_not_checked_for_another_engine(monkeypatch):
    args = parse(
        monkeypatch,
        {"stream_engine": "whisper", "elevenlabs_realtime_url": "ws://example.com/x"},
    )
    assert args.stream_engine == "whisper"


# --- the real client against a local server playing the API ---


@pytest.fixture
def local_api(api, monkeypatch):
    """A WebSocket server playing ElevenLabs: session_started, a partial
    transcript per chunk, "heard N samples" as the committed transcript
    after the commit."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        socket.send(
            json.dumps(
                {"message_type": "session_started", "session_id": "x", "config": {}}
            )
        )
        samples = 0
        for message in socket:
            event = json.loads(message)
            seen["messages"].append(event)
            samples += len(base64.b64decode(event["audio_base_64"])) // 2
            if event["commit"]:
                socket.send(json.dumps(committed(f"heard {samples} samples")))
            else:
                socket.send(json.dumps(partial(f"so far {samples}")))

    def process_request(connection, request):
        seen["key"] = request.headers.get("xi-api-key")
        seen["authorization"] = request.headers.get("Authorization")
        seen["path"] = request.path

    server = serve(handle, "localhost", 0, process_request=process_request)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.elevenlabs_realtime_url = (
        f"ws://localhost:{port}/v1/speech-to-text/realtime"
    )
    yield seen
    server.shutdown()


def test_a_dictation_through_a_real_websocket(api, local_api):
    session = t.ElevenLabsRealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " heard 3200 samples"
    assert local_api["key"] == KEY and local_api["authorization"] is None
    path = urllib.parse.urlsplit(local_api["path"])
    assert path.path == "/v1/speech-to-text/realtime"
    query = dict(urllib.parse.parse_qsl(path.query))
    assert (
        query["model_id"] == "scribe_v2_realtime" and query["commit_strategy"] == "vad"
    )
    assert local_api["messages"][-1] == el.commit()
    assert session.failure is None


def test_the_key_never_reaches_the_output(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    api.env.config.elevenlabs_realtime_url = (
        "ws://localhost:9/v1/speech-to-text/realtime"
    )
    t.transcribe_and_paste(LOUD, t.ElevenLabsRealtimeSession())
    out = capsys.readouterr()
    assert (
        "elevenlabs-realtime failed: could not connect to ws://localhost:9/v1/speech-to-text/realtime"
        in out.out
    )
    assert KEY not in out.out + out.err + repr(api.shown)
