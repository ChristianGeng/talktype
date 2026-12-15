"""A cloud stream engine out of credit: the local engine takes over (#153).

The fake ElevenLabs connection of test_elevenlabs_session stands in for the
service (the switch lives in `RealtimeSession`, which every cloud engine
shares; each engine's own error is tested in test_credit.py). No local model
loads: `transcribe_locally` and the loaders are replaced.
"""

import os

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_elevenlabs_session import api, committed  # noqa: E402,F401
from test_nemotron_pending import LOUD, QUIET  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_realtime_session import typed  # noqa: E402
from test_replacements_session import env, wait_for  # noqa: E402,F401

from talktype import realtime  # noqa: E402
import talktype.app as t  # noqa: E402

QUOTA = {"message_type": "quota_exceeded", "error": "Quota exceeded."}


@pytest.fixture
def local(api, monkeypatch):  # noqa: F811
    """No local engine loaded (final_engine api); Nemotron is installed."""
    config = api.env.config
    config.stream = True
    config.stream_engine = "elevenlabs-realtime"
    config.final_engine = "api"
    monkeypatch.setattr(t, "whisper_model", None)
    monkeypatch.setattr(t, "nemotron_engine", None)
    loaded = []
    monkeypatch.setattr(t, "load_nemotron", lambda: (loaded.append("nemotron"), setattr(t, "nemotron_engine", object())))
    monkeypatch.setattr(t, "load_whisper_late", lambda: (loaded.append("whisper"), setattr(t, "whisper_model", object())))
    monkeypatch.setattr(t.engines, "installed", lambda extra: True)
    heard = []
    api.heard = heard

    def transcribe_locally(audio, engine):
        heard.append(engine)
        return api.local_text

    api.local_text = "Written. And the rest."
    monkeypatch.setattr(t, "transcribe_locally", transcribe_locally)
    api_calls = []
    monkeypatch.setattr(
        t, "transcribe_api", lambda *a, **k: api_calls.append(a) or pytest.fail("the API was asked")
    )
    api.loaded = loaded
    api.api_calls = api_calls
    return api


def out_of_credit(api, text="Written."):
    session = t.ElevenLabsRealtimeSession()
    api.conn.push(committed(text))
    api.conn.push(QUOTA, None)
    wait_for(lambda: session.failure is not None)
    return session


def statuses(api):
    return [status for status, _ in api.shown]


def test_the_recording_is_transcribed_locally_and_the_rest_written(local, capsys):
    session = out_of_credit(local)
    t.transcribe_and_paste(LOUD, session)
    assert typed(local) == " Written. And the rest."
    assert local.heard == ["nemotron"]
    assert local.history.entries[-1][0] == "Written. And the rest."
    assert local.history.pending is None  # no retry for an account that refuses it
    assert local.beeps == []  # no error beep: it is no error
    assert "⚠️ CREDIT" in statuses(local) and "❌ STREAM FAILED" not in statuses(local)
    assert statuses(local)[-1] == "✅ DONE" or "✅ DONE" in statuses(local)
    out = capsys.readouterr().out
    assert "credit: elevenlabs-realtime has no credit left; local nemotron" in out
    assert local.api_calls == []


def test_the_local_engine_streams_from_now_on_and_the_retry_key_uses_it(local):
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.config.stream_engine == "nemotron"
    assert t.config.final_engine == "nemotron"
    assert not t.uses_api_after_stop()


def test_nemotron_loads_on_demand_without_a_local_model(local):
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert local.loaded == ["nemotron"]
    assert ("⚠️ CREDIT", "Loading nemotron...") in local.shown
    assert ("⚠️ CREDIT", "elevenlabs credit used up; now nemotron") in local.shown


def test_whisper_is_the_choice_without_the_nemotron_extra(local, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: False)
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert local.loaded == ["whisper"] and local.heard == ["whisper"]
    assert t.config.stream_engine == "whisper" and t.config.final_engine == "whisper"
    assert typed(local) == " Written. And the rest."


def test_a_loaded_engine_is_not_loaded_again(local, monkeypatch):
    monkeypatch.setattr(t, "nemotron_engine", object())
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert local.loaded == []
    assert ("⚠️ CREDIT", "Loading nemotron...") not in local.shown


