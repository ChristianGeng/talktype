"""talktype.speechmatics: Speechmatics' messages and answers (#201), no network.

The event shapes are those the live API sent on 2026-12-14 (an English
sample of /usr/share/sounds/speech-dispatcher, enhanced and melia-1): a
final's metadata.transcript ends in a space with enhanced, not with
melia-1; punctuation comes in the final of the word it attaches to.
"""

import json
import urllib.parse

import pytest

from talktype import capabilities, engines, language, providers
from talktype import speechmatics as s

KEY = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"  # 32 characters, as a real key


def partial(text):
    return {
        "message": "AddPartialTranscript",
        "metadata": {"transcript": text},
        "results": [],
    }


def final(text):
    return {"message": "AddTranscript", "metadata": {"transcript": text}, "results": []}


EOU = {"message": "EndOfUtterance", "metadata": {"start_time": 1.0, "end_time": 1.0}}
EOT = {"message": "EndOfTranscript"}


def written(transcript, *events):
    return "".join(transcript.handle(e) for e in events)


# --- StartRecognition ---


def test_start_recognition_has_the_audio_format_and_the_settings():
    message = s.start_recognition("enhanced", "de", [])
    assert message == {
        "message": "StartRecognition",
        "audio_format": {"type": "raw", "encoding": "pcm_s16le", "sample_rate": 16000},
        "transcription_config": {
            "model": "enhanced",
            "language": "de",
            "enable_partials": True,
            "max_delay": s.DEFAULT_MAX_DELAY,
            "conversation_config": {
                "end_of_utterance_silence_trigger": s.END_OF_UTTERANCE_S
            },
        },
    }
    json.dumps(message)  # sent as JSON text


def test_operating_point_is_not_sent_it_is_deprecated():
    config = s.start_recognition("standard", "en", [])["transcription_config"]
    assert "operating_point" not in config and config["model"] == "standard"


def test_a_regional_code_is_sent_as_its_language():
    config = s.start_recognition("enhanced", "en-GB", [])["transcription_config"]
    assert config["language"] == "en"


def test_the_vocabulary_goes_as_additional_vocab():
    config = s.start_recognition("enhanced", "de", ["TalkType", "Nemotron"])[
        "transcription_config"
    ]
    assert config["additional_vocab"] == [
        {"content": "TalkType"},
        {"content": "Nemotron"},
    ]


def test_not_verbatim_removes_disfluencies():
    config = s.start_recognition("enhanced", "en", [], verbatim=False)[
        "transcription_config"
    ]
    assert config["transcript_filtering_config"] == {"remove_disfluencies": True}
    verbatim = s.start_recognition("enhanced", "en", [])["transcription_config"]
    assert "transcript_filtering_config" not in verbatim


def test_max_delay_is_sent_as_given():
    config = s.start_recognition("enhanced", "en", [], max_delay=2.5)[
        "transcription_config"
    ]
    assert config["max_delay"] == 2.5


@pytest.mark.parametrize("model", s.MULTI_MODELS)
def test_a_multilingual_model_gets_multi_and_none_of_what_it_refuses(model):
    # melia-1 closed the connection with 1003 protocol_error for max_delay
    # (live, 2026-12-14); the docs list the others as unsupported.
    config = s.start_recognition(model, "de", ["TalkType"], verbatim=False)[
        "transcription_config"
    ]
    assert config == {"model": model, "language": "multi", "enable_partials": True}


def test_valid_max_delay_is_the_documented_range():
    assert s.valid_max_delay(0.7) and s.valid_max_delay(4) and s.valid_max_delay(1)
    for bad in (0.69, 4.01, 0, -1, True, "1", None, float("nan")):
        assert not s.valid_max_delay(bad)


def test_language_needed_only_by_the_single_language_models():
    assert s.needs_language("enhanced") and s.needs_language("standard")
    assert not s.needs_language("melia-1") and not s.needs_language("oak-1")


# --- the vocabulary ---


def test_vocab_that_fit_keeps_terms_of_up_to_six_words_in_order():
    seven = "one two three four five six seven"
    assert s.vocab_that_fit(["a", seven, "b c", " ", ""]) == ["a", "b c"]


def test_vocab_that_fit_keeps_at_most_the_recommended_number():
    terms = [f"t{i}" for i in range(s.VOCAB_TERMS + 5)]
    assert s.vocab_that_fit(terms) == terms[: s.VOCAB_TERMS]


