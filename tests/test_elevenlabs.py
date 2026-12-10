"""talktype.elevenlabs: ElevenLabs' URL, messages and answers (#134), no network."""

import base64
import json
import urllib.parse

import pytest

from talktype import elevenlabs as e


def query(url):
    return urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)


def partial(text):
    return {"message_type": "partial_transcript", "text": text}


def committed(text):
    return {"message_type": "committed_transcript", "text": text}


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


# --- the streaming URL ---


def test_the_stream_url_carries_the_settings():
    url = e.stream_url(e.DEFAULT_URL, "scribe_v2_realtime", "en")
    assert url.startswith("wss://api.elevenlabs.io/v1/speech-to-text/realtime?")
    assert dict(query(url)) == {
        "model_id": "scribe_v2_realtime",
        "audio_format": "pcm_16000",
        "commit_strategy": "vad",
        "include_timestamps": "false",
        "vad_silence_threshold_secs": "1.0",
        "language_code": "en",
    }


def test_no_language_leaves_it_out_and_a_regional_code_sends_its_language():
    assert "language_code" not in dict(query(e.stream_url(e.DEFAULT_URL, "m", None)))
    assert "language_code" not in dict(query(e.stream_url(e.DEFAULT_URL, "m", " ")))
    assert (
        dict(query(e.stream_url(e.DEFAULT_URL, "m", "en-GB")))["language_code"] == "en"
    )
    assert (
        dict(query(e.stream_url(e.DEFAULT_URL, "m", "PT_br")))["language_code"] == "pt"
    )
    assert e.language("yue") == "yue"


def test_the_url_may_change_the_defaults_but_not_the_audio_format():
    base = (
        e.DEFAULT_URL
        + "?vad_silence_threshold_secs=0.5&audio_format=ulaw_8000&commit_strategy=manual"
        + "&model_id=x&language_code=fr&keyterms=old&vad_threshold=0.3"
        + "&include_timestamps=true"
    )
    got = query(e.stream_url(base, "scribe_v3_live", "de", ["new"]))
    assert dict(got)["include_timestamps"] == "false"
    assert dict(got)["vad_silence_threshold_secs"] == "0.5"
    assert ("vad_threshold", "0.3") in got
    assert dict(got)["audio_format"] == "pcm_16000"
    assert dict(got)["commit_strategy"] == "vad"
    assert dict(got)["model_id"] == "scribe_v3_live"
    assert dict(got)["language_code"] == "de"
    assert [v for k, v in got if k == "keyterms"] == ["new"]
    for key in ("audio_format", "commit_strategy", "include_timestamps", "model_id", "language_code"):
        assert [k for k, _ in got].count(key) == 1, key


def test_a_urls_language_is_dropped_when_none_is_configured():
    got = dict(query(e.stream_url(e.DEFAULT_URL + "?language_code=fr", "m", None)))
    assert "language_code" not in got


def test_keyterms_go_one_parameter_each_and_are_capped_by_count():
    terms = [f"Term {i}" for i in range(e.KEYTERMS + 5)]
    url = e.stream_url(e.DEFAULT_URL, "m", None, terms)
    assert [v for k, v in query(url) if k == "keyterms"] == terms[: e.KEYTERMS]
    assert "keyterms=Term+0&keyterms=Term+1&" in url


def test_keyterms_are_capped_by_characters_whole_terms_only():
    terms = ["a" * 400, "b" * 400, "c" * 300, "d"]
    assert e.keyterms_that_fit(terms) == terms[:2]  # 1100 would be too many
    assert e.keyterms_that_fit(["x" * 1001]) == []
    assert e.keyterms_that_fit(["x" * 1000]) == ["x" * 1000]


# --- messages ---


def test_audio_goes_in_chunks_of_at_most_a_second():
    pcm = bytes(range(256)) * 300  # 76800 bytes: 2.4 s
    messages = e.chunks(pcm)
    assert [len(base64.b64decode(m["audio_base_64"])) for m in messages] == [
        32000,
        32000,
        12800,
    ]
    assert b"".join(base64.b64decode(m["audio_base_64"]) for m in messages) == pcm
    for m in messages:
        assert m["message_type"] == "input_audio_chunk"
        assert m["commit"] is False and m["sample_rate"] == 16000
        json.dumps(m)


def test_no_audio_is_no_message():
    assert e.chunks(b"") == []


def test_the_last_commit_is_an_empty_chunk_that_commits():
    assert e.commit() == {
        "message_type": "input_audio_chunk",
        "audio_base_64": "",
        "commit": True,
        "sample_rate": 16000,
    }


# --- the transcript ---


