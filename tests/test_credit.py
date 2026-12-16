"""credit.py, and each provider module's own quota detection (#153).

Each case is a documented error of its provider (the doc page is named in
the provider's module); the rate limits beside them must not count.
"""

import pytest

from talktype import (
    assemblyai,
    credit,
    deepgram,
    elevenlabs,
    gemini,
    gladia,
    mistral_realtime,
    realtime,
    soniox,
    speechmatics,
)


@pytest.mark.parametrize(
    "parts",
    [
        ("insufficient_quota",),
        ("Insufficient Funds",),
        ("INSUFFICIENT_CREDITS",),
        ("Payment Required",),
        ("You exceeded your current quota, please check your plan and billing details.",),
        ("balance exhausted",),
        ("ran out of credits",),
        ("quota_exceeded", "Quota exceeded."),
    ],
)
def test_credit_texts(parts):
    assert credit.lacks(*parts)


@pytest.mark.parametrize(
    "parts",
    [
        ("rate_limit_exceeded",),
        ("Too many requests",),
        ("Too many concurrent connections",),
        ("Quota exceeded for metric requests per minute. Retry in 20 s",),
        ("resource_exhausted", "slow down"),
        ("",),
        (None,),
    ],
)
def test_rate_limits_are_no_credit(parts):
    assert not credit.lacks(*parts)


def test_http_402_only():
    assert credit.payment_required(402) and credit.payment_required("402")
    assert not credit.payment_required(429) and not credit.payment_required(None)


def test_error_objects():
    assert credit.error_lacks({"code": 402})
    assert credit.error_lacks({"status_code": "402"})
    assert credit.error_lacks({"type": "insufficient_quota"})
    assert not credit.error_lacks({"code": 429, "message": "Rate limit exceeded"})
    assert not credit.error_lacks({"code": "rate_limit_exceeded"})
    assert credit.error_lacks("Insufficient funds")
    assert not credit.error_lacks(None)


def test_the_local_engine_is_nemotron_if_installed_else_whisper():
    assert credit.local_engine(True) == "nemotron"
    assert credit.local_engine(False) == "whisper"


def test_the_words_name_engines_only():
    assert credit.provider("elevenlabs-realtime") == "elevenlabs"
    detail = credit.status_detail("elevenlabs-realtime", "nemotron")
    assert detail == "elevenlabs credit used up; now nemotron" and len(detail) <= 50
    line = credit.log_line("soniox-realtime", "whisper", loading=True)
    assert "soniox-realtime" in line and "whisper" in line and "loading" in line
    assert "loading" not in credit.log_line("soniox-realtime", "whisper", loading=False)


# --- ElevenLabs: realtime message type quota_exceeded; batch detail.status


def test_elevenlabs_quota_exceeded_message():
    t = elevenlabs.Transcript()
    t.feed({"message_type": "quota_exceeded", "error": "Quota exceeded."})
    assert t.quota and t.error
    t = elevenlabs.Transcript()
    t.feed({"message_type": "rate_limited", "error": "slow"})
    assert t.error and not t.quota
    t = elevenlabs.Transcript()
    t.feed({"message_type": "resource_exhausted", "error": "busy"})
    assert t.error and not t.quota


def test_elevenlabs_batch_quota():
    body = '{"detail": {"status": "quota_exceeded", "message": "no credits"}}'
    assert elevenlabs.batch_quota(401, body)
    assert elevenlabs.batch_quota(402, "")
    assert not elevenlabs.batch_quota(429, '{"detail": {"status": "too_many_concurrent_requests"}}')
    assert not elevenlabs.batch_quota(401, '{"detail": {"status": "invalid_api_key"}}')
    assert not elevenlabs.batch_quota(500, "not json")


# --- Deepgram: err_code INSUFFICIENT_CREDITS, HTTP 402


def test_deepgram_insufficient_credits():
    t = deepgram.Transcript()
    t.feed({"type": "Error", "err_code": "INSUFFICIENT_CREDITS", "err_msg": "x"})
    assert t.quota
    t = deepgram.Transcript()
    t.feed({"type": "Error", "err_code": "RATE_LIMIT", "err_msg": "Too many requests"})
    assert t.error and not t.quota
    assert deepgram.batch_quota(402, "")
    assert deepgram.batch_quota(403, '{"err_code": "INSUFFICIENT_CREDITS"}')
    assert not deepgram.batch_quota(429, '{"err_code": "TOO_MANY_REQUESTS"}')


# --- Soniox: error_code 402 (balance); 429 is a rate limit


def test_soniox_402_only():
    t = soniox.Transcript()
    t.feed({"error_code": 402, "error_message": "Organization balance exhausted."})
    assert t.quota
    t = soniox.Transcript()
    t.feed({"error_code": 429, "error_message": "Rate limit exceeded."})
    assert t.error and not t.quota


# --- Speechmatics: insufficient_funds (quota_exceeded there is concurrency)