# --- audio and the end ---


def test_audio_goes_in_binary_messages_of_at_most_a_second():
    pcm = bytes(range(256)) * 300  # 76800 bytes: 2.4 s
    messages = s.chunks(pcm)
    assert [len(m) for m in messages] == [32000, 32000, 12800]
    assert b"".join(messages) == pcm
    assert s.chunks(b"") == []


def test_end_of_stream_names_the_last_sequence_number():
    assert s.end_of_stream(80) == {"message": "EndOfStream", "last_seq_no": 80}


# --- the transcript ---


def test_finals_are_written_with_a_space_before_each():
    # enhanced: each final ends in a space; melia-1's don't.
    transcript = s.Transcript()
    assert written(
        transcript, final("This is the "), final("dummy "), final("module. ")
    ) == (" This is the dummy module.")
    transcript = s.Transcript()
    assert written(transcript, final("This is the dummy"), final("output module.")) == (
        " This is the dummy output module."
    )


def test_partials_are_kept_as_the_interim_and_never_written():
    transcript = s.Transcript()
    assert written(transcript, partial("This is"), partial("This is the dumbest")) == ""
    assert transcript.interim == "This is the dumbest"
    transcript.handle(final("This is the "))
    assert transcript.interim == ""
    transcript.handle(partial("dummy"))
    assert transcript.interim == "dummy"


def test_an_empty_final_writes_nothing_and_ends_no_stretch():
    transcript = s.Transcript(type_interim=True)
    transcript.handle(partial("Hello"))
    assert transcript.handle(partial("Hello world")) == " Hello"
    assert written(transcript, final(" "), final("")) == ""
    # The typed word is still the stretch's: the final writes what follows.
    assert transcript.handle(final("Hello world. ")) == " world."


def test_punctuation_at_a_finals_start_attaches_to_the_word_before():
    transcript = s.Transcript()
    assert written(transcript, final("Hello "), final(", world ")) == " Hello, world"
    assert written(s.Transcript(), final("Hello"), final(".")) == " Hello."


def test_type_interim_types_agreed_words_and_the_final_the_rest():
    transcript = s.Transcript(type_interim=True)
    assert transcript.handle(partial("It")) == ""
    assert transcript.handle(partial("It seems your")) == " It"
    assert transcript.handle(final("It seems ")) == " seems"
    # The partial after a final holds only the words not finalised yet.
    assert transcript.handle(partial("your speech")) == ""
    assert transcript.handle(partial("your speech dispatcher")) == " your speech"
    assert transcript.handle(final("your speech ")) == ""


def test_a_final_that_contradicts_typed_words_is_uncertain():
    transcript = s.Transcript(type_interim=True)
    transcript.handle(partial("modules in"))
    transcript.handle(partial("modules in"))
    transcript.handle(final("modules is "))
    assert transcript.uncertain


def test_catch_up_types_what_was_agreed_before_the_decision():
    transcript = s.Transcript()
    transcript.handle(partial("one two"))
    transcript.handle(partial("one two three"))
    transcript.type_interim = True
    assert transcript.catch_up() == [(" one two", False)]


def test_end_of_utterance_ends_a_turn():
    assert s.Transcript().feed(EOU) == [("", True)]


def test_end_of_transcript_after_end_of_stream_is_the_answer():
    transcript = s.Transcript()
    transcript.handle(EOT)  # before EndOfStream it answers nothing
    assert not transcript.done()
    transcript.committing()
    assert not transcript.done()
    transcript.handle(final("Bye. "))
    transcript.handle(EOT)
    assert transcript.done()
    assert transcript.handle(final("late ")) == ""  # nothing after the answer
    assert transcript.flush() == ""


def test_audio_added_counts_the_acknowledged_sequence_numbers():
    transcript = s.Transcript()
    for seq in (1, 2, 3):
        transcript.handle({"message": "AudioAdded", "seq_no": seq})
    assert transcript.acked == 3


def test_an_error_ends_the_stream_with_its_type_and_reason():
    transcript = s.Transcript()
    transcript.handle(
        {"message": "Error", "type": "quota_exceeded", "reason": "Quota exceeded"}
    )
    assert transcript.error == "Quota exceeded (quota_exceeded)"
    assert not transcript.refused


def test_not_authorised_sets_refused():
    transcript = s.Transcript()
    transcript.handle(
        {"message": "Error", "type": "not_authorised", "reason": "bad key"}
    )
    assert transcript.refused and "not_authorised" in transcript.error


