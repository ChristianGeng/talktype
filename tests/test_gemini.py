"""talktype.gemini: Gemini Transcribe Live's URL, messages and events (#171), no network."""

import base64
import json
import urllib.parse

import pytest

from talktype import gemini as g

KEY = "AIzaSyTestKeyNotReal0123456789abcdefg"


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


TURN_COMPLETE = {"serverContent": {"turnComplete": True}}


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


# --- the URL: the key is a query parameter ---


def test_the_url_without_a_key_is_the_one_for_logs():
    url = g.stream_url(g.DEFAULT_URL + "?key=SECRET&alt=json")
    assert "SECRET" not in url and "key=" not in url
    assert url == g.DEFAULT_URL + "?alt=json"
    assert g.stream_url(g.DEFAULT_URL) == g.DEFAULT_URL


def test_the_connect_url_carries_the_key_once():
    url = g.connect_url(g.DEFAULT_URL + "?key=other", KEY)
    parts = urllib.parse.urlsplit(url)
    assert parts.hostname == "generativelanguage.googleapis.com"
    assert urllib.parse.parse_qsl(parts.query) == [("key", KEY)]


def test_realtime_redacted_cuts_the_key_from_the_connect_url():
    from talktype import realtime

    assert KEY not in realtime.redacted(g.connect_url(g.DEFAULT_URL, KEY))


# --- the messages sent ---


def test_setup_names_the_model_text_responses_and_the_transcription():
    assert g.setup(g.DEFAULT_MODEL, None) == {
        "setup": {
            "model": "models/gemini-transcribe-live-1",
            "generationConfig": {"responseModalities": ["TEXT"]},
            "inputAudioTranscription": {"languageCodes": []},
        }
    }
    assert g.setup("models/x", "de")["setup"]["model"] == "models/x"


def test_setup_has_the_language_and_the_vocabulary():
    s = g.setup(g.DEFAULT_MODEL, "de", ["ONNX", "LiveKit"])["setup"]
    assert s["inputAudioTranscription"] == {
        "languageCodes": ["de-DE"],
        "customVocabulary": ["ONNX", "LiveKit"],
    }


def test_language_codes_are_bcp47():
    assert g.language(None) == [] and g.language(" ") == []
    assert g.language("en") == ["en-US"]
    assert g.language("en-gb") == ["en-GB"]
    assert g.language("pt_br") == ["pt-BR"]
    assert g.language("yue") == ["yue"]  # no region known: as given
    assert g.language("zh-hant-TW") == ["zh-Hant-TW"]


def test_the_vocabulary_is_limited_to_a_thousand_terms():
    terms = [f"t{i}" for i in range(1200)] + [""]
    assert g.vocabulary_that_fit(terms) == terms[:1000]
    assert g.vocabulary_that_fit(["a", " ", "b"]) == ["a", "b"]


def test_audio_goes_as_base64_pcm_in_100_ms_messages():
    pcm = bytes(range(256)) * 25  # 6400 bytes
    messages = g.chunks(pcm)
    assert [len(base64.b64decode(m["realtimeInput"]["audio"]["data"])) for m in messages] == [
        3200,
        3200,
    ]
    assert messages[0]["realtimeInput"]["audio"]["mimeType"] == "audio/pcm;rate=16000"
    assert b"".join(base64.b64decode(m["realtimeInput"]["audio"]["data"]) for m in messages) == pcm
    assert g.chunks(b"") == []


def test_the_end_of_the_stream():
    assert g.end() == {"realtimeInput": {"audioStreamEnd": True}}


def test_a_session_lasts_ten_minutes():
    # 30 s of the ten minutes go to connecting and the setup.
    assert g.too_long(0) and g.too_long(600) and g.too_long(900) and g.too_long(571)
    assert not g.too_long(570) and not g.too_long(120)


def test_auto_means_detection_in_any_case():
    for code in ("auto", "AUTO", " Auto "):
        assert g.language(code) == []
        assert g.setup(g.DEFAULT_MODEL, code)["setup"]["inputAudioTranscription"] == {
            "languageCodes": []
        }


# --- Transcript ---


def test_final_pieces_are_written_with_a_space_before_each():
    t = g.Transcript()
    assert t.handle(final("Hello")) == " Hello"
    assert t.handle(final(" world.\n")) == " world."
    assert t.handle(final("")) == ""


