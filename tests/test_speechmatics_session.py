"""SpeechmaticsRealtimeSession: Speechmatics real-time while you speak (#201).

The fake connection of test_realtime_session stands in for the WebSocket,
answering StartRecognition with RecognitionStarted and EndOfStream with
EndOfTranscript; the last tests run the real client against a local
server playing the API. What the session shares with RealtimeSession and
DeepgramRealtimeSession (the deadline after the stop, a stalled network,
the key read late, the Emacs tail's queue) is tested there.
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

from talktype import apikey, capabilities, engines, numerals, realtime, usage  # noqa: E402
from talktype import speechmatics as sm  # noqa: E402
import talktype.app as t  # noqa: E402

STARTED = {"message": "RecognitionStarted", "id": "x"}
EOT = {"message": "EndOfTranscript"}
EOU = {"message": "EndOfUtterance", "metadata": {}}


def partial(text):
    return {
        "message": "AddPartialTranscript",
        "metadata": {"transcript": text},
        "results": [],
    }


def final(text):
    return {"message": "AddTranscript", "metadata": {"transcript": text}, "results": []}


def error(kind, reason):
    return {"message": "Error", "type": kind, "reason": reason}


class SpeechmaticsConnection(FakeConnection):
    """Speechmatics: StartRecognition is answered by `at_start`, EndOfStream
    by `at_commit`; audio goes as bytes."""

    def __init__(self, at_commit=(EOT,), at_start=(STARTED,)):
        super().__init__(at_commit)
        self.at_start = list(at_start)

    def send(self, event):
        self.sent.append(event)
        if isinstance(event, dict) and event.get("message") == "StartRecognition":
            self.push(*self.at_start)
        if isinstance(event, dict) and event.get("message") == "EndOfStream":
            self.push(*self.at_commit)

    def audio(self):
        pcm = b"".join(e for e in self.sent if isinstance(e, bytes))
        return np.frombuffer(pcm, "<i2")

    def messages(self, name):
        return [
            e for e in self.sent if isinstance(e, dict) and e.get("message") == name
        ]


@pytest.fixture
def api(realtime_api, monkeypatch):  # noqa: F811
    config = realtime_api.env.config
    config.stream_engine = "speechmatics-realtime"
    config.speechmatics_realtime_url = sm.DEFAULT_URL
    config.speechmatics_realtime_model = sm.DEFAULT_MODEL
    config.speechmatics_max_delay = sm.DEFAULT_MAX_DELAY
    config.language = "de"
    config.stream_tail = False
    conn = SpeechmaticsConnection()
    conn.refuse = None
    realtime_api.conn = conn
    opened = realtime_api.opened

    def connect(url, key, timeout=10, scheme="Bearer", header=None, in_url=False):
        opened.append((url, key, scheme, header, in_url))
        if isinstance(conn.refuse, Exception):
            raise conn.refuse
        return conn

    monkeypatch.setattr(t.realtime, "connect", connect)
    monkeypatch.setattr(t, "SPEECHMATICS_SETUP_S", 0.5)
    monkeypatch.setattr(t, "SPEECHMATICS_FINAL_GRACE_S", 0.2)
    monkeypatch.setattr(t, "SPEECHMATICS_COVERED_GRACE_S", 0.05)
    return realtime_api


def test_finals_are_written_while_you_speak(api):
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    api.conn.push(partial("Das ist"), final("Das ist der "))
    wait_for(lambda: typed(api) == " Das ist der")  # before the stop
    api.conn.at_commit = [final("Test. "), EOT]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Das ist der Test."
    assert api.history.entries == [("Das ist der Test.", "Das ist der Test.")]
    assert api.history.pending is None  # EndOfTranscript answered: nothing to retry
    assert api.beeps == [] and api.conn.closed and session.failure is None


def test_partials_are_never_typed(api):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(partial("Maybe"), partial("Maybe this"))
    assert session.finish() == ""
    assert typed(api) == ""


def test_start_recognition_goes_first_and_the_key_as_bearer(api):
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    session.finish()
    assert api.opened == [(sm.DEFAULT_URL, KEY, "Bearer", None, False)]
    first = api.conn.sent[0]
    assert first == sm.start_recognition(
        "enhanced", "de", [], True, sm.DEFAULT_MAX_DELAY
    )
    assert api.conn.sent[-1] == sm.end_of_stream(1)


def test_audio_waits_for_recognition_started(api):
    api.conn.at_start = []  # no answer yet
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    wait_for(lambda: api.conn.messages("StartRecognition"))
    assert not any(isinstance(e, bytes) for e in api.conn.sent)
    api.conn.push({"message": "Info", "type": "recognition_quality"}, STARTED)
    wait_for(lambda: any(isinstance(e, bytes) for e in api.conn.sent))
    session.finish()
    assert session.failure is None
    assert "setup answered" in session._times


def test_no_recognition_started_is_a_failure(api):
    api.conn.at_start = []
    session = t.SpeechmaticsRealtimeSession()
    wait_for(lambda: session.failure is not None)
    session.finish()
    assert session.failure == "no RecognitionStarted from the server within 0.5 s"
    assert not any(isinstance(e, bytes) for e in api.conn.sent)


def test_an_error_before_recognition_started_ends_the_stream(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.at_start = [error("not_authorised", "Bad key"), None]
    session = t.SpeechmaticsRealtimeSession()
    wait_for(lambda: session.failure is not None)
    session.finish()
    assert session.failure == "Bad key (not_authorised)"
    assert forgotten


def test_the_settings_come_from_the_config(api):
    config = api.env.config
    config.speechmatics_realtime_model = "standard"
    config.speechmatics_max_delay = 2.5
    config.language = "en-GB"
    config.verbatim = False
    config.api_vocabulary, config.vocabulary = True, ["TalkType", "a b c d e f g"]
    t.SpeechmaticsRealtimeSession().finish()
    settings = api.conn.sent[0]["transcription_config"]
    assert settings["model"] == "standard" and settings["language"] == "en"
    assert settings["max_delay"] == 2.5
    assert settings["additional_vocab"] == [{"content": "TalkType"}]
    assert settings["transcript_filtering_config"] == {"remove_disfluencies": True}


def test_no_vocabulary_without_api_vocabulary(api):
    api.env.config.vocabulary = ["TalkType"]
    t.SpeechmaticsRealtimeSession().finish()
    assert "additional_vocab" not in api.conn.sent[0]["transcription_config"]


def test_without_a_language_melia_runs(api):
    api.env.config.language = None
    t.SpeechmaticsRealtimeSession().finish()
    assert api.conn.sent[0]["transcription_config"] == {
        "model": "melia-1",
        "language": "multi",
        "enable_partials": True,
    }


def test_melia_gets_multi_and_no_language_is_needed(api):
    api.env.config.speechmatics_realtime_model = "melia-1"
    api.env.config.language = None
    t.SpeechmaticsRealtimeSession().finish()
    assert api.conn.sent[0]["transcription_config"] == {
        "model": "melia-1",
        "language": "multi",
        "enable_partials": True,
    }


def test_the_recording_goes_out_whole_at_16_khz_with_counted_messages(api):
    session = t.SpeechmaticsRealtimeSession()
    for _ in range(3):
        add_audio(0.6)  # 1.8 s: two messages if sent at once
    session.finish()
    assert len(api.conn.audio()) == int(1.8 * 16000)
    audio = [e for e in api.conn.sent if isinstance(e, bytes)]
    assert all(0 < len(e) <= sm.AUDIO_BYTES for e in audio)
    assert api.conn.messages("EndOfStream") == [sm.end_of_stream(len(audio))]
    assert session.seconds_sent == pytest.approx(1.8)


def test_the_replacements_apply(api):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.at_commit = [final("Install onyx now. "), EOT]
    assert session.finish() == "Install onnx now."


def test_end_of_utterance_releases_a_held_number(api, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(final("Send twenty "))
    time.sleep(0.2)
    assert typed(api) == " Send"  # "twenty" may become "twenty two"
    api.conn.push(EOU)
    wait_for(lambda: typed(api) == " Send 20")
    session.finish()


def test_no_answer_after_the_stop_keeps_the_recording(api, monkeypatch):
    # The deadline after the stop still bounds the wait, whatever the graces.
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.2)
    monkeypatch.setattr(t, "SPEECHMATICS_FINAL_GRACE_S", 5)
    monkeypatch.setattr(t, "SPEECHMATICS_COVERED_GRACE_S", 5)
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(final("Half. "))
    api.conn.at_commit = []
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.2 s after the stop"
    assert typed(api) == " Half."
    assert api.history.pending is not None  # for the retry key
    assert api.beeps == ["error"]


def timed(text, end):
    event = final(text)
    event["metadata"].update(start_time=0.0, end_time=end)
    return event


def test_no_end_of_transcript_after_finals_ends_by_the_grace(api, monkeypatch, capsys):
    # 1 in 7 live runs: the finals arrived, EndOfTranscript never did.
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 5)
    session = t.SpeechmaticsRealtimeSession()
    add_audio(0.5)
    api.conn.push(timed("Das ist ", 0.1))
    wait_for(lambda: typed(api) == " Das ist")
    api.conn.at_commit = [timed("gut. ", 0.2)]  # short of the 0.5 s sent
    started = time.monotonic()
    t.transcribe_and_paste(LOUD, session)
    took = time.monotonic() - started
    assert typed(api) == " Das ist gut."
    assert session.failure is None and api.beeps == []
    assert session.uncertain_end and api.history.pending is not None  # for the retry key
    assert took < 2  # the grace (0.2 s in tests), not REALTIME_FINISH_S
    out = capsys.readouterr().out
    assert "no EndOfTranscript 0.2 s after the last final; ended with 2 finals" in out
    assert "gut" not in out.split("ended with")[0].split("no EndOfTranscript")[-1]


def test_a_final_reaching_the_audios_end_ends_by_the_short_grace(api, capsys):
    session = t.SpeechmaticsRealtimeSession()
    add_audio(0.5)
    api.conn.at_commit = [timed("Fertig. ", 0.45)]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Fertig."
    assert session.failure is None and session.uncertain_end
    assert "0.05 s after the last final, which reaches the audio's end" in capsys.readouterr().out


def test_without_any_final_the_deadline_still_fails(api, monkeypatch):
    monkeypatch.setattr(t, "REALTIME_FINISH_S", 0.6)
    session = t.SpeechmaticsRealtimeSession()
    add_audio(0.5)
    api.conn.push(partial("Hallo"))
    api.conn.at_commit = []
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "no transcript within 0.6 s after the stop"
    assert api.history.pending is not None and api.beeps == ["error"]


def test_an_error_ends_the_stream_and_says_so(api, capsys):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(final("Written. "))
    api.conn.push(error("quota_exceeded", "Quota exceeded"), None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert session.failure == "Quota exceeded (quota_exceeded)"
    assert typed(api) == " Written."
    assert api.history.pending is not None
    assert (
        "speechmatics-realtime failed: Quota exceeded (quota_exceeded)"
        in capsys.readouterr().out
    )


def test_a_refused_handshake_reads_the_key_again_next_time(api, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    api.conn.refuse = realtime.RealtimeError(
        f"{sm.DEFAULT_URL} answered HTTP 401", refused=True
    )
    session = t.SpeechmaticsRealtimeSession()
    session.finish()
    assert forgotten == [True] and "HTTP 401" in session.failure


def test_a_warning_is_logged_without_its_reason(api, capsys):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(
        {
            "message": "Warning",
            "type": "duration_limit_exceeded",
            "reason": "Hallo Welt",
        }
    )
    api.conn.push(final("Weiter. "))
    wait_for(lambda: typed(api) == " Weiter.")
    session.finish()
    out = capsys.readouterr().out
    assert "speechmatics warning: duration_limit_exceeded" in out
    assert "Hallo Welt" not in out and session.failure is None


def test_failing_before_any_word_with_final_engine_api_asks_the_api(
    api, monkeypatch, capsys
):
    api.env.config.final_engine = "api"
    api.conn.refuse = realtime.RealtimeError(
        f"could not connect to {sm.DEFAULT_URL}: OSError"
    )
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind="final": "hello there")
    t.transcribe_and_paste(LOUD, t.SpeechmaticsRealtimeSession())
    assert typed(api) == " hello there"
    assert (
        "speechmatics-realtime wrote nothing; asking the API" in capsys.readouterr().out
    )


def test_the_key_never_goes_over_plain_ws_to_another_host(api):
    api.env.config.speechmatics_realtime_url = "ws://example.com/v2"
    session = t.SpeechmaticsRealtimeSession()
    session.finish()
    assert api.opened == []
    assert (
        session.failure
        == "refusing to send the API key to ws://example.com/v2; use wss"
    )


def test_a_server_closing_after_end_of_transcript_is_no_failure(api):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.at_commit = [final("All. "), EOT, None]
    t.transcribe_and_paste(LOUD, session)
    assert session.failure is None
    assert api.history.pending is None and api.beeps == []


def test_a_server_closing_before_end_of_transcript_is_a_failure(api):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(final("Half. "), None)
    wait_for(lambda: session.failure is not None)
    assert session.failure == "the server closed the connection"
    session.finish()


def test_the_timing_line_names_the_engine(api, capsys):
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    session.finish()
    out = capsys.readouterr().out
    assert "timing speechmatics-realtime: key " in out and "setup answered" in out


# --- typing partial words ahead (#186) and the Emacs tail ---


def test_type_interim_types_agreed_partial_words(api):
    api.env.config.type_interim = True
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    api.conn.push(partial("Ich"))
    wait_for(lambda: session._transcript.type_interim)  # the route is decided
    api.conn.push(partial("Ich glaube"), partial("Ich glaube da"))
    wait_for(lambda: typed(api) == " Ich glaube")  # before any final
    api.conn.push(final("Ich glaube da "), partial("kann"))
    wait_for(lambda: typed(api) == " Ich glaube da")
    api.conn.at_commit = [final("kann auch. "), EOT]
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " Ich glaube da kann auch."
    assert not session.uncertain_end and session.failure is None


def test_a_contradicting_final_keeps_the_recording(api):
    api.env.config.type_interim = True
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    api.conn.push(partial("modules"))
    wait_for(lambda: session._transcript.type_interim)
    api.conn.push(partial("modules in"), partial("modules in it"))
    wait_for(lambda: typed(api) == " modules in")
    api.conn.at_commit = [final("modules is it. "), EOT]
    t.transcribe_and_paste(LOUD, session)
    assert session.uncertain_end
    assert api.history.pending is not None  # kept for the retry key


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


def test_partials_show_as_the_tail_until_final(api, emacs):
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(partial("The quick"))
    wait_for(lambda: emacs == [("", " The quick")])
    api.conn.push(partial("The quick brown fox"))
    wait_for(lambda: emacs[-1] == ("", " The quick brown fox"))
    api.conn.push(final("The quick brown fox. "))
    wait_for(lambda: "".join(c[0] for c in emacs) == " The quick brown fox.")
    assert emacs[-1] == (" The quick brown fox.", "")  # the text removes the tail
    session.finish()


def test_type_interim_in_emacs_keeps_the_tail(api, emacs):
    api.env.config.type_interim = True
    session = t.SpeechmaticsRealtimeSession()
    api.conn.push(partial("Hallo"), partial("Hallo Welt"), partial("Hallo Welt da"))
    wait_for(lambda: emacs and emacs[-1] == ("", " Hallo Welt da"))
    session.finish()
    assert "".join(c[0] for c in emacs) == ""  # nothing typed from partials


# --- the batch API, for retry with final_engine api ---


class Answer:
    def __init__(self, status=201, body=None):
        self.status_code = status
        self.text = json.dumps(
            body
            if body is not None
            else {"id": "job1", "status": "done", "txt": "Hello there.\n"}
        )


@pytest.fixture
def rest(monkeypatch):
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            api=None,
            api_url=sm.BATCH_URL,
            api_model=None,
            language="de",
            api_vocabulary=False,
            vocabulary=[],
        ),
        raising=False,
    )
    monkeypatch.setenv("TT_SPEECHMATICS_KEY", KEY)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_SPEECHMATICS_KEY"))
    recorded = []
    monkeypatch.setattr(
        t,
        "record_usage",
        lambda kind, entry, seconds: recorded.append((kind, entry.name)),
    )
    sent = argparse.Namespace(
        calls=[], deleted=[], answer=Answer(), usage=recorded, delete_error=None
    )

    def headers_of(auth):
        request = argparse.Namespace(headers={})
        if auth is not None:
            auth(request)
        return request.headers

    def post(url, files=None, data=None, auth=None, timeout=None, **kw):
        sent.calls.append((url, files, data, headers_of(auth), kw))
        return sent.answer

    def delete(url, auth=None, timeout=None, **kw):
        if sent.delete_error:
            raise sent.delete_error
        sent.deleted.append((url, headers_of(auth), kw))
        return Answer(200, {})

    monkeypatch.setattr(t.requests, "post", post)
    monkeypatch.setattr(t.requests, "delete", delete)
    return sent


def test_retry_sends_the_wav_and_the_config_and_waits_for_the_text(rest):
    assert t.transcribe_api(io.BytesIO(b"RIFF....WAVE"), kind="retry") == "Hello there."
    [(url, files, data, headers, extra)] = rest.calls
    assert url == sm.batch_url(sm.BATCH_URL)
    assert files["data_file"][0] == "audio.wav" and files["data_file"][2] == "audio/wav"
    assert json.loads(data["config"]) == {
        "type": "transcription",
        "transcription_config": {"model": "enhanced", "language": "de"},
    }
    assert headers == {"Authorization": f"Bearer {KEY}"}
    assert extra == {"allow_redirects": False}
    assert rest.usage == [("retry", "speechmatics-api")]


def test_the_job_is_deleted_once_its_text_is_in(rest):
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.deleted == [
        (
            f"{sm.BATCH_URL}/job1",
            {"Authorization": f"Bearer {KEY}"},
            {"allow_redirects": False},
        )
    ]


def test_a_job_not_deleted_costs_no_text(rest, capsys):
    import requests

    rest.delete_error = requests.ConnectionError(f"https://x/?key={KEY}")
    assert t.transcribe_api(io.BytesIO(b"RIFF")) == "Hello there."
    out = capsys.readouterr().out
    assert "the job was not deleted: ConnectionError" in out and KEY not in out


def test_retry_sends_the_model_and_vocabulary(rest):
    t.config.api_model, t.config.api_vocabulary, t.config.vocabulary = (
        "standard",
        True,
        ["ONNX"],
    )
    t.transcribe_api(io.BytesIO(b"RIFF"))
    settings = json.loads(rest.calls[0][2]["config"])["transcription_config"]
    assert settings == {
        "model": "standard",
        "language": "de",
        "additional_vocab": [{"content": "ONNX"}],
    }


def test_retry_without_a_language_detects_it(rest):
    t.config.language = None
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert (
        json.loads(rest.calls[0][2]["config"])["transcription_config"]["language"]
        == "auto"
    )


def test_a_refused_key_is_read_again(rest, monkeypatch):
    forgotten = []
    monkeypatch.setattr(t.api_key, "forget", lambda: forgotten.append(True))
    rest.answer = Answer(401, {"code": 401, "error": "Permission Denied"})
    with pytest.raises(
        RuntimeError, match="API refused the key \\(HTTP 401\\)"
    ) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert forgotten == [True] and KEY not in str(error.value)
    assert rest.usage == [] and rest.deleted == []


def test_a_refusal_is_named_without_the_key(rest):
    rest.answer = Answer(
        400, {"code": 400, "error": "Job rejected", "detail": f"bad {KEY}"}
    )
    with pytest.raises(RuntimeError) as error:
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert str(error.value) == (
        f"API at {sm.BATCH_URL} answered HTTP 400: Job rejected: bad [redacted]"
    )


def test_a_redirect_is_not_followed_and_is_an_error(rest):
    rest.answer = Answer(302, body={})
    with pytest.raises(RuntimeError, match="answered HTTP 302"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


@pytest.mark.parametrize("status", ["created", "rejected"])
def test_a_job_without_text_is_an_error_and_deleted(rest, status):
    rest.answer = Answer(body={"id": "a", "status": status})
    with pytest.raises(RuntimeError, match="the job was"):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert [url for url, _, _ in rest.deleted] == [f"{sm.BATCH_URL}/a"]


def test_speechmatics_needs_a_key(rest, monkeypatch):
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    with pytest.raises(RuntimeError, match="Speechmatics needs an API key"):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_key_never_goes_over_plain_http(rest):
    t.config.api_url = "http://eu1.asr.api.speechmatics.com/v2/jobs"
    with pytest.raises(
        RuntimeError, match="refusing to send the API key over plain http"
    ):
        t.transcribe_api(io.BytesIO(b"RIFF"))
    assert rest.calls == []


def test_the_vocabulary_lines_for_speechmatics(monkeypatch):
    monkeypatch.setattr(t, "config", argparse.Namespace(api_model=None), raising=False)
    line = t.speechmatics_vocabulary_line
    assert (
        line("API vocabulary", ["A", "B"], None)
        == "API vocabulary: 2 terms as additional_vocab"
    )
    assert line("X", ["A", "a b c d e f g"], "enhanced") == (
        "X: 1 terms as additional_vocab; the other 1 don't fit"
    )
    assert line("X", [], None) == "X: none sent, text.vocabulary is empty"
    assert (
        line("X", ["a b c d e f g"], None)
        == "X: none sent, no term has at most 6 words"
    )
    assert (
        line("X", ["A"], "melia-1")
        == "X: none sent, melia-1 takes no custom dictionary"
    )
    assert (
        t.api_vocabulary_line(sm.BATCH_URL, ["A"])
        == "API vocabulary: 1 terms as additional_vocab"
    )


# --- start-up ---


@pytest.fixture
def cloud(monkeypatch):
    """The api/speechmatics-live profile with only the realtime extra installed."""
    settings = {
        "api": None,
        "stream": True,
        "stream_engine": "speechmatics-realtime",
        "final_engine": "api",
        "api_url": sm.BATCH_URL,
        "api_model": "enhanced",
        "api_key_env": None,
        "api_key_command": "gopass show -o some/key",
        "api_vocabulary": False,
        "language": "de",
        "speechmatics_realtime_model": sm.DEFAULT_MODEL,
        "speechmatics_realtime_url": sm.DEFAULT_URL,
        "speechmatics_max_delay": sm.DEFAULT_MAX_DELAY,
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


def test_the_speechmatics_live_profile_loads_no_local_model(cloud, monkeypatch, capsys):
    monkeypatch.setattr(t, "whisper_model", None)
    loaded = []
    monkeypatch.setattr(t, "load_stream_model", lambda: loaded.append("parakeet"))
    monkeypatch.setattr(t, "load_nemotron", lambda: loaded.append("nemotron"))
    t.print_banner(t.resolve_engines())
    t.load_whisper_model()  # importing faster_whisper would fail
    assert (cloud.stream_engine, cloud.final_engine) == ("speechmatics-realtime", "api")
    assert t.whisper_model is None and loaded == []
    out = capsys.readouterr().out
    assert "No local model: speechmatics-realtime streams, the API retries" in out
    assert (
        "Streaming: types while you speak (speechmatics-realtime, enhanced "
        "at wss://eu.rt.speechmatics.com/v2, max_delay 1 s)" in out
    )
    assert (
        "Retry and recordings the stream wrote nothing for: API enhanced "
        "(https://eu1.asr.api.speechmatics.com/v2/jobs)" in out
    )
    assert "Warning" not in out


def test_the_banner_names_the_vocabulary_sent_as_additional_vocab(cloud, capsys):
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX", "LiveKit"]
    t.print_banner()
    out = capsys.readouterr().out
    assert "Realtime vocabulary: 2 terms as additional_vocab" in out
    assert "API vocabulary: 2 terms as additional_vocab" in out


def test_the_banner_without_a_language(cloud, capsys):
    cloud.language = None
    cloud.api_vocabulary, cloud.vocabulary = True, ["ONNX"]
    t.print_banner()
    out = capsys.readouterr().out
    assert (
        "(speechmatics-realtime, melia-1 (not enhanced: no language set) at "
        "wss://eu.rt.speechmatics.com/v2, multilingual, no max_delay)" in out
    )
    assert "Realtime vocabulary: none sent, melia-1 takes no custom dictionary" in out


def test_the_banner_for_melia(cloud, capsys):
    cloud.speechmatics_realtime_model = "melia-1"
    t.print_banner()
    assert (
        "(speechmatics-realtime, melia-1 at wss://eu.rt.speechmatics.com/v2, multilingual, no max_delay)"
        in (capsys.readouterr().out)
    )


def test_the_recording_starts_a_speechmatics_session(cloud, monkeypatch):
    made = []
    monkeypatch.setattr(
        t, "SpeechmaticsRealtimeSession", lambda: made.append("sm") or "session"
    )
    monkeypatch.setattr(
        t.sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None)
    )
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    for name in ("beep_start", "set_terminal_title", "show_status"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    cloud.silence_stop_s = cloud.max_s = 0
    t.start_recording()
    assert made == ["sm"] and t.session == "session"


def test_without_a_key_it_falls_back_at_start(cloud, monkeypatch):
    cloud.api_key_command = None
    stub = types.ModuleType("faster_whisper")
    stub.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", stub)
    warning = t.resolve_engines()
    assert cloud.stream_engine == "whisper"
    assert "stream_engine speechmatics-realtime needs an API key" in warning


def test_the_stream_usage_is_priced_as_speechmatics(cloud):
    entry = t.stream_entry()
    assert entry.name == "speechmatics-realtime" and entry.location == "cloud"
    assert (
        capabilities.cost_per_min(entry, {"transcription": {"language": "de"}}) == 0.0133
    )
    cloud.speechmatics_realtime_url = "ws://127.0.0.1:9000/v2"
    assert t.stream_entry().location == "local"
    assert capabilities.for_api(cloud.api_url).name == "speechmatics-api"


def parse(monkeypatch, transcription):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_the_speechmatics_settings_default(monkeypatch):
    for given in (
        {"stream_engine": "speechmatics-realtime"},
        {"speechmatics_realtime_model": None, "speechmatics_realtime_url": None},
    ):
        args = parse(monkeypatch, given)
        assert (
            args.speechmatics_realtime_model,
            args.speechmatics_realtime_url,
            args.speechmatics_max_delay,
        ) == (sm.DEFAULT_MODEL, sm.DEFAULT_URL, sm.DEFAULT_MAX_DELAY)


@pytest.mark.parametrize(
    "key", ["speechmatics_realtime_url", "speechmatics_realtime_model"]
)
@pytest.mark.parametrize("value", [False, 0, ""])
def test_a_speechmatics_setting_that_is_not_text_is_a_config_error(
    monkeypatch, capsys, key, value
):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"stream_engine": "speechmatics-realtime", key: value})
    assert f"transcription.{key} must be text" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url", ["ws://example.com/v2", "https://eu.rt.speechmatics.com/v2"]
)
def test_a_speechmatics_url_the_key_may_not_go_to_is_a_config_error(
    monkeypatch, capsys, url
):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {
                "stream_engine": "speechmatics-realtime",
                "speechmatics_realtime_url": url,
            },
        )
    assert (
        "transcription.speechmatics_realtime_url must be a wss:// URL"
        in capsys.readouterr().err
    )


STREAMING = {"streaming": True, "stream_engine": "speechmatics-realtime"}


def test_streaming_without_a_language_starts(monkeypatch):
    # A language override `auto` erases a profile's language (#205 review):
    # TalkType starts and runs melia-1, which detects it.
    args = parse(monkeypatch, STREAMING)
    assert args.stream_engine == "speechmatics-realtime" and args.language is None


@pytest.mark.parametrize(
    "given",
    [
        {"language": "de"},
        {"speechmatics_realtime_model": "melia-1"},
        {"streaming": False},
        {"mode": "api", "api_url": sm.BATCH_URL},
    ],
)
def test_a_language_or_melia_or_no_stream_starts(monkeypatch, given):
    args = parse(monkeypatch, {**STREAMING, **given})
    assert args.stream_engine == "speechmatics-realtime"


@pytest.mark.parametrize("delay", [0.5, 5, None, True])
def test_a_max_delay_out_of_range_is_a_config_error(monkeypatch, capsys, delay):
    with pytest.raises(SystemExit):
        parse(
            monkeypatch,
            {**STREAMING, "language": "de", "speechmatics_max_delay": delay},
        )
    assert (
        "transcription.speechmatics_max_delay must be 0.7 to 4 seconds"
        in capsys.readouterr().err
    )


def test_the_speechmatics_url_is_not_checked_for_another_engine(monkeypatch):
    args = parse(
        monkeypatch,
        {"stream_engine": "whisper", "speechmatics_realtime_url": "ws://example.com/x"},
    )
    assert args.stream_engine == "whisper"


# --- the real client against a local server playing the API ---


@pytest.fixture
def local_api(api, monkeypatch):
    """A WebSocket server playing Speechmatics: RecognitionStarted after
    StartRecognition, AudioAdded and a partial per audio message, and after
    EndOfStream a final "heard N samples" and EndOfTranscript."""
    pytest.importorskip("websockets")
    from websockets.sync.server import serve

    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    seen = {"messages": []}

    def handle(socket):
        samples, seq = 0, 0
        for message in socket:
            if isinstance(message, bytes):
                seq += 1
                samples += len(message) // 2
                socket.send(json.dumps({"message": "AudioAdded", "seq_no": seq}))
                socket.send(json.dumps(partial(f"so far {samples}")))
                continue
            event = json.loads(message)
            seen["messages"].append(event)
            if event["message"] == "StartRecognition":
                socket.send(json.dumps(STARTED))
            elif event["message"] == "EndOfStream":
                seen["seq"] = seq
                socket.send(json.dumps(final(f"heard {samples} samples ")))
                socket.send(json.dumps(EOT))

    def process_request(connection, request):
        seen["authorization"] = request.headers.get("Authorization")
        seen["path"] = request.path

    server = serve(handle, "localhost", 0, process_request=process_request)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    api.env.config.speechmatics_realtime_url = f"ws://localhost:{port}/v2"
    yield seen
    server.shutdown()


def test_a_dictation_through_a_real_websocket(api, local_api):
    session = t.SpeechmaticsRealtimeSession()
    add_audio(0.1)
    add_audio(0.1)
    t.transcribe_and_paste(LOUD, session)
    assert typed(api) == " heard 3200 samples"
    assert local_api["authorization"] == f"Bearer {KEY}"
    assert local_api["path"] == "/v2"  # the key is never in the URL
    assert local_api["messages"][0]["message"] == "StartRecognition"
    assert local_api["messages"][-1] == sm.end_of_stream(local_api["seq"])
    assert session.failure is None
    assert session._transcript.acked == local_api["seq"]


def test_the_key_never_reaches_the_output_or_the_usage_file(api, capsys, monkeypatch):
    pytest.importorskip("websockets")
    monkeypatch.setattr(t.realtime, "connect", REAL_CONNECT)
    api.env.config.speechmatics_realtime_url = "ws://localhost:9/v2"
    t.transcribe_and_paste(LOUD, t.SpeechmaticsRealtimeSession())
    out = capsys.readouterr()
    assert (
        "speechmatics-realtime failed: could not connect to ws://localhost:9/v2"
        in out.out
    )
    assert KEY not in out.out + out.err + repr(api.shown)
    path = usage.usage_file()
    assert not path.exists() or KEY not in path.read_text()


def test_a_server_error_quoting_the_key_never_shows_it(api, capsys):
    session = t.SpeechmaticsRealtimeSession()
    add_audio()
    wait_for(lambda: any(isinstance(e, bytes) for e in api.conn.sent))
    api.conn.push(error("invalid_config", f"bad request with {KEY}"), None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert KEY not in out.out + out.err + repr(api.shown) + session.failure
    path = usage.usage_file()
    assert (
        path.exists() and KEY not in path.read_text()
    )  # the seconds sent were recorded


def test_an_error_before_recognition_started_never_shows_the_key(api, capsys):
    api.conn.at_start = [error("invalid_config", f"bad config {KEY}"), None]
    session = t.SpeechmaticsRealtimeSession()
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    out = capsys.readouterr()
    assert "[redacted]" in session.failure
    assert KEY not in out.out + out.err + repr(api.shown) + session.failure


def test_the_local_retry_gives_whisper_no_multi(api, monkeypatch):
    # Devin review on #205: `language: multi` (Speechmatics' and Deepgram's
    # detection) reached faster-whisper, which refuses it.
    seen = []

    class Whisper:
        def transcribe(self, audio, **kw):
            seen.append(kw["language"])
            return [types.SimpleNamespace(text="hallo")], None

    monkeypatch.setattr(t, "whisper_model", Whisper())
    monkeypatch.setattr(t, "history", None)
    for name, value in (("api", None), ("final_engine", "whisper"), ("stream", False)):
        setattr(api.env.config, name, value)
    api.env.config.language = "multi"
    assert t.transcribe(LOUD).text == "hallo"
    assert seen == [None]  # detection


def test_the_batch_retry_with_multi_sends_auto(rest):
    t.config.language = "multi"
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert json.loads(rest.calls[0][2]["config"])["transcription_config"]["language"] == "auto"