def test_the_first_error_is_kept():
    transcript = s.Transcript()
    transcript.handle({"message": "Error", "type": "job_error", "reason": "first"})
    transcript.handle({"message": "Error", "type": "unknown_error", "reason": "second"})
    assert transcript.error == "first (job_error)"


def test_an_error_never_holds_the_key_or_a_line_break():
    transcript = s.Transcript()
    transcript.handle(
        {
            "message": "Error",
            "type": "invalid_config",
            "reason": f"bad\nkey {KEY} given",
        }
    )
    assert KEY not in transcript.error and "\n" not in transcript.error
    assert "[redacted]" in transcript.error


def test_a_warning_is_logged_by_its_type_only():
    lines = []
    transcript = s.Transcript(log=lines.append)
    transcript.handle(
        {
            "message": "Warning",
            "type": "duration_limit_exceeded",
            "reason": "words said: secret",
        }
    )
    assert lines == ["speechmatics warning: duration_limit_exceeded"]
    assert transcript.error is None


def test_info_and_other_messages_change_nothing():
    transcript = s.Transcript()
    for event in (
        {"message": "Info", "type": "recognition_quality", "quality": "broadcast"},
        {"message": "LanguageInfo", "language": "en"},
        {"message": "RecognitionStarted", "id": "x"},
        {"message": "AudioEventStarted"},
        {"no": "message"},
    ):
        assert transcript.feed(event) == []
    assert transcript.error is None and transcript.interim == ""


def test_malformed_transcripts_are_empty():
    transcript = s.Transcript()
    assert transcript.handle({"message": "AddTranscript"}) == ""
    assert transcript.handle({"message": "AddTranscript", "metadata": "x"}) == ""
    assert (
        transcript.handle({"message": "AddTranscript", "metadata": {"transcript": 3}})
        == ""
    )


def test_control_characters_never_reach_the_window():
    assert s.Transcript().handle(final("rm -rf\n now ")) == " rm -rf  now"


# --- the batch API, for the retry key ---


def test_is_speechmatics():
    assert s.is_speechmatics(s.BATCH_URL)
    assert s.is_speechmatics("https://asr.api.speechmatics.com/v2/jobs")
    assert not s.is_speechmatics("https://speechmatics.com.evil.example/v2/jobs")
    assert not s.is_speechmatics("https://api.deepgram.com/v1/listen")
    assert not s.is_speechmatics(None)
    assert not s.is_speechmatics("http://[::1")


def test_the_batch_url_waits_for_the_text():
    url = s.batch_url(s.BATCH_URL)
    parts = urllib.parse.urlsplit(url)
    assert parts.path == "/v2/jobs/"  # as the docs' examples
    assert dict(urllib.parse.parse_qsl(parts.query)) == {
        "wait": str(s.BATCH_WAIT_S),
        "format": "txt",
    }
    kept = s.batch_url("https://eu1.asr.api.speechmatics.com/v2/jobs/?wait=5&x=1")
    assert dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(kept).query)) == {
        "wait": "5",
        "x": "1",
        "format": "txt",
    }


def test_the_job_config_has_the_settings():
    config = json.loads(s.job_config("enhanced", "de", ["TalkType"], verbatim=False))
    assert config == {
        "type": "transcription",
        "transcription_config": {
            "model": "enhanced",
            "language": "de",
            "additional_vocab": [{"content": "TalkType"}],
            "transcript_filtering_config": {"remove_disfluencies": True},
        },
    }


def test_the_job_config_detects_the_language_without_one():
    config = json.loads(s.job_config(None, None, []))["transcription_config"]
    assert config == {"model": s.DEFAULT_MODEL, "language": "auto"}


def test_the_job_config_of_a_multilingual_model():
    config = json.loads(s.job_config("melia-1", "de", ["x"], verbatim=False))[
        "transcription_config"
    ]
    assert config == {"model": "melia-1", "language": "multi"}


def test_a_done_job_gives_its_text():
    body = json.dumps({"id": "edg6701yof", "status": "done", "txt": "This is it.\n"})
    assert s.batch_text(body) == ("edg6701yof", "This is it.")