def test_interim_hypotheses_are_kept_not_written():
    t = g.Transcript()
    assert t.handle(interim("Hel")) == ""
    assert t.interim == "Hel"
    t.handle(interim("Hello wor"))
    assert t.interim == "Hello wor"
    t.handle(final("Hello world."))
    assert t.interim == ""


def test_a_turn_ends_with_turn_complete_or_generation_complete():
    t = g.Transcript()
    assert t.feed(TURN_COMPLETE) == [("", True)]
    assert t.feed({"serverContent": {"generationComplete": True}}) == [("", True)]
    assert t.feed(final("A")) == [(" A", False)]


def test_other_messages_are_ignored():
    t = g.Transcript()
    for event in ({"setupComplete": {}}, {"usageMetadata": {}}, {"goAway": {}}, {}):
        assert t.feed(event) == []
    assert t.error is None


def test_a_turn_end_after_the_stream_end_is_the_answer():
    t = g.Transcript(grace=5, quiet=5, now=Clock())
    t.committing()
    assert not t.done()
    t.handle(final("Last."))
    assert not t.done()  # settling: the turn's end is expected
    t.feed(TURN_COMPLETE)
    assert t.done() and not t.uncertain


def test_a_final_piece_without_a_turn_end_is_answered_by_the_grace():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=5, now=clock)
    t.committing()
    t.handle(final("Last."))
    clock.now += 0.4
    assert not t.done()
    clock.now += 0.2
    assert t.done() and t.uncertain


def test_more_interim_words_after_a_final_piece_wait_for_their_turn():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=5, now=clock)
    t.committing()
    t.handle(final("One."))
    t.handle(interim("Two"))
    clock.now += 1
    assert not t.done()  # back to waiting for an answer
    t.handle(final("Two."))
    t.feed(TURN_COMPLETE)
    assert t.done() and not t.uncertain


def test_nothing_after_the_end_is_answered_by_the_quiet_wait():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    clock.now += 1.9
    assert not t.done()
    clock.now += 0.2
    assert t.done() and t.uncertain


def test_a_turn_end_before_the_stream_end_does_not_answer():
    t = g.Transcript(grace=0, quiet=0, now=Clock())
    t.feed(TURN_COMPLETE)
    assert not t.done()


def test_nothing_is_read_after_the_answer():
    t = g.Transcript()
    t.committing()
    t.handle(final("x"))
    t.feed(TURN_COMPLETE)
    assert t.feed(final("late")) == []


def test_a_turn_end_before_any_text_after_the_end_is_an_earlier_turns():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    assert t.feed(TURN_COMPLETE) == [("", True)]  # still reported: releases numbers
    assert not t.done()  # but it is no answer
    t.handle(final("The last words."))
    t.feed(TURN_COMPLETE)
    assert t.done() and not t.uncertain


def test_an_earlier_turn_end_leaves_the_quiet_wait_to_decide():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    t.feed({"serverContent": {"generationComplete": True}})
    clock.now += 2.1
    assert t.done() and t.uncertain


def test_interim_text_after_the_end_lets_the_next_turn_end_answer():
    t = g.Transcript(grace=5, quiet=5, now=Clock())
    t.committing()
    t.handle(interim("words"))
    t.feed(TURN_COMPLETE)
    assert t.done() and not t.uncertain


def test_a_clean_close_while_settling_is_uncertain():
    t = g.Transcript(grace=5, quiet=5, now=Clock())
    assert not t.close_settling()  # nothing was settling
    t.committing()
    t.handle(final("Last."))
    assert t.close_settling()
    assert t.done() and t.uncertain


def test_the_quiet_wait_counts_from_when_the_end_was_sent():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    clock.now += 5  # the send blocked
    t.end_sent()
    assert not t.done()
    clock.now += 2.1
    assert t.done() and t.uncertain


