"""Soniox real-time (#200), without the network: the start request, the
audio messages, the end, and how the server's tokens become text."""

import json

import pytest

from talktype import soniox


def tok(text, final):
    return {"text": text, "is_final": final}


def resp(*tokens, **extra):
    return {"tokens": list(tokens), **extra}


# --- the start request ---


def test_start_names_the_raw_audio_and_never_a_key():
    start = soniox.start("stt-rt-v6", "de", ["TalkType"])
    assert start["model"] == "stt-rt-v6"
    assert start["audio_format"] == "pcm_s16le"
    assert start["sample_rate"] == 16000 == soniox.RATE
    assert start["num_channels"] == 1
    assert start["enable_endpoint_detection"] is True
    assert start["language_hints"] == ["de"]
    assert start["context"] == {"terms": ["TalkType"]}
    # The key goes with the connection (Authorization: Bearer), never here:
    # the start request's api_key is deprecated, refused from 2027-01-15.
    assert "api_key" not in start
    json.dumps(start)  # sent as a text message


@pytest.mark.parametrize(
    "code, hints",
    [
        ("de", ["de"]),
        ("en-GB", ["en"]),
        ("pt_BR", ["pt"]),
        ("DE", ["de"]),
        (None, None),
        ("", None),
        ("  ", None),
    ],
)
def test_language_hint_is_the_language_part(code, hints):
    start = soniox.start("stt-rt-v6", code, [])
    assert start.get("language_hints") == hints


def test_no_terms_no_context():
    assert "context" not in soniox.start("stt-rt-v6", "de", [])
    assert "context" not in soniox.start("stt-rt-v6", "de", None)


