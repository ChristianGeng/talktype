"""talktype.assemblyai: AssemblyAI's streaming protocol without the network (#215)."""

import json
import urllib.parse

import pytest

from talktype import assemblyai as aa

KEY = "aaiTestKeyNotReal0123456789abcdefghijklmnopqrstuv"


def turn(text, end=False, order=0, formatted=True):
    return {
        "type": "Turn",
        "turn_order": order,
        "end_of_turn": end,
        "turn_is_formatted": formatted,
        "transcript": text,
        "words": [],
    }


TERMINATION = {"type": "Termination", "audio_duration_seconds": 3, "session_duration_seconds": 4}


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


# --- URL, language, vocabulary ---


def test_the_url_carries_model_and_audio_format_never_a_key():
    url = aa.stream_url(aa.DEFAULT_URL, aa.DEFAULT_MODEL, None)
    assert url.startswith("wss://streaming.assemblyai.com/v3/ws?")
    assert query(url) == {
        "speech_model": "assemblyai-stt-3-7-realtime",
        "encoding": "pcm_s16le",
        "sample_rate": "16000",
    }


def test_the_language_is_a_json_list_of_the_language_part():
    assert query(aa.stream_url(aa.DEFAULT_URL, aa.DEFAULT_MODEL, "de-AT"))["language_codes"] == '["de"]'
    assert aa.language("DE_de") == "de"
    for none in (None, "", "  ", 5):
        assert aa.language(none) is None


def test_keyterms_go_as_a_json_list_within_the_documented_limits():
    url = aa.stream_url(aa.DEFAULT_URL, aa.DEFAULT_MODEL, None, ["ONNX", "LiveKit"])
    assert json.loads(query(url)["keyterms_prompt"]) == ["ONNX", "LiveKit"]
    many = [f"t{i}" for i in range(150)]
    assert aa.keyterms_that_fit(many) == many[:100]
    # A term over 50 characters is ignored by the server: not sent.
    assert aa.keyterms_that_fit(["ok", "x" * 51, "x" * 50]) == ["ok", "x" * 50]
    assert "keyterms_prompt" not in query(aa.stream_url(aa.DEFAULT_URL, aa.DEFAULT_MODEL, None, []))


def test_other_parameters_of_the_url_are_kept_and_the_fixed_ones_win():
    base = aa.DEFAULT_URL + "?mode=min_latency&speech_model=other&sample_rate=8000"
    q = query(aa.stream_url(base, aa.DEFAULT_MODEL, None))
    assert q["mode"] == "min_latency"
    assert q["speech_model"] == aa.DEFAULT_MODEL and q["sample_rate"] == "16000"


# --- audio ---


def test_chunks_are_between_20_and_1000_ms():
    for size in (0, 1, 639, 640, 3200, 3201, 3200 * 3 + 100, 3200 * 3 + 639, 64000):
        pieces = aa.chunks(bytes(size))
        assert (size == 0) == (pieces == [])
        for piece in pieces:
            assert aa.MIN_BYTES <= len(piece) <= aa.RATE * 2  # 20 ms .. 1000 ms
        if size >= aa.MIN_BYTES:
            assert b"".join(pieces) == bytes(size)  # nothing added or lost
    # Shorter than 20 ms: padded with silence, never an input duration error.
    assert aa.chunks(b"\x01\x00" * 10) == [b"\x01\x00" * 10 + bytes(aa.MIN_BYTES - 20)]


def test_the_end_is_a_terminate_message():
    assert aa.terminate() == {"type": "Terminate"}


# --- transcript ---


def test_a_turn_ends_with_its_final_text_written():
    tr = aa.Transcript()
    assert tr.feed({"type": "Begin", "id": "x", "expires_at": 1}) == []
    assert tr.feed(turn("Hello wor")) == []
    assert tr.interim == "Hello wor"
    assert tr.feed(turn("Hello world.", end=True)) == [(" Hello world.", False), ("", True)]
    assert tr.interim == ""
    assert tr.feed(turn("Next.", end=True, order=1)) == [(" Next.", False), ("", True)]


def test_a_repeated_final_of_a_turn_is_written_once():
    tr = aa.Transcript()
    tr.feed(turn("hello world", end=True, formatted=False))
    assert tr.feed(turn("Hello, world.", end=True, formatted=True)) == []
    assert tr.handle(turn("More.", end=True, order=1)) == " More."


def test_an_empty_final_writes_nothing():
    tr = aa.Transcript()
    tr.feed(turn("noise"))
    assert tr.feed(turn("  ", end=True)) == []
    assert tr.interim == ""


def test_termination_answers_only_after_the_end_was_sent():
    tr = aa.Transcript()
    tr.feed(TERMINATION)
    assert not tr.done()
    tr.committing()
    assert tr.feed(TERMINATION) == [] and tr.done()
    assert tr.feed(turn("late", end=True)) == []