@pytest.mark.parametrize(
    "answer, reason",
    [
        ({"id": "a", "status": "created"}, "not done"),
        ({"id": "a", "status": "rejected"}, "rejected"),
        ({"id": "a", "status": "deleted"}, "deleted"),
        ({"id": "a", "status": "done"}, "no transcript"),
        ([], "no transcript"),
    ],
)
def test_a_job_without_text_is_an_error(answer, reason):
    with pytest.raises(ValueError, match=reason):
        s.batch_text(json.dumps(answer))
    with pytest.raises(ValueError):
        s.batch_text("not json")


def test_the_job_url_deletes_one_job():
    assert s.job_url(s.BATCH_URL, "edg6701yof") == (
        "https://eu1.asr.api.speechmatics.com/v2/jobs/edg6701yof"
    )
    assert s.job_url("https://eu1.asr.api.speechmatics.com/v2/jobs/?wait=5", "a b") == (
        "https://eu1.asr.api.speechmatics.com/v2/jobs/a%20b"
    )


def test_a_refusal_names_its_detail_without_the_key():
    body = json.dumps(
        {"code": 403, "error": "Forbidden", "detail": f"key {KEY} has no credit"}
    )
    message = s.error_message(body)
    assert "Forbidden" in message and "no credit" in message and KEY not in message
    assert s.error_message("<html>") == ""
    assert len(s.error_message(json.dumps({"error": "x" * 500}))) <= 120


# --- capabilities, providers and the language ---



def test_speechmatics_realtime_is_a_cloud_engine_of_the_realtime_extra():
    assert "speechmatics-realtime" in engines.CLOUD and "speechmatics-realtime" in engines.NATIVE
    assert engines.ENGINE_EXTRA["speechmatics-realtime"] == "realtime"
    assert capabilities.STREAM_URLS["speechmatics-realtime"] == (
        "speechmatics_realtime_url",
        s.DEFAULT_URL,
    )


def test_the_realtime_entry_needs_a_language_unless_melia_or_oak():
    entry = capabilities.entry("speechmatics-realtime", {})
    assert not entry.detects_language and entry.vocabulary_hint == "additional_vocab"
    assert entry.verbatim_switch == "remove_disfluencies" and not entry.takes_prompt
    for model in s.MULTI_MODELS:
        multi = capabilities.entry("speechmatics-realtime", {"speechmatics_realtime_model": model})
        assert multi.detects_language and multi.vocabulary_hint is None
        assert multi.verbatim_switch is None


def test_the_prices_by_model():
    entry = capabilities.ENTRIES["speechmatics-realtime"]
    price = capabilities.cost_per_min
    config = {"transcription": {"language": "de"}}
    assert price(entry, config) == 0.009
    assert price(entry, config, model="standard") == 0.005
    assert price(entry, config, model="melia-1") == 0.0045
    api = capabilities.for_api(s.BATCH_URL)
    assert api.name == "speechmatics-api" and price(api, config) == 0.00833


def test_the_api_is_a_hosted_provider_not_whisper():
    assert capabilities.hosted_provider(s.BATCH_URL)


def test_auto_is_refused_for_the_enhanced_stream_and_not_for_melia():
    config = {
        "transcription": {
            "streaming": True,
            "stream_engine": "speechmatics-realtime",
            "final_engine": "api",
            "api_url": s.BATCH_URL,
            "language": "de",
        }
    }
    setup = capabilities.capabilities_for(config)
    assert setup.stream.name == "speechmatics-realtime" and setup.final is None
    with pytest.raises(language.LanguageError, match="Speechmatics Realtime can't detect"):
        language.check(setup, language.AUTO)
    language.check(setup, "de")
    config["transcription"]["speechmatics_realtime_model"] = "melia-1"
    language.check(capabilities.capabilities_for(config), language.AUTO)


def test_a_provider_names_the_realtime_host_for_the_stream():
    config = {
        "providers": {
            "speechmatics": {
                "api_url": s.BATCH_URL,
                "realtime_url": s.DEFAULT_URL,
                "api_key_command": "gopass show -o x",
            }
        },
        "transcription": {"provider": "speechmatics"},
    }
    resolved = providers.resolve(config, {})
    assert providers.stream_url(resolved, "speechmatics-realtime") == s.DEFAULT_URL
    # The batch host alone is not the stream's: the key would go elsewhere.
    del config["providers"]["speechmatics"]["realtime_url"]
    with pytest.raises(providers.ProviderError):
        providers.stream_url(providers.resolve(config, {}), "speechmatics-realtime")
