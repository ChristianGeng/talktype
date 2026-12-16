"""A cloud stream engine out of credit: the local engine takes over (#153).

The fake ElevenLabs connection of test_elevenlabs_session stands in for the
service (the switch lives in `RealtimeSession`, which every cloud engine
shares; each engine's own error is tested in test_credit.py). No local model
loads: `transcribe_locally` and the loaders are replaced.
"""

import os
import sys

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_elevenlabs_session import api, committed, parse  # noqa: E402,F401
from test_realtime_session import KEY  # noqa: E402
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
    monkeypatch.setattr(t, "credit_local", None)
    monkeypatch.setattr(t, "credit_blocked", None, raising=False)
    # final_engine api is ElevenLabs' batch API, the account that runs out.
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.elevenlabs.io/v1/speech-to-text")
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
    assert ("⚠️ CREDIT", "elevenlabs: Quota exceeded; now nemotron") in local.shown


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


def test_nothing_heard_locally_keeps_the_recording_for_the_retry_key(local):
    # Devin Review on #237: an empty fallback deleted the retry audio.
    local.local_text = ""
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(QUOTA, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert typed(local) == ""
    assert "❌ STREAM FAILED" in statuses(local) and "❌ NO SPEECH" not in statuses(local)
    assert local.history.pending is not None
    assert t.config.stream_engine == "nemotron"  # the switch stays


def test_nothing_heard_locally_after_partial_text_keeps_the_recording(local):
    local.local_text = ""
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert "❌ STREAM FAILED" in statuses(local)
    assert local.history.pending is not None
    assert local.history.entries[-1][0] == "Written."  # the partial text is kept too


def test_a_whisper_hallucination_keeps_the_recording(local, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: False)
    local.local_text = "Thank you."
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(QUOTA, None)
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    assert typed(local) == ""
    assert local.history.pending is not None


def test_a_number_the_stream_wrote_as_digits_is_not_written_again(local):
    # Devin Review on #237: "22" against "twenty two" was cut by position.
    local.local_text = "I need twenty two for tomorrow"
    t.transcribe_and_paste(LOUD, out_of_credit(local, "I need 22"))
    assert "tomorrow" not in typed(local) and "two" not in typed(local)
    assert "❌ STREAM FAILED" in statuses(local)
    assert local.history.pending is not None


def test_a_phrase_stitched_from_other_sentences_keeps_the_recording(local):
    # Devin Review on #237: "I need to go" is not found across three sentences.
    local.local_text = "Need to go now. I need some time to think. Please go home."
    t.transcribe_and_paste(LOUD, out_of_credit(local, "I need to go"))
    assert "home" not in typed(local)
    assert "❌ STREAM FAILED" in statuses(local)
    assert local.history.pending is not None


@pytest.mark.parametrize("error", [MemoryError, RuntimeError])
def test_an_error_in_the_alignment_keeps_the_recording(local, monkeypatch, error):
    # Devin Review on #237: a MemoryError there cleared the retry audio.
    def broken(typed, transcript):
        raise error("boom")

    monkeypatch.setattr(t.streaming, "aligned_rest", broken)
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert "❌ STREAM FAILED" in statuses(local)
    assert local.history.pending is not None
    assert local.history.entries[-1][0] == "Written."  # the partial text stays too


def test_a_long_dictation_is_aligned_and_its_rest_written(local):
    words = [f"w{i}" for i in range(420)]
    local.local_text = " ".join(words + ["and", "more"])
    t.transcribe_and_paste(LOUD, out_of_credit(local, " ".join(words)))
    assert typed(local).endswith("and more")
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


# --- the retry key and the recovery of a stream that wrote nothing


def pending_audio(local, monkeypatch):
    """The retry key finds LOUD as the pending recording; returns the pasted."""
    wav = t.to_wav(LOUD).getvalue()
    monkeypatch.setattr(local.history, "get_pending_audio", lambda: wav, raising=False)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "take_target", lambda: None)
    pasted = []
    monkeypatch.setattr(t, "write_text", lambda text: pasted.append(text) or "paste")
    return pasted


