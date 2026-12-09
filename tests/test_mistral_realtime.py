"""mistral_realtime: Voxtral Realtime's protocol without the network (#132)."""

import base64

import pytest

from talktype import mistral_realtime as m


@pytest.mark.parametrize("ms", [80, 160, 480, 1120, 1200, 2400])
def test_the_delays_the_api_takes(ms):
    assert m.valid_delay(ms)


@pytest.mark.parametrize(
    "ms", [0, 40, 100, 1280, 2320, 2480, -80, True, 480.0, "480", None]
)
def test_delays_the_api_refuses(ms):
    assert not m.valid_delay(ms)


def test_the_default_delay_is_the_apis():
    assert m.DEFAULT_DELAY_MS == 480 and m.valid_delay(m.DEFAULT_DELAY_MS)


def test_the_model_goes_into_the_query():
    assert m.url(m.DEFAULT_URL, "voxtral-mini-transcribe-realtime-3") == (
        "wss://api.mistral.ai/v1/audio/transcriptions/realtime"
        "?model=voxtral-mini-transcribe-realtime-3"
    )


def test_other_query_parameters_stay_and_a_model_in_the_url_is_replaced():
    url = m.url("ws://localhost:9/rt?model=old&x=1", "new")
    assert url == "ws://localhost:9/rt?x=1&model=new"


def test_the_session_update_sets_format_and_delay():
    assert m.session_update(960) == {
        "type": "session.update",
        "session": {
            "audio_format": {"encoding": "pcm_s16le", "sample_rate": 16000},
            "target_streaming_delay_ms": 960,
        },
    }


def test_language_and_context_bias_only_when_given():
    session = m.session_update(480, "de", ["ONNX", "LiveKit"])["session"]
    assert session["language"] == "de"
    assert session["context_bias"] == ["ONNX", "LiveKit"]
    session = m.session_update(480, None, [])["session"]
    assert "language" not in session and "context_bias" not in session


def test_audio_goes_as_base64_in_messages_of_at_most_one_second():
    pcm = bytes(range(256)) * 200  # 51200 bytes: 1.6 s
    events = m.append(pcm)
    assert [e["type"] for e in events] == ["input_audio.append"] * 2
    parts = [base64.b64decode(e["audio"]) for e in events]
    assert [len(p) for p in parts] == [m.APPEND_BYTES, len(pcm) - m.APPEND_BYTES]
    assert b"".join(parts) == pcm
    assert m.APPEND_BYTES <= 262144  # the API's limit for one append


def test_no_audio_no_message():
    assert m.append(b"") == []


def test_the_end_of_the_audio():
    assert m.end() == {"type": "input_audio.end"}


def delta(text):
    return {"type": "transcription.text.delta", "text": text}


def done(text):
    return {"type": "transcription.done", "text": text, "model": "m", "language": None}


def test_deltas_are_written_as_they_arrive():
    tr = m.Transcript()
    assert tr.feed(delta("Please")) == [("Please", False)]
    assert tr.feed(delta(" send")) == [(" send", False)]
    assert tr.feed(delta(" ")) == [(" ", False)]
    assert tr.feed(delta("")) == []
    assert tr.text == "Please send "


def test_done_ends_the_transcript_and_adds_what_the_deltas_missed():
    tr = m.Transcript()
    tr.handle(delta("Hello"))
    tr.committing()
    assert not tr.done()
    assert tr.feed(done("Hello world.")) == [(" world.", True)]
    assert tr.done()


def test_done_matching_the_deltas_adds_nothing_but_ends_the_turn():
    tr = m.Transcript()
    tr.handle(delta("Please"))
    tr.handle(delta(" send 22."))
    assert tr.feed(done("Please send 22.")) == [("", True)]


def test_done_that_differs_leaves_the_deltas_as_written():
    tr = m.Transcript()
    tr.handle(delta("Hello word"))
    assert tr.feed(done("Hello world.")) == [("", True)]
    assert tr.text == "Hello word"


def test_done_without_deltas_writes_its_text():
    tr = m.Transcript()
    assert tr.feed(done(" Only this.")) == [("Only this.", True)]