def test_speechmatics_insufficient_funds():
    t = speechmatics.Transcript()
    t.feed({"message": "Error", "type": "insufficient_funds", "reason": "no funds"})
    assert t.quota
    t = speechmatics.Transcript()
    t.feed({"message": "Error", "type": "quota_exceeded", "reason": "concurrent"})
    assert t.error and not t.quota


# --- AssemblyAI: "Insufficient Funds"


def test_assemblyai_insufficient_funds():
    t = assemblyai.Transcript()
    t.feed({"type": "Error", "error": "Insufficient Funds: add credits", "error_code": 4002})
    assert t.quota
    t = assemblyai.Transcript()
    t.feed({"type": "Error", "error": "Too many concurrent sessions", "error_code": 4029})
    assert t.error and not t.quota


# --- Gladia: status_code 402


def test_gladia_402():
    t = gladia.Transcript()
    t.feed({"error": {"status_code": 402, "message": "Payment required"}})
    assert t.quota
    t = gladia.Transcript()
    t.feed({"error": {"status_code": 429, "message": "Too many requests"}})
    assert t.error and not t.quota


# --- OpenAI Realtime: insufficient_quota; Mistral: the same kinds of words


def test_openai_insufficient_quota():
    t = realtime.Transcript()
    t.feed({"type": "error", "error": {"type": "insufficient_quota", "code": "insufficient_quota",
                                       "message": "You exceeded your current quota"}})
    assert t.quota
    t = realtime.Transcript()
    t.feed({"type": "error", "error": {"type": "rate_limit_exceeded", "code": "rate_limit_exceeded",
                                       "message": "slow"}})
    assert t.error and not t.quota


def test_mistral_payment_or_quota():
    t = mistral_realtime.Transcript()
    t.feed({"type": "error", "error": {"code": 402, "message": "Payment required"}})
    assert t.quota
    t = mistral_realtime.Transcript()
    t.feed({"type": "error", "error": {"code": 429, "message": "Rate limit exceeded"}})
    assert t.error and not t.quota


# --- Gemini: RESOURCE_EXHAUSTED only when it is about the quota or billing


def test_gemini_resource_exhausted():
    t = gemini.Transcript()
    t.feed({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                      "message": "You exceeded your current quota, please check your plan and billing details."}})
    assert t.quota
    t = gemini.Transcript()
    t.feed({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                      "message": "Quota exceeded for metric: requests per minute. Please retry in 20s."}})
    assert t.error and not t.quota
    t = gemini.Transcript()
    t.feed({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Resource exhausted."}})
    assert t.error and not t.quota


# --- HTTP handshakes: 402 only (a 429's body is not read)


def test_realtime_error_carries_quota():
    assert realtime.RealtimeError("x", quota=True).quota
    assert not realtime.RealtimeError("x").quota


# --- credit_fallback: local, error or off (#238)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("local", "local"), ("error", "error"), ("off", "off"),
        (True, "local"), (False, "off"), (None, "local"),
    ],
)
def test_mode_takes_the_three_values_and_the_old_bools(value, expected):
    assert credit.mode(value) == expected


@pytest.mark.parametrize("value", ["on", "Local", "", 1, 0, [], "no"])
def test_mode_refuses_anything_else_naming_the_values(value):
    with pytest.raises(ValueError, match="local, error or off"):
        credit.mode(value)


def test_the_local_status_names_the_reason_and_keeps_now_engine():
    detail = credit.status_detail("soniox-realtime", "nemotron", "balance exhausted (402)")
    assert detail == "soniox: balance exhausted (402); now nemotron"
    long = credit.status_detail("elevenlabs-realtime", "nemotron", "x" * 200 + " quota")
    assert len(long) <= credit.STATUS_CHARS and long.endswith("; now nemotron")
    assert long.startswith("elevenlabs: ")
    assert credit.status_detail("soniox-realtime", "whisper", "") == "soniox credit used up; now whisper"


def test_the_error_status_names_the_provider_and_reason():
    assert credit.error_detail("soniox-realtime", "balance exhausted (402)") == (
        "soniox: balance exhausted (402)"
    )
    assert credit.error_detail("soniox-realtime", "") == "soniox credit used up"
    assert len(credit.error_detail("elevenlabs-realtime", "word " * 40)) <= credit.STATUS_CHARS


def test_the_reason_is_scrubbed_before_it_is_shortened():
    key = "sk-test-not-a-real-key"
    text = f"bad key {key} at wss://api.x.com/v1?key=abcdef&token=zz Quota exceeded.  \n (quota_exceeded)"
    got = credit.reason(text, key)
    assert key not in got and "wss://" not in got and "abcdef" not in got
    assert "Quota exceeded" in got and "\n" not in got
    assert "AbCdEfGhIjKlMnOpQrStUvWx12" not in credit.reason("see AbCdEfGhIjKlMnOpQrStUvWx12 here")
    assert credit.reason(None) == "" and credit.reason("  ") == ""


def test_a_secret_of_any_length_is_cut_even_when_shortened():
    assert "abc" not in credit.reason("oops abc oops", "abc")
