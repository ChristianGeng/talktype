"""talktype.gladia: Gladia real-time (#216), without network, X11 or audio."""

import json

import pytest

from talktype import gladia

KEY = "gladiaTestKeyNotReal0123456789abcdefghijklmnop"


def utt(text, final=True, id="00_00000001", **extra):
    data = {"id": id, "is_final": final, "utterance": {"text": text, "language": "de"}}
    return {"type": "transcript", "session_id": "s", "data": data, **extra}


POST_FINAL = {"type": "post_final_transcript", "data": {"metadata": {}}}


# --- language ---


@pytest.mark.parametrize(
    "code, want",
    [("de", "de"), ("de-AT", "de"), ("EN_gb", "en"), ("multi", None), ("auto", None),
     ("", None), (None, None), (7, None)],
)
def test_language_is_the_language_part_or_none(code, want):
    assert gladia.language(code) == want


def test_a_language_the_api_does_not_list_is_detected_not_sent():
    # `yue` is not in the init request's enum: HTTP 400 at every start.
    assert gladia.init_body("solaria-1", "yue")["language_config"]["languages"] == []
    assert gladia.init_body("solaria-1", "zh-TW")["language_config"]["languages"] == ["zh"]


def test_every_listed_language_is_a_lower_case_code_once():
    assert len(set(gladia.LANGUAGES)) == len(gladia.LANGUAGES)
    assert all(c == c.lower() and c.isalpha() for c in gladia.LANGUAGES)


def test_the_profile_command_refuses_a_language_gladia_lacks():
    from talktype import capabilities, language

    entry = capabilities.ENTRIES["gladia-realtime"]
    setup = capabilities.Setup(stream=entry, final=None, retry=entry, language=None)
    language.check(setup, "de-AT")
    with pytest.raises(language.LanguageError):
        language.check(setup, "yue")


@pytest.mark.parametrize(
    "url, want",
    [
        ("https://api.gladia.io/v2/live", {}),
        ("http://127.0.0.1:9000/v2/live", {"no_proxy": "127.0.0.1"}),
        ("http://localhost:9000/v2/live", {"no_proxy": "localhost"}),
    ],
)
def test_a_local_init_url_bypasses_the_proxy(url, want):
    assert gladia.proxies(url) == want


# --- the init request ---


def test_init_body_has_the_audio_format_and_partials():
    body = gladia.init_body("solaria-1", "de-AT")
    assert body["model"] == "solaria-1"
    assert body["encoding"] == "wav/pcm"
    assert body["bit_depth"] == 16 and body["sample_rate"] == 16000 and body["channels"] == 1
    assert body["language_config"] == {"languages": ["de"], "code_switching": False}
    assert body["messages_config"]["receive_partial_transcripts"] is True
    assert body["messages_config"]["receive_final_transcripts"] is True
    assert body["messages_config"]["receive_errors"] is True
    assert body["endpointing"] == 0.3
    assert "realtime_processing" not in body
    json.dumps(body)


def test_without_a_language_gladia_detects_it():
    body = gladia.init_body("solaria-1", None)
    assert body["language_config"] == {"languages": [], "code_switching": False}


def test_vocabulary_is_sent_as_custom_vocabulary():
    body = gladia.init_body("solaria-1", "de", ["ONNX", "LiveKit"])
    assert body["realtime_processing"] == {
        "custom_vocabulary": True,
        "custom_vocabulary_config": {"vocabulary": ["ONNX", "LiveKit"]},
    }


def test_terms_that_fit_keeps_the_first_terms_within_the_limits():
    terms = [f"term{i}" for i in range(gladia.MAX_TERMS + 5)]
    assert gladia.terms_that_fit(terms) == terms[: gladia.MAX_TERMS]
    assert gladia.terms_that_fit(["a" * (gladia.MAX_TERM_CHARS + 1), "ok"]) == ["ok"]
    assert gladia.terms_that_fit(None) == []
    assert gladia.terms_that_fit(["  ", "x"]) == ["x"]