def test_nothing_after_done():
    tr = m.Transcript()
    tr.handle(done("A."))
    assert tr.feed(delta(" late")) == [] and tr.feed(done("A. B.")) == []


def test_line_breaks_become_spaces():
    tr = m.Transcript()
    assert tr.handle(delta("ls\nrm")) == "ls rm"


@pytest.mark.parametrize(
    "event",
    [
        {"type": "session.created", "session": {}},
        {"type": "session.updated", "session": {}},
        {"type": "transcription.language", "audio_language": "en"},
        {"type": "something.new"},
    ],
)
def test_other_events_write_nothing(event):
    tr = m.Transcript()
    assert tr.feed(event) == [] and tr.error is None


def test_an_error_event_ends_the_session_with_its_message_and_code():
    tr = m.Transcript()
    tr.feed({"type": "error", "error": {"message": "Invalid delay", "code": 3001}})
    tr.feed({"type": "error", "error": {"message": "second", "code": 1}})
    assert tr.error == "Invalid delay (3001)"


def test_an_error_message_may_be_an_object_with_detail():
    tr = m.Transcript()
    tr.feed({"type": "error", "error": {"message": {"detail": "Bad audio"}, "code": 0}})
    assert tr.error == "Bad audio (0)"


def test_an_error_without_an_object_is_unknown():
    tr = m.Transcript()
    tr.feed({"type": "error", "error": "boom"})
    assert tr.error == "unknown error"


def test_anything_like_a_key_is_cut_from_an_error():
    tr = m.Transcript()
    key = "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    tr.feed({"type": "error", "error": {"message": f"Invalid key {key}", "code": 401}})
    assert key not in tr.error and tr.error == "Invalid key [redacted] (401)"


def test_flush_writes_nothing_as_every_delta_is_written():
    tr = m.Transcript()
    tr.handle(delta("Half"))
    assert tr.flush() == ""


def test_done_extending_the_last_word_written_adds_nothing():
    tr = m.Transcript()
    tr.handle(delta("Send the note "))
    assert tr.feed(done("Send the notebook tomorrow.")) == [("", True)]


def test_done_keeps_the_spaces_after_an_exact_prefix():
    tr = m.Transcript()
    tr.handle(delta("Send the note "))
    assert tr.feed(done("Send the note  tomorrow.")) == [(" tomorrow.", True)]


def test_done_after_deltas_ending_in_several_spaces_still_adds_its_rest():
    tr = m.Transcript()
    tr.handle(delta("Please send "))
    tr.handle(delta(" "))
    assert tr.feed(done("Please send 22.")) == [("22.", True)]


def test_an_error_after_done_ends_nothing():
    tr = m.Transcript()
    tr.committing()
    tr.handle(done("All."))
    tr.feed({"type": "error", "error": {"message": "late", "code": 1}})
    assert tr.error is None and tr.done()


def test_done_after_deltas_ending_in_a_space_adds_no_second_one():
    tr = m.Transcript()
    tr.handle(delta("Please"))
    tr.handle(delta(" send"))
    tr.handle(delta(" "))
    assert tr.feed(done("Please send 22.")) == [("22.", True)]


def test_control_characters_in_an_error_become_spaces():
    tr = m.Transcript()
    tr.feed({"type": "error", "error": {"message": "bad\x1b[2Jthing\n", "code": "x\x07"}})
    assert tr.error == "bad [2Jthing  (x )"


def test_done_before_the_end_of_the_audio_is_an_error_but_its_text_is_written():
    tr = m.Transcript()
    tr.handle(delta("Send the"))
    assert tr.feed(done("Send the report")) == [(" report", True)]
    assert tr.error == "the server ended the transcript before the audio"
    tr.committing()
    assert tr.done()  # nothing more to wait for


def test_done_after_the_end_of_the_audio_is_no_error():
    tr = m.Transcript()
    tr.committing()
    tr.feed(done("All of it."))
    assert tr.error is None and tr.done()


def test_a_key_in_the_error_code_is_cut_too():
    tr = m.Transcript()
    key = "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    tr.feed({"type": "error", "error": {"message": "bad", "code": key}})
    assert key not in tr.error