def test_terms_that_fit_keep_the_order_within_the_limit():
    terms = ["a" * 1000] * 20
    kept = soniox.terms_that_fit(terms)
    assert kept == terms[: soniox.TERM_CHARS // 1000]
    assert sum(map(len, kept)) <= soniox.TERM_CHARS
    assert soniox.terms_that_fit(["x" * (soniox.TERM_CHARS + 1), "y"]) == []
    assert soniox.terms_that_fit([]) == []


def test_terms_stay_far_below_the_context_limit():
    # "Context is too long: N tokens, the maximum is 8000 tokens": a token is
    # at least one character, so the characters bound the tokens.
    assert soniox.TERM_CHARS <= 8000


# --- audio and the end ---


def test_chunks_are_binary_at_most_a_second_and_never_empty():
    pcm = bytes(soniox.CHUNK_BYTES * 2 + 10)
    chunks = soniox.chunks(pcm)
    assert [len(c) for c in chunks] == [soniox.CHUNK_BYTES, soniox.CHUNK_BYTES, 10]
    assert all(isinstance(c, bytes) for c in chunks)
    assert b"".join(chunks) == pcm
    assert (
        soniox.chunks(b"") == []
    )  # an empty binary frame is an empty chunk, not the end
    assert soniox.CHUNK_BYTES <= 2_097_144  # the documented per-message limit


def test_end_is_an_empty_text_frame():
    # "Send an empty text frame ... An empty binary frame ... does not end the stream."
    assert soniox.end() == ""
    assert isinstance(soniox.end(), str)


# --- tokens to text ---


def test_final_words_are_written_once_whole():
    t = soniox.Transcript()
    assert t.feed(resp(tok("How", True), tok(" ", True), tok("are", False))) == [
        (" How", False)
    ]
    assert t.interim == "are"
    out = t.feed(
        resp(
            tok("are", True),
            tok(" ", True),
            tok("you", True),
            tok(" ", False),
            tok("do", False),
        )
    )
    assert out == [(" are you", False)]
    assert t.interim == "do"


def test_a_word_split_over_final_tokens_is_held_until_it_ends():
    t = soniox.Transcript()
    # "do" final, "ing?" still provisional: "do" may still grow.
    assert t.feed(resp(tok("do", True), tok("ing", False))) == []
    assert t.interim == "doing"
    assert t.feed(resp(tok("ing", True), tok("?", True))) == []
    # The next word starting ends it.
    assert t.feed(resp(tok(" ", True), tok("Yes", False))) == [(" doing?", False)]


def test_a_held_word_is_released_when_the_provisional_text_starts_a_new_word():
    t = soniox.Transcript()
    assert t.feed(resp(tok("Hallo", True), tok(" Welt", False))) == [(" Hallo", False)]
    assert t.interim == "Welt"


def test_endpoint_ends_the_turn_and_writes_what_is_held():
    t = soniox.Transcript()
    out = t.feed(resp(tok("Fertig", True), tok(".", True), tok("<end>", True)))
    assert out == [(" Fertig.", False), ("", True)]
    assert t.interim == ""
    assert "<end>" not in t.handle(resp(tok("<end>", True)))


def test_fin_marker_ends_a_turn_too():
    t = soniox.Transcript()
    assert t.feed(resp(tok("Ja", True), tok("<fin>", True))) == [
        (" Ja", False),
        ("", True),
    ]


def test_finished_answers_the_end_and_writes_the_rest():
    t = soniox.Transcript()
    t.feed(resp(tok("zwei", True)))
    assert not t.done()
    t.committing()
    out = t.feed(resp(finished=True))
    assert out == [(" zwei", False)]
    assert t.done()
    assert t.feed(resp(tok("spät", True))) == []  # nothing after the answer


def test_finished_before_the_end_answers_nothing():
    # The server ends early: that close fails the stream, not a quiet "done".
    t = soniox.Transcript()
    t.feed(resp(finished=True))
    assert not t.done()


def test_provisional_tokens_are_replaced_not_added():
    t = soniox.Transcript()
    t.feed(resp(tok("How", False), tok("'re", False)))
    assert t.interim == "How're"
    t.feed(resp(tok("How", False), tok(" ", False), tok("are", False)))
    assert t.interim == "How are"
    t.feed(resp(tok("How", True), tok(" ", True)))
    assert t.interim == ""


def test_empty_and_odd_responses_write_nothing():
    t = soniox.Transcript()
    assert t.feed({}) == []
    assert t.feed(resp()) == []
    assert t.feed({"tokens": None}) == []
    assert t.feed(resp({"is_final": True}, {"text": None, "is_final": True})) == []
    assert t.feed({"type": "pong", "id": 1}) == []


def test_control_characters_never_reach_the_text():
    t = soniox.Transcript()
    out = t.handle(resp(tok("a\x1b[2Jb", True), tok(" ", True), tok("c", False)))
    assert "\x1b" not in out


def test_flush_writes_held_final_words_after_a_failure():
    t = soniox.Transcript()
    t.feed(resp(tok("drei", True)))
    assert t.flush() == " drei"
    assert t.flush() == ""


# --- errors ---


def test_an_error_ends_the_stream_with_its_type():
    t = soniox.Transcript()
    t.feed(
        {
            "tokens": [],
            "error_code": 402,
            "error_type": "organization_balance_exhausted",
            "error_message": "Organization balance exhausted. Please either add funds manually or enable autopay.",
        }
    )
    assert t.error == (
        "Organization balance exhausted. Please either add funds manually or enable autopay. "
        "(402 organization_balance_exhausted)"
    )
    assert not t.refused


def test_401_reads_the_key_again():
    t = soniox.Transcript()
    t.feed(
        {
            "error_code": 401,
            "error_type": "unauthenticated",
            "error_message": "Incorrect API key provided.",
        }
    )
    assert t.refused
    assert "401" in t.error


def test_the_first_error_is_kept():
    t = soniox.Transcript()
    t.feed({"error_code": 503, "error_message": "first"})
    t.feed({"error_code": 500, "error_message": "second"})
    assert t.error.startswith("first")


def test_error_text_cuts_key_like_runs_and_control_characters():
    t = soniox.Transcript()
    key = "k" * 60
    t.feed(
        {
            "error_code": 400,
            "error_type": "invalid_request",
            "error_message": f"bad {key}\x1b[1m",
        }
    )
    assert key not in t.error
    assert "\x1b" not in t.error
    assert "[redacted]" in t.error


def test_error_without_a_message():
    t = soniox.Transcript()
    t.feed({"error_code": 500})
    assert t.error == "unknown error (500)"


# --- interim words typed ahead (#186) ---


def test_with_type_interim_agreed_words_are_typed_before_their_final():
    t = soniox.Transcript(type_interim=True)
    assert t.feed(resp(tok("Das ist ein", False))) == []
    # "ein" may still grow in the first: a last word counts only once a
    # space follows it. The two agree on "Das ist".
    out = t.feed(resp(tok("Das ist ein ", False)))
    assert out == [(" Das ist", False)]
    # The final writes only its words after the typed ones.
    out = t.feed(resp(tok("Das ist ein Test", True), tok(" ", True), tok("und", False)))
    assert out == [(" ein Test", False)]
    assert not t.uncertain


def test_without_type_interim_nothing_is_typed_ahead():
    t = soniox.Transcript()
    assert t.feed(resp(tok("Das ist ", False))) == []
    assert t.feed(resp(tok("Das ist ", False))) == []
    assert t.catch_up() == []


def test_a_final_contradicting_typed_words_is_uncertain():
    t = soniox.Transcript(type_interim=True)
    t.feed(resp(tok("eins zwei ", False)))
    assert t.feed(resp(tok("eins zwei ", False))) == [(" eins zwei", False)]
    t.feed(resp(tok("drei vier", True), tok(" ", True), tok("x", False)))
    assert t.uncertain


def test_catch_up_types_the_agreed_words_once_decided():
    t = soniox.Transcript()
    t.feed(resp(tok("Hallo du ", False)))
    t.feed(resp(tok("Hallo du ", False)))
    t.type_interim = True
    assert t.catch_up() == [(" Hallo du", False)]
    assert t.catch_up() == []


def test_is_interim_tells_provisional_tokens():
    assert soniox.is_interim(resp(tok("a", False)))
    assert soniox.is_interim(resp(tok("a", True), tok("b", False)))
    assert not soniox.is_interim(resp(tok("a", True)))
    assert not soniox.is_interim({"tokens": []})
    assert not soniox.is_interim({})


def test_scrub_cuts_the_own_key_whatever_its_length():
    assert soniox.scrub("bad short-key here", "short-key") == "bad [redacted] here"
    assert soniox.scrub("x" * 40) == "[redacted]"
    assert soniox.scrub("fine", "") == "fine"