def test_an_open_turn_at_termination_is_written_and_uncertain():
    tr = aa.Transcript()
    tr.committing()
    tr.feed(turn("not finished"))
    assert tr.feed(TERMINATION) == [(" not finished", False)]
    assert tr.uncertain and tr.done() and tr.interim == ""


def test_flush_writes_an_open_turn_after_a_failure():
    tr = aa.Transcript()
    tr.feed(turn("half"))
    assert tr.flush() == " half" and tr.uncertain
    assert tr.flush() == ""


def test_text_is_cleaned_of_control_characters():
    tr = aa.Transcript()
    assert tr.handle(turn("a\x07b\nc", end=True)) == " a b c"


def test_type_interim_types_agreed_words_and_the_final_only_the_rest():
    tr = aa.Transcript(type_interim=True)
    assert tr.feed(turn("send the")) == []
    assert tr.feed(turn("send the report ")) == [(" send", False)]
    assert tr.feed(turn("send the report now")) == [(" the", False)]
    assert tr.feed(turn("Send the report now.", end=True)) == [(" report now.", False), ("", True)]
    assert not tr.uncertain


def test_a_final_that_contradicts_typed_words_is_uncertain():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("their going "))
    tr.feed(turn("their going home "))
    tr.feed(turn("They're going home.", end=True))
    assert tr.uncertain


def test_typed_words_an_empty_final_leaves_are_not_carried():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("hello there "))
    assert tr.feed(turn("hello there ")) == [(" hello", False)]
    assert tr.segment.typed_ahead
    assert tr.feed(turn("", end=True)) == []
    assert not tr.segment.typed_ahead


def test_typed_words_an_empty_final_drops_keep_the_recording():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("call alice "))
    tr.feed(turn("call alice "))
    assert tr.segment.typed_ahead
    tr.feed(turn("", end=True))
    assert tr.uncertain


def test_an_empty_final_does_not_block_the_turns_later_final():
    tr = aa.Transcript()
    assert tr.feed(turn("", end=True, order=3)) == []
    assert tr.handle(turn("Hello.", end=True, order=3)) == " Hello."


def test_an_empty_final_without_typed_words_is_certain():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("", end=True))
    assert not tr.uncertain


def test_a_shorter_final_is_uncertain_and_carries_nothing_to_the_next_turn():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("book flight now"))
    tr.feed(turn("book flight now"))
    tr.feed(turn("book flight now"))
    assert tr.segment.typed_ahead
    tr.feed(turn("Book.", end=True, order=0))
    assert tr.uncertain
    assert tr.segment.carry == []
    # The next turn's similar opening word is new speech, not a revision.
    assert tr.handle(turn("Flights are booked.", end=True, order=1)) == " Flights are booked."


def test_the_language_hint_is_none_for_detection_codes():
    for code in ("multi", "auto", "MULTI"):
        assert aa.language(code) is None
        assert "language_codes" not in query(aa.stream_url(aa.DEFAULT_URL, aa.DEFAULT_MODEL, code))
    assert aa.language("de-AT") == "de"


def test_the_last_provisional_word_is_not_typed_until_it_is_complete():
    tr = aa.Transcript(type_interim=True)
    tr.feed(turn("good mor"))
    assert tr.feed(turn("good mor")) == [(" good", False)]


# --- errors and the key ---


def test_an_error_message_ends_the_stream_with_its_reason():
    tr = aa.Transcript()
    event = {"type": "Error", "error_code": 3007, "error": "Input duration violation: 5 ms"}
    assert tr.feed(event) == []
    assert tr.error == "Input duration violation: 5 ms (3007)" and not tr.refused
    tr.feed({"type": "Error", "error_code": 3005, "error": "second"})
    assert tr.error.startswith("Input duration")  # the first one stays


@pytest.mark.parametrize(
    "event",
    [
        {"type": "Error", "error_code": 1008, "error": "Unauthorized Connection: Invalid API key"},
        {"type": "Error", "error": "Unauthorized Connection: API key is disabled"},
    ],
)
def test_an_authentication_error_sets_refused(event):
    tr = aa.Transcript()
    tr.feed(event)
    assert tr.refused and tr.error


def test_the_key_is_cut_from_error_texts():
    tr = aa.Transcript()
    tr.feed({"type": "Error", "error_code": 1, "error": f"bad {KEY} here"})
    assert KEY not in tr.error and "[redacted]" in tr.error
    assert aa.scrub("short secret", "short") == "[redacted] secret"
    assert KEY not in aa.scrub(f"x {KEY}", "")


def test_malformed_events_are_ignored():
    tr = aa.Transcript()
    for event in (None, [], "x", {}, {"type": "Turn"}, {"type": "Turn", "transcript": 5}):
        assert tr.feed(event) == []


def test_is_interim():
    assert aa.is_interim(turn("a"))
    assert not aa.is_interim(turn("a", end=True))
    assert not aa.is_interim({"type": "Begin"})