def refuse_batch(monkeypatch):
    def refuse(*args, **kwargs):
        raise t.CreditExhausted("API refused: quota")

    monkeypatch.setattr(t, "transcribe_api", refuse)
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.elevenlabs.io/v1/speech-to-text")


def test_retry_after_a_nemotron_switch_uses_nemotron_not_the_unloaded_whisper(local, monkeypatch):
    # Devin Review on #237: the retry called whisper_model, which was None.
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.whisper_model is None and t.credit_local == "nemotron"
    pasted = pending_audio(local, monkeypatch)
    local.heard.clear()
    local.local_text = "Retried words"
    t.create_retry_handler("f7")("f7").join(5)
    assert local.heard == ["nemotron"]
    assert pasted == [" Retried words"]
    assert "✅ RETRIED" in statuses(local)


def test_retry_without_a_switch_still_uses_whisper(local, monkeypatch):
    monkeypatch.setattr(t, "whisper_model", object())
    local.env.config.final_engine = "whisper"
    pasted = pending_audio(local, monkeypatch)
    local.local_text = "Plain retry"
    t.create_retry_handler("f7")("f7").join(5)
    assert local.heard == ["whisper"] and pasted == [" Plain retry"]


def test_the_retry_key_goes_local_when_the_batch_api_is_out_of_credit(local, monkeypatch):
    local.env.config.stream = False
    local.env.config.api = None
    refuse_batch(monkeypatch)
    pasted = pending_audio(local, monkeypatch)
    local.local_text = "From the local engine"
    t.create_retry_handler("f7")("f7").join(5)
    assert pasted == [" From the local engine"] and local.heard == ["nemotron"]
    assert t.config.final_engine == "nemotron"
    assert "✅ RETRIED" in statuses(local)


def test_the_retry_key_reports_a_batch_refusal_with_the_switch_off(local, monkeypatch):
    local.env.config.credit_fallback = False
    local.env.config.stream = False
    refuse_batch(monkeypatch)
    pending_audio(local, monkeypatch)
    t.create_retry_handler("f7")("f7").join(5)
    assert "❌ RETRY FAILED" in statuses(local) and local.heard == []


def test_a_stream_that_heard_nothing_asks_the_batch_api_then_the_local_engine(local, monkeypatch):
    # The recovery path of transcribe_and_paste: Nemotron wrote nothing.
    local.env.config.stream_engine = "nemotron"
    local.env.config.api = None
    refuse_batch(monkeypatch)
    monkeypatch.setattr(t, "nemotron_engine", object())
    local.local_text = "Heard locally"
    written = []

    class Quiet(t.NemotronSession):
        def __init__(self):
            self.failure, self.wrote_any, self.raw = None, False, ""
            self.ENGINE, self.error_beeped, self.late = "nemotron", False, False
            self.emacs_open, self.seconds_sent = False, 0

        def end(self, attempts=3):
            pass

        def restore_clipboard(self):
            pass

        def finish(self):
            return ""

        def write(self, text, *args, **kwargs):
            written.append(text)

    monkeypatch.setattr(t, "report_done", lambda *a, **k: None)
    t.transcribe_and_paste(LOUD, Quiet())
    assert written == [" Heard locally"] and local.heard == ["nemotron"]
    assert t.config.final_engine == "nemotron"


# --- which API follows the switch: the vendor whose credit ran out


def test_an_api_of_the_same_vendor_follows_the_switch(local, monkeypatch):
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.elevenlabs.io/v1/speech-to-text")
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.config.final_engine == "nemotron"


def test_an_api_of_another_vendor_stays_in_use(local, monkeypatch):
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.deepgram.com/v1/listen")
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.config.stream_engine == "nemotron"  # the stream is local
    assert t.config.final_engine == "api"  # that API has its own credit


def test_same_vendor_compares_hosts():
    from talktype import capabilities

    assert capabilities.same_vendor("elevenlabs-realtime", "https://api.elevenlabs.io/v1/x")
    assert not capabilities.same_vendor("elevenlabs-realtime", "https://api.deepgram.com/v1/x")
    assert not capabilities.same_vendor("elevenlabs-realtime", "https://evil.example/api.elevenlabs.io")
    assert not capabilities.same_vendor("elevenlabs-realtime", None)
    assert not capabilities.same_vendor("whisper", "https://api.elevenlabs.io")