def test_nemotron_that_fails_to_load_falls_back_to_whisper(local, monkeypatch):
    def broken():
        raise ImportError("onnxruntime_genai")

    monkeypatch.setattr(t, "load_nemotron", broken)
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert local.loaded == ["whisper"] and local.heard == ["whisper"]


def test_no_local_engine_keeps_the_recording_for_the_retry_key(local, monkeypatch, capsys):
    def broken():
        raise SystemExit("no model")

    monkeypatch.setattr(t, "load_nemotron", broken)
    monkeypatch.setattr(t, "load_whisper_late", broken)
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert local.history.pending is not None
    assert "❌ STREAM FAILED" in statuses(local)
    assert t.config.stream_engine == "elevenlabs-realtime"  # nothing switched
    assert "could not be loaded" in capsys.readouterr().out


def test_words_the_stream_wrote_are_not_written_twice(local):
    local.local_text = "Written."
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert typed(local) == " Written."
    assert local.history.entries[-1][0] == "Written."


def test_nothing_heard_at_all_says_no_speech(local):
    local.local_text = ""
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(QUOTA, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert typed(local) == ""
    assert "❌ NO SPEECH" in statuses(local)
    assert local.history.pending is None


def test_a_quiet_recording_is_not_sent_to_the_local_engine(local):
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(QUOTA, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(QUIET, session)
    assert local.heard == []
    assert t.config.stream_engine == "nemotron"  # the switch is for the rest of the run


def test_a_refused_handshake_with_402_switches_too(local):
    local.conn.refuse = realtime.RealtimeError("wss://x answered HTTP 402", quota=True)
    session = t.ElevenLabsRealtimeSession()
    t.transcribe_and_paste(LOUD, session)
    assert typed(local) == " Written. And the rest."
    assert local.beeps == []


def test_a_rate_limit_is_an_ordinary_failure(local, monkeypatch):
    monkeypatch.setattr(t, "transcribe_api", lambda *a, **k: "")  # the API answers nothing
    session = t.ElevenLabsRealtimeSession()
    local.conn.push({"message_type": "rate_limited", "error": "Too many requests."}, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert "❌ STREAM FAILED" in statuses(local) and "⚠️ CREDIT" not in statuses(local)
    assert local.heard == [] and t.config.stream_engine == "elevenlabs-realtime"
    assert local.history.pending is not None


def test_the_switch_can_be_turned_off(local, capsys):
    local.env.config.credit_fallback = False
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert "❌ STREAM FAILED" in statuses(local) and "⚠️ CREDIT" not in statuses(local)
    assert local.heard == [] and local.beeps == ["error"]
    assert local.history.pending is not None
    assert t.config.stream_engine == "elevenlabs-realtime"


def test_the_key_never_reaches_the_output_or_status(local, capsys):
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    shown = " ".join(f"{a} {b}" for a, b in local.shown)
    assert "sk-test-not-a-real-key" not in capsys.readouterr().out + shown


# --- the batch API (final_engine api after a local stream, the retry key)


def test_a_batch_quota_refusal_goes_to_the_local_engine(local, monkeypatch):
    local.env.config.stream = False
    local.env.config.api = None
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.elevenlabs.io/v1/speech-to-text")
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: t.config.final_engine == "api")

    def refuse(*args, **kwargs):
        raise t.CreditExhausted("API refused: quota")

    monkeypatch.setattr(t, "transcribe_api", refuse)
    monkeypatch.setattr(
        t.nemotron, "transcribe", lambda engine, audio, language=None: "Written. And the rest."
    )
    audio = np.full(t.SAMPLE_RATE * 2, 0.05, np.float32)
    result = t.transcribe(audio)
    assert result.text == "Written. And the rest."
    assert t.config.final_engine == "nemotron"


def test_a_batch_quota_refusal_with_the_switch_off_raises(local, monkeypatch):
    local.env.config.credit_fallback = False
    local.env.config.stream = False
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)

    def refuse(*args, **kwargs):
        raise t.CreditExhausted("API refused: quota")

    monkeypatch.setattr(t, "transcribe_api", refuse)
    with pytest.raises(t.CreditExhausted):
        t.transcribe(np.full(t.SAMPLE_RATE * 2, 0.05, np.float32))