def test_the_key_is_a_header_never_in_the_body():
    assert gladia.headers(KEY) == {"x-gladia-key": KEY, "Content-Type": "application/json"}
    assert KEY not in json.dumps(gladia.init_body("solaria-1", "de", ["a"]))


# --- the init answer ---


def test_stream_url_is_the_websocket_url_of_the_answer():
    answer = {"id": "abc", "url": "wss://api.gladia.io/v2/live?token=tok123"}
    assert gladia.websocket_url(answer) == "wss://api.gladia.io/v2/live?token=tok123"


@pytest.mark.parametrize(
    "answer",
    [{}, {"url": 5}, {"url": ""}, {"url": "https://api.gladia.io/x"}, {"url": "ws://example.com/x"},
     [], "x", None],
)
def test_an_answer_without_a_safe_websocket_url_is_an_error(answer):
    with pytest.raises(ValueError):
        gladia.websocket_url(answer)


def test_ws_to_this_machine_is_allowed():
    assert gladia.websocket_url({"url": "ws://localhost:9/x?token=t"}).startswith("ws://localhost")


def test_error_message_reads_the_documented_error_body():
    body = json.dumps({"statusCode": 401, "message": "gladia key not found", "request_id": "G-1"})
    assert gladia.error_message(body) == "gladia key not found"
    assert gladia.error_message("not json") == ""
    assert gladia.error_message(json.dumps({"message": ["a", "b"]})) == ""


def test_error_message_cuts_key_like_runs():
    body = json.dumps({"message": f"bad {KEY} here"})
    assert KEY not in gladia.error_message(body)


# --- the audio and the end ---


def test_chunks_are_binary_and_at_most_a_second():
    pcm = b"\x01\x00" * 40000
    out = gladia.chunks(pcm)
    assert [len(c) for c in out] == [gladia.CHUNK_BYTES, gladia.CHUNK_BYTES, 80000 - 2 * gladia.CHUNK_BYTES]
    assert gladia.chunks(b"") == []


def test_end_is_stop_recording():
    assert gladia.end() == {"type": "stop_recording"}


# --- the transcript ---


def test_a_final_utterance_is_written_with_a_space_and_ends_a_turn():
    tr = gladia.Transcript()
    assert tr.feed(utt("Hallo Welt.")) == [(" Hallo Welt.", True)]
    assert tr.feed(utt("Zweiter Satz.", id="00_00000002")) == [(" Zweiter Satz.", True)]


def test_a_partial_utterance_is_the_interim_and_writes_nothing():
    tr = gladia.Transcript()
    assert tr.feed(utt("Hallo", final=False)) == []
    assert tr.interim == "Hallo"
    assert tr.feed(utt("Hallo Wel", final=False)) == []
    assert tr.interim == "Hallo Wel"
    tr.feed(utt("Hallo Welt.", final=True))
    assert tr.interim == ""


def test_line_breaks_become_spaces():
    tr = gladia.Transcript()
    assert tr.handle(utt("a\nb")) == " a b"


def test_an_empty_final_writes_nothing_but_still_ends_the_turn():
    tr = gladia.Transcript()
    assert tr.feed(utt("  ")) == [("", True)]


def test_other_messages_change_nothing():
    tr = gladia.Transcript()
    for event in ({"type": "speech_start", "data": {"time": 1}}, {"type": "audio_chunk_ack"}, {}, [], None):
        assert tr.feed(event) == []
    assert not tr.done() and tr.error is None


def test_the_answer_is_post_final_transcript_after_committing():
    tr = gladia.Transcript()
    tr.feed(POST_FINAL)
    assert not tr.done()  # before the stop it is no answer
    tr.committing()
    tr.feed(POST_FINAL)
    assert tr.done()
    assert tr.feed(utt("late")) == []  # nothing after the answer


def test_a_final_after_the_stop_is_still_written_before_the_answer():
    tr = gladia.Transcript()
    tr.committing()
    assert tr.feed(utt("Rest.")) == [(" Rest.", True)]
    assert not tr.done()
    tr.feed(POST_FINAL)
    assert tr.done()