def test_committed_transcripts_are_written_each_ending_a_turn():
    transcript = e.Transcript()
    assert transcript.feed(partial("Hello wor")) == []
    assert transcript.interim == "Hello wor"
    assert transcript.feed(committed("Hello world.")) == [(" Hello world.", True)]
    assert transcript.interim == ""
    assert transcript.feed(committed("Bye.")) == [(" Bye.", True)]


def test_partial_transcripts_replace_each_other_and_are_never_written():
    transcript = e.Transcript()
    assert transcript.handle(partial("The quick brown-")) == ""
    assert transcript.handle(partial("The quick brown fox")) == ""
    assert transcript.interim == "The quick brown fox"
    assert transcript.handle(partial("")) == ""  # a keepalive with no words
    assert transcript.interim == ""


def test_an_empty_committed_transcript_ends_a_turn_without_text():
    assert e.Transcript().feed(committed("")) == [("", True)]


def test_line_breaks_in_the_text_become_spaces():
    transcript = e.Transcript()
    assert transcript.handle(committed("rm -rf\nnow")) == " rm -rf now"
    transcript.handle(partial("a\rb"))
    assert transcript.interim == "a b"


def test_a_transcript_before_the_stop_ends_nothing():
    transcript = e.Transcript()
    transcript.handle(committed("Early."))
    transcript.handle(committed(""))
    assert not transcript.done()


def test_an_empty_answer_to_the_last_commit_is_done_at_once():
    transcript = e.Transcript(grace=0.5, now=Clock())
    transcript.committing()
    assert not transcript.done()
    assert transcript.feed(committed("")) == [("", True)]
    assert transcript.done()


def test_words_after_the_last_commit_settle_for_the_grace():
    clock = Clock()
    transcript = e.Transcript(grace=0.5, now=clock)
    transcript.committing()
    assert transcript.handle(committed("Last words.")) == " Last words."
    assert not transcript.done()
    clock.now += 0.49
    assert not transcript.done()
    clock.now += 0.01
    assert transcript.done()
    assert transcript.uncertain  # ended by the grace, not by an answer
    assert transcript.handle(committed("More.")) == ""  # after done: nothing


def test_a_crossed_vad_commit_waits_for_the_last_words():
    """The VAD committed "One." just before the stop; its transcript comes
    after the last commit was sent, and the words after it follow."""
    clock = Clock()
    transcript = e.Transcript(grace=0.5, now=clock)
    transcript.committing()
    assert transcript.handle(committed("One.")) == " One."
    clock.now += 0.2
    transcript.handle(partial("Two"))
    clock.now += 1.0  # more than the grace: a partial means more to come
    assert not transcript.done()
    assert transcript.handle(committed("Two.")) == " Two."
    assert not transcript.done()
    clock.now += 0.5
    assert transcript.done()


def test_another_transcript_while_settling_restarts_the_grace():
    clock = Clock()
    transcript = e.Transcript(grace=0.5, now=clock)
    transcript.committing()
    transcript.handle(committed("One."))
    clock.now += 0.4
    transcript.handle(committed("Two."))
    clock.now += 0.4
    assert not transcript.done()
    clock.now += 0.1
    assert transcript.done()


def test_an_empty_answer_after_a_crossed_commit_is_done():
    transcript = e.Transcript(grace=0.5, now=Clock())
    transcript.committing()
    transcript.handle(committed("One."))
    transcript.handle(committed(""))
    assert transcript.done()
    assert not transcript.uncertain


def test_an_empty_keepalive_while_settling_changes_nothing():
    clock = Clock()
    transcript = e.Transcript(grace=0.5, now=clock)
    transcript.committing()
    transcript.handle(committed("One."))
    transcript.handle(partial(""))
    clock.now += 0.5
    assert transcript.done()


def test_an_answer_is_certain():
    transcript = e.Transcript(grace=0.5, now=Clock())
    transcript.committing()
    transcript.handle(committed(""))
    assert transcript.done() and not transcript.uncertain


@pytest.mark.parametrize(
    "url, expected",
    [
        (e.DEFAULT_URL, []),
        (None, []),
        (e.DEFAULT_URL + "?vad_silence_threshold_secs=0.5", []),
        (e.DEFAULT_URL + "?entity_redaction=all", ["entity_redaction"]),
        (
            e.DEFAULT_URL + "?transcript_edit=x&entity_redaction=pii",
            ["entity_redaction", "transcript_edit"],
        ),
    ],
)
def test_unsupported_parameters_are_named(url, expected):
    assert e.unsupported(url) == expected