def test_an_error_is_kept_with_its_status():
    t = g.Transcript()
    t.feed({"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}})
    assert t.error == "Quota exceeded (RESOURCE_EXHAUSTED)"
    assert not t.refused


def test_a_refused_key_is_noticed():
    t = g.Transcript()
    t.feed({"error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}})
    assert t.refused


def test_the_key_never_stays_in_an_error_message():
    t = g.Transcript()
    t.feed(
        {
            "error": {
                "message": f"API key {KEY} not valid; see {g.DEFAULT_URL}?key={KEY}&x=1\nnow",
                "status": "INVALID_ARGUMENT",
            }
        }
    )
    assert KEY not in t.error and "\n" not in t.error
    assert "[redacted]" in t.error
    assert json.dumps(t.error).count("AIza") == 0


def test_a_malformed_message_is_ignored():
    t = g.Transcript()
    assert t.feed({"serverContent": "x"}) == []
    assert t.feed({"serverContent": {"inputTranscription": 5}}) == []
    assert t.feed({"serverContent": {"inputTranscription": {"text": 5}}}) == []


def test_the_session_key_is_cut_from_an_error_whatever_its_length():
    t = g.Transcript(secret="proxy-secret")
    t.feed({"error": {"message": "API key proxy-secret is invalid", "status": "X"}})
    assert "proxy-secret" not in t.error and "[redacted]" in t.error


def test_scrub_cuts_the_secret_the_query_and_long_runs():
    out = g.scrub(f"a proxy-secret b ?key=short&x=1 c {KEY}", "proxy-secret")
    assert "proxy-secret" not in out and KEY not in out and "key=short" not in out


def test_interim_text_after_the_end_restarts_the_quiet_wait():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    clock.now += 1.9
    t.handle(interim("still talking"))
    clock.now += 1.0  # 2.9 s after the end, 1.0 s after the interim text
    assert not t.done()
    assert t.handle(final("Late words.")) == " Late words."
    t.feed(TURN_COMPLETE)
    assert t.done() and not t.uncertain


def test_quiet_counts_from_the_latest_interim_text():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    clock.now += 1.9
    t.handle(interim("words"))
    clock.now += 2.1
    assert t.done() and t.uncertain


def test_an_empty_interim_does_not_restart_the_quiet_wait():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    clock.now += 1.9
    t.handle(interim("  "))
    clock.now += 0.2
    assert t.done()


def test_completion_compares_words_without_case_and_punctuation():
    assert g.completion(["Front left."], "front, left This is") == "This is"
    assert g.completion(["front left"], "front left") == ""
    assert g.completion(["front left"], "front left .") == ""
    assert g.completion([], "all of it") == "all of it"
    assert g.completion(["a"], "") == ""
    assert g.completion(["front left"], "front right more") is None
    assert g.completion(["front left now"], "front left") == ""  # a lagging interim
    assert g.completion(["front left now"], "front right") is None


def test_flush_completes_only_after_the_end():
    tr = g.Transcript()
    tr.handle(interim("a b c"))
    tr.handle(final("a"))
    assert tr.flush() == ""  # not answered: failure or timeout
    tr.final_commit = "answered"
    assert tr.flush() == " b c"
    assert tr.flush() == ""  # once


def _answered(*events, **kwargs):
    tr = g.Transcript(**kwargs)
    for event in events:
        tr.handle(event)
    tr.final_commit = "answered"
    return tr


def test_a_failure_after_the_answer_adds_nothing():
    tr = _answered(interim("a b c"), final("a"))
    tr.failed = True
    assert tr.flush() == ""
    assert not tr.uncertain


def test_a_log_that_raises_costs_neither_the_completion_nor_the_uncertainty():
    def boom(_):
        raise OSError("stdout closed")

    assert _answered(interim("a b c"), final("a"), log=boom).flush() == " b c"
    other = _answered(interim("x y"), final("a"), log=boom)
    assert other.flush() == "" and other.uncertain


def test_a_later_turns_interim_that_restarts_completes_per_turn():
    # #175: the interim restarts with each turn, so it is compared with that
    # turn's finals only: nothing is missing here, and nothing is uncertain.
    tr = _answered(
        final("front left"), TURN_COMPLETE, interim("this is the end"), final("this is")
    )
    assert tr.flush() == " the end" and not tr.uncertain


def test_a_turns_interim_that_does_not_continue_its_finals_is_uncertain():
    tr = _answered(final("front left"), TURN_COMPLETE, interim("x y"), final("this is"))
    assert tr.flush() == "" and tr.uncertain


def test_finals_longer_than_the_interim_are_not_uncertain():
    tr = _answered(final("a b"), interim("a"))  # a lagging interim (#177)
    assert tr.flush() == "" and not tr.uncertain


def test_both_log_lines_name_counts_and_no_dictated_text():
    lines = []
    _answered(interim("alpha beta gamma"), final("alpha"), log=lines.append).flush()
    _answered(interim("zeta omega"), final("alpha"), log=lines.append).flush()
    assert len(lines) == 2
    for line in lines:
        assert not any(w in line for w in ("alpha", "beta", "gamma", "zeta", "omega"))
        assert any(c.isdigit() for c in line)