def test_same_vendor_knows_the_batch_hosts():
    # Devin Review on #237: the batch hosts are not the stream's hosts.
    from talktype import capabilities

    same = capabilities.same_vendor
    assert same("speechmatics-realtime", "https://eu1.asr.api.speechmatics.com/v2")
    assert same("speechmatics-realtime", "https://asr.api.speechmatics.com/v2")
    assert same("deepgram-realtime", "https://api.eu.deepgram.com/v1/listen")
    assert same("deepgram-realtime", "https://api.deepgram.com/v1/listen")
    assert not same("deepgram-realtime", "https://asr.api.speechmatics.com/v2")
    assert not same("speechmatics-realtime", "https://evil.example/speechmatics.com")


# --- credit_fallback: local, error or off (#238)


@pytest.mark.parametrize("value", ["local", True])
def test_local_and_the_old_true_switch_to_the_local_engine(local, value):
    local.env.config.credit_fallback = value
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.config.stream_engine == "nemotron" and local.beeps == []
    assert ("⚠️ CREDIT", "elevenlabs: Quota exceeded; now nemotron") in local.shown


@pytest.mark.parametrize("value", ["off", False])
def test_off_and_the_old_false_are_the_plain_stream_failure(local, value):
    local.env.config.credit_fallback = value
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert "❌ STREAM FAILED" in statuses(local) and "❌ CREDIT" not in statuses(local)
    assert local.heard == [] and local.beeps == ["error"]
    assert local.history.pending is not None
    assert t.credit_blocked is None
    assert t.credit_refusal() is None  # off refuses nothing at the start


def test_error_shows_the_providers_message_and_keeps_the_recording(local):
    local.env.config.credit_fallback = "error"
    local.env.config.retry_hotkey = "f7"
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert ("❌ CREDIT", "elevenlabs: Quota exceeded. (quota_exceeded)") in local.shown
    assert "❌ STREAM FAILED" not in statuses(local) and "⚠️ CREDIT" not in statuses(local)
    assert local.beeps == ["error"]  # a clear error, one beep
    assert local.history.pending is not None  # for the retry key
    assert local.history.entries[-1][0] == "Written."
    # no switch, no local model, no request to the account
    assert local.loaded == [] and local.heard == [] and local.api_calls == []
    assert t.config.stream_engine == "elevenlabs-realtime" and t.config.final_engine == "api"
    assert t.credit_local is None


def test_error_refuses_the_next_dictation_at_its_start(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    started = []
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "session", None)
    monkeypatch.setattr(t, "start_recording", lambda: started.append("start"))
    monkeypatch.setattr(t, "_last_hotkey_time", 0.0)
    local.shown.clear()
    local.beeps.clear()
    on_press, _ = t.create_hotkey_handler(t.get_hotkey("f9"), t.RecordKey("toggle"))
    on_press(t.get_hotkey("f9"))
    assert started == [] and t.state == t.State.IDLE  # no recording, no request
    assert ("❌ CREDIT", "elevenlabs: Quota exceeded. (quota_exceeded)") in local.shown
    assert local.beeps == ["error"]
    # the next press is refused again: the key's own state did not move
    monkeypatch.setattr(t, "_last_hotkey_time", 0.0)
    on_press(t.get_hotkey("f9"))
    assert started == [] and local.beeps == ["error", "error"]