def test_committing_twice_or_after_the_answer_changes_nothing():
    transcript = e.Transcript()
    transcript.committing()
    transcript.handle(committed(""))
    transcript.committing()
    assert transcript.done()


def test_flush_writes_nothing():
    transcript = e.Transcript()
    transcript.handle(partial("maybe"))
    assert transcript.flush() == ""


@pytest.mark.parametrize("kind", e.ERRORS)
def test_every_error_type_ends_the_stream(kind):
    transcript = e.Transcript()
    transcript.handle({"message_type": kind, "error": "went wrong"})
    expected = "went wrong" if kind == "error" else f"went wrong ({kind})"
    assert transcript.error == expected
    assert transcript.refused == (kind == "auth_error")


def test_the_first_error_is_kept():
    transcript = e.Transcript()
    transcript.handle({"message_type": "quota_exceeded", "error": "Quota exceeded."})
    transcript.handle({"message_type": "error", "error": "later"})
    assert transcript.error == "Quota exceeded. (quota_exceeded)"


def test_an_error_without_a_message_says_so():
    transcript = e.Transcript()
    transcript.handle({"message_type": "input_error"})
    assert transcript.error == "unknown error (input_error)"


def test_an_error_never_logs_a_key_or_control_characters():
    key = "sk_" + "0123456789abcdef" * 3
    transcript = e.Transcript()
    transcript.handle(
        {"message_type": "auth_error", "error": f"Invalid key {key}\n\x1b[2J"}
    )
    assert key not in transcript.error and "0123456789abcdef" not in transcript.error
    assert "[redacted]" in transcript.error
    assert "\n" not in transcript.error and "\x1b" not in transcript.error


def test_other_messages_are_ignored():
    transcript = e.Transcript()
    for kind in (
        "session_started",
        "committed_transcript_with_timestamps",
        "warning",
        "keyterms_updated",
    ):
        assert (
            transcript.feed({"message_type": kind, "text": "x", "warning": "w"}) == []
        )
    assert transcript.error is None


# --- the batch API ---


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://api.elevenlabs.io/v1/speech-to-text", True),
        ("https://api.eu.residency.elevenlabs.io/v1/speech-to-text", True),
        ("https://elevenlabs.io/v1/speech-to-text", True),
        ("https://elevenlabs.io.example.org/v1/speech-to-text", False),
        ("https://notelevenlabs.io/v1/speech-to-text", False),
        ("https://api.openai.com/v1/audio/transcriptions", False),
        ("http://[::1", False),
        (None, False),
    ],
)
def test_is_elevenlabs_by_host(url, expected):
    assert e.is_elevenlabs(url) is expected


def test_the_form_has_model_language_and_keyterms():
    assert e.form(None, None) == [("model_id", "scribe_v2")]
    assert e.form("scribe_v3", "de-AT", ["ONNX", "LiveKit"]) == [
        ("model_id", "scribe_v3"),
        ("language_code", "de"),
        ("keyterms", "ONNX"),
        ("keyterms", "LiveKit"),
    ]


def test_batch_keyterms_leave_out_what_the_api_refuses():
    terms = [
        "ok",
        "x" * 51,
        "one two three four five six",
        "a<b",
        "x" * 50,
        "five words in this term",
    ]
    assert e.batch_keyterms(terms) == ["ok", "x" * 50, "five words in this term"]
    assert len(e.batch_keyterms([str(i) for i in range(1200)])) == e.BATCH_KEYTERMS


def test_the_answers_text():
    assert (
        e.transcript(json.dumps({"text": " Hello there.\n", "words": []}))
        == "Hello there."
    )
    assert e.transcript(json.dumps({"text": ""})) == ""


@pytest.mark.parametrize("body", ["not json", "[]", '{"words": []}', '{"text": 5}'])
def test_an_answer_without_text_is_an_error(body):
    with pytest.raises(ValueError, match="the answer holds no transcript"):
        e.transcript(body)


def test_the_error_message_of_a_refusal():
    assert (
        e.error_message(json.dumps({"detail": "Quota exceeded.\n"}))
        == "Quota exceeded."
    )
    detail = {"status": "quota_exceeded", "message": "This request exceeds your quota."}
    assert (
        e.error_message(json.dumps({"detail": detail}))
        == "This request exceeds your quota."
    )
    assert e.error_message(json.dumps({"detail": [{"msg": "x"}]})) == ""
    assert e.error_message("<html>") == ""
    key = "sk_" + "f" * 48
    assert key not in e.error_message(json.dumps({"detail": f"bad {key}"}))
    assert len(e.error_message(json.dumps({"detail": "too long " * 60}))) == 120