def test_a_clean_close_is_the_answer_once_the_stop_was_sent():
    tr = gladia.Transcript()
    tr.committing()
    tr.close()
    assert tr.done()
    other = gladia.Transcript()
    other.close()
    assert not other.done()


def test_an_error_message_ends_the_session():
    tr = gladia.Transcript()
    tr.feed({"type": "error", "error": {"status_code": 400, "exception": "InvalidArgument", "message": "Unsupported sample rate"}})
    assert tr.error == "Unsupported sample rate (400 InvalidArgument)"
    assert not tr.refused


def test_an_auth_error_is_refused():
    tr = gladia.Transcript()
    tr.feed({"type": "error", "error": {"status_code": 401, "message": "no"}})
    assert tr.refused


def test_an_error_inside_another_message_counts_too():
    tr = gladia.Transcript()
    tr.feed({"type": "transcript", "error": {"status_code": 500, "message": "boom"}})
    assert tr.error == "boom (500)"


def test_the_key_is_cut_from_error_texts():
    tr = gladia.Transcript(secret="proxy-secret")
    tr.feed({"type": "error", "error": {"message": f"key proxy-secret / {KEY}"}})
    assert "proxy-secret" not in tr.error and KEY not in tr.error


def test_scrub_cuts_the_secret_and_key_like_runs():
    assert gladia.scrub("a proxy-secret b", "proxy-secret") == "a [redacted] b"
    assert KEY not in gladia.scrub(f"x {KEY} y")
    assert gladia.scrub("token=abc", "") == "token=abc"


def test_token_values_and_scrub_with_several_secrets():
    url = "wss://api.gladia.io/v2/live?token=abc&x=y"
    assert gladia.token_values(url) == ["abc", "y"]
    assert gladia.token_values("not a url") == []
    assert gladia.scrub("k1 abc k2", ("k1", "abc")) == "[redacted] [redacted] k2"


def test_scrub_cuts_a_token_in_a_url_query():
    assert "tok123" not in gladia.scrub("wss://api.gladia.io/v2/live?token=tok123")


# --- typing ahead (type_interim) ---


def test_agreed_partial_words_are_typed_and_the_final_adds_the_rest():
    tr = gladia.Transcript(type_interim=True)
    assert tr.feed(utt("Das ist", final=False)) == []
    assert tr.feed(utt("Das ist ein", final=False)) == [(" Das ist", False)]
    out = tr.feed(utt("Das ist ein Test."))
    assert out == [(" ein Test.", True)]
    assert not tr.uncertain


def test_a_final_contradicting_typed_words_is_uncertain():
    tr = gladia.Transcript(type_interim=True)
    tr.feed(utt("Das ist", final=False))
    tr.feed(utt("Das ist ein", final=False))
    tr.feed(utt("Dies ist zwei."))
    assert tr.uncertain


def test_typed_words_never_confirmed_at_the_end_are_uncertain():
    tr = gladia.Transcript(type_interim=True)
    tr.feed(utt("Das ist", final=False))
    tr.feed(utt("Das ist ein", final=False))
    tr.committing()
    tr.feed(POST_FINAL)
    assert tr.done() and tr.uncertain


def test_flush_writes_nothing():
    assert gladia.Transcript().flush() == ""


def test_a_partial_utterance_no_final_confirmed_is_uncertain_at_the_end():
    tr = gladia.Transcript()
    tr.feed(utt("Halb gesagt", final=False))
    tr.committing()
    tr.feed(POST_FINAL)
    assert tr.done() and tr.uncertain


def test_a_confirmed_stream_is_not_uncertain_at_the_end():
    tr = gladia.Transcript()
    tr.feed(utt("Halb", final=False))
    tr.feed(utt("Halb gesagt."))
    tr.committing()
    tr.feed(POST_FINAL)
    assert tr.done() and not tr.uncertain


def test_nothing_is_written_after_an_error():
    tr = gladia.Transcript()
    tr.feed({"type": "error", "error": {"status_code": 500, "message": "boom"}})
    assert tr.feed(utt("Spaet.")) == []
    assert tr.error.startswith("boom")