def test_the_refusal_ends_with_a_restart_or_another_vendor(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.credit_refusal()
    t.config.stream_engine = "deepgram-realtime"  # a profile of another vendor
    t.config.final_engine = "whisper"
    assert t.credit_refusal() is None
    t.config.stream_engine = "elevenlabs-realtime"
    assert t.credit_refusal()
    monkeypatch.setattr(t, "credit_blocked", None)  # a restart
    assert t.credit_refusal() is None


def test_the_vendor_rule_decides_by_host_under_error(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.deepgram.com/v1/listen")
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.credit_refusal()  # the stream engine's own account
    t.config.stream = False
    t.config.final_engine = "api"
    assert t.credit_refusal() is None  # that API has its own credit


def test_the_retry_key_under_error_shows_credit_for_a_refusing_api(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.stream = False
    local.env.config.api = None
    refuse_batch(monkeypatch)
    pasted = pending_audio(local, monkeypatch)
    t.create_retry_handler("f7")("f7").join(5)
    assert pasted == [] and local.heard == [] and local.loaded == []
    assert any(s == "❌ CREDIT" for s, _ in local.shown)
    assert "❌ RETRY FAILED" not in statuses(local)
    assert t.config.final_engine == "api"  # no switch
    assert t.credit_refusal()  # the dictations after it are refused too


def test_the_retry_key_under_error_is_still_allowed_when_blocked(local, monkeypatch):
    # The user may have topped up, or the retry goes to another vendor's API.
    local.env.config.credit_fallback = "error"
    t.transcribe_and_paste(LOUD, out_of_credit(local))
    assert t.credit_refusal()
    local.env.config.stream = False
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)
    monkeypatch.setattr(t, "api_endpoint", lambda: "https://api.deepgram.com/v1/listen")
    monkeypatch.setattr(t, "transcribe_api", lambda *a, **k: "Another vendor")
    pasted = pending_audio(local, monkeypatch)
    t.create_retry_handler("f7")("f7").join(5)
    assert pasted == [" Another vendor"] and "✅ RETRIED" in statuses(local)


def test_a_batch_refusal_under_error_is_a_credit_error_not_a_switch(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.stream = False
    local.env.config.api = None
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)

    def refuse(*args, **kwargs):
        raise t.CreditExhausted("API at https://api.elevenlabs.io/v1/x answered HTTP 402: quota_exceeded")

    monkeypatch.setattr(t, "transcribe_api", refuse)
    t.transcribe_and_paste(np.full(t.SAMPLE_RATE * 2, 0.05, np.float32), None)
    assert local.loaded == [] and t.config.final_engine == "api"
    assert t.credit_refusal()
    detail = dict(local.shown)["❌ CREDIT"]
    assert detail.startswith("elevenlabs:") and "402" in detail and len(detail) <= 50
    assert "❌ FAILED" not in statuses(local)


@pytest.mark.parametrize("mode", ["local", "error"])
def test_the_key_never_reaches_the_status_on_the_stream_path(local, capsys, mode):
    local.env.config.credit_fallback = mode
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(
        {"message_type": "quota_exceeded", "error": f"Quota exceeded for {KEY} wss://x/?xi-api-key={KEY}"},
        None,
    )
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    shown = " ".join(f"{a} {b}" for a, b in local.shown)
    assert KEY not in shown  # the status; the provider's text in the log is its own
    assert "CREDIT" in shown


@pytest.mark.parametrize("mode", ["local", "error"])
def test_the_key_never_reaches_the_status_on_the_batch_path(local, monkeypatch, mode):
    local.env.config.credit_fallback = mode
    local.env.config.stream = False
    local.env.config.api = None
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)

    def refuse(*args, **kwargs):
        raise t.CreditExhausted(f"API refused: quota_exceeded for {KEY}")

    monkeypatch.setattr(t, "transcribe_api", refuse)
    monkeypatch.setattr(t.nemotron, "transcribe", lambda *a, **k: "Local words")
    t.transcribe_and_paste(np.full(t.SAMPLE_RATE * 2, 0.05, np.float32), None)
    shown = " ".join(f"{a} {b}" for a, b in local.shown)
    assert KEY not in shown and "CREDIT" in shown


def test_the_provider_text_is_shortened_but_now_engine_stays(local):
    session = t.ElevenLabsRealtimeSession()
    local.conn.push(
        {"message_type": "quota_exceeded", "error": "Quota exceeded: " + "your plan is exhausted " * 6},
        None,
    )
    wait_for(lambda: session.failure is not None)
    t.transcribe_and_paste(LOUD, session)
    details = [d for s, d in local.shown if s == "⚠️ CREDIT" and d.startswith("elevenlabs:")]
    assert details and all(len(d) <= 50 and d.endswith("; now nemotron") for d in details)


@pytest.mark.parametrize("value", ["on", "yes", "Local", 1, ["error"]])
def test_another_value_is_a_config_error_naming_the_three(monkeypatch, capsys, value):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"credit_fallback": value})
    assert "local, error or off" in capsys.readouterr().err


@pytest.mark.parametrize(
    "given, expected",
    [
        ({}, "local"),
        ({"credit_fallback": True}, "local"),
        ({"credit_fallback": False}, "off"),
        ({"credit_fallback": "error"}, "error"),
        ({"credit_fallback": "off"}, "off"),
    ],
)
def test_the_config_value_is_normalised(monkeypatch, given, expected):
    assert parse(monkeypatch, given).credit_fallback == expected


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["--credit-fallback"], "local"),
        (["--credit-fallback", "error"], "error"),
        (["--credit-fallback", "off"], "off"),
        (["--no-credit-fallback"], "off"),
    ],
)
def test_the_flag_takes_a_value_and_keeps_the_old_forms(monkeypatch, argv, expected):
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": {}})
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    assert t.parse_args().credit_fallback == expected


# --- Devin Review on #239

def stub_session(engine, wrote_any, written, base=object):
    """A session that typed words already, or nothing; `base` NemotronSession
    takes the stream-finish branch, a plain object the final pass."""

    class Stub(base):
        def __init__(self):
            self.failure, self.wrote_any, self.raw = None, wrote_any, ""
            self.ENGINE, self.error_beeped, self.late = engine, False, False
            self.emacs_open, self.seconds_sent = False, 0
            self.typed, self.offset, self.window = [], 0, []

        def end(self, attempts=3):
            pass

        def restore_clipboard(self):
            pass

        def stop(self):
            pass

        def flush(self):
            pass

        def finish(self):
            return ""

        def type_words(self, words):
            written.extend(words)

        def write(self, text, *args, **kwargs):
            written.append(text)

    return Stub()


def test_a_final_pass_out_of_credit_keeps_the_recording_after_typed_words(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.stream_engine = "whisper"
    local.env.config.api = None
    refuse_batch(monkeypatch)
    live = stub_session("whisper", True, [])
    t.transcribe_and_paste(LOUD, live)
    assert any(s == "❌ CREDIT" for s, _ in local.shown)
    assert local.history.pending is not None  # the retry key can read it
    assert t.credit_blocked is not None


def test_an_exhausted_backup_api_does_not_block_a_nemotron_dictation(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.stream_engine = "nemotron"
    local.env.config.api = None
    refuse_batch(monkeypatch)
    t.block_credit("elevenlabs: Quota exceeded", host="api.elevenlabs.io")
    assert t.credit_refusal() is None  # the stream finishes without the API
    assert t.backup_refusal()  # but the backup is not asked again


def test_a_blocked_backup_sends_no_request_and_keeps_the_recording(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.stream_engine = "nemotron"
    local.env.config.api = None
    monkeypatch.setattr(t, "transcribe_api", lambda *a, **k: pytest.fail("the API was asked"))
    t.block_credit("elevenlabs: Quota exceeded", host="api.elevenlabs.io")
    written = []
    t.transcribe_and_paste(LOUD, stub_session("nemotron", False, written, t.NemotronSession))
    assert ("❌ CREDIT", "elevenlabs: Quota exceeded") in local.shown
    assert written == [] and local.history.pending is not None
    assert local.beeps == ["error"]


def test_a_mandatory_batch_pass_is_refused_at_the_start(local, monkeypatch):
    local.env.config.credit_fallback = "error"
    local.env.config.api = None
    local.env.config.stream = False
    t.block_credit("elevenlabs: Quota exceeded", host="api.elevenlabs.io")
    assert t.credit_refusal()
    local.env.config.stream, local.env.config.stream_engine = True, "whisper"
    assert t.credit_refusal()  # the final pass needs the API
    local.env.config.stream_engine = "nemotron"
    assert t.credit_refusal() is None  # only a backup there
