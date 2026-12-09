"""talktype.deepgram: Deepgram's URLs, messages and answers (#135), no network."""

import json
import urllib.parse

import pytest

from talktype import deepgram as d


def query(url):
    return urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)


def results(text, is_final=True, speech_final=False):
    return {
        "type": "Results",
        "is_final": is_final,
        "speech_final": speech_final,
        "channel": {
            "alternatives": [{"transcript": text, "confidence": 0.9, "words": []}]
        },
    }


METADATA = {"type": "Metadata", "request_id": "x", "duration": 6.4, "channels": 1}


# --- the streaming URL ---


def test_the_stream_url_carries_the_settings():
    url = d.stream_url(d.DEFAULT_URL, "nova-3", "en")
    assert url.startswith("wss://api.deepgram.com/v1/listen?")
    assert dict(query(url)) == {
        "model": "nova-3",
        "language": "en",
        "encoding": "linear16",
        "sample_rate": "16000",
        "channels": "1",
        "interim_results": "true",
        "smart_format": "true",
        "endpointing": "300",
        "utterance_end_ms": "1000",
    }


def test_no_language_is_nova_3_multilingual():
    assert (
        dict(query(d.stream_url(d.DEFAULT_URL, "nova-3", None)))["language"] == "multi"
    )
    assert dict(query(d.stream_url(d.DEFAULT_URL, "nova-3", "de")))["language"] == "de"


def test_the_url_may_change_the_defaults_but_not_the_audio_format():
    base = (
        d.DEFAULT_URL
        + "?endpointing=500&smart_format=false&sample_rate=8000&model=x&tag=me"
    )
    got = query(d.stream_url(base, "nova-3", "en"))
    assert dict(got)["endpointing"] == "500" and dict(got)["smart_format"] == "false"
    assert dict(got)["sample_rate"] == "16000" and dict(got)["model"] == "nova-3"
    assert ("tag", "me") in got
    assert [k for k, _ in got].count("sample_rate") == 1
    assert [k for k, _ in got].count("model") == 1


def test_keyterms_go_one_parameter_each_and_are_capped():
    terms = [f"Term {i}" for i in range(d.KEYTERMS + 5)]
    got = query(d.stream_url(d.DEFAULT_URL, "nova-3", "en", terms))
    assert [v for k, v in got if k == "keyterm"] == terms[: d.KEYTERMS]
    assert "keyterm=Term+0&" in d.stream_url(d.DEFAULT_URL, "nova-3", "en", terms)


def test_the_urls_own_keyterms_are_replaced():
    got = query(d.stream_url(d.DEFAULT_URL + "?keyterm=old", "nova-3", "en", ["new"]))
    assert [v for k, v in got if k == "keyterm"] == ["new"]


# --- messages ---


def test_audio_goes_in_binary_messages_of_at_most_one_second():
    pcm = bytes(range(256)) * 300  # 76800 bytes: 2.4 s
    messages = d.media(pcm)
    assert [len(m) for m in messages] == [32000, 32000, 12800]
    assert b"".join(messages) == pcm


def test_no_audio_is_no_message():
    # An empty binary message would end the stream.
    assert d.media(b"") == []


def test_close_stream():
    assert d.close_stream() == {"type": "CloseStream"}


# --- Transcript ---


def test_final_results_are_written_with_a_space_before_each():
    tr = d.Transcript()
    assert tr.feed(results("Hello there.")) == [(" Hello there.", False)]
    assert tr.feed(results("How are you?", speech_final=True)) == [
        (" How are you?", False)
    ]


def test_interim_results_are_not_written_but_kept_for_the_tail():
    tr = d.Transcript()
    assert tr.feed(results("Hello", is_final=False)) == []
    assert tr.interim == "Hello"
    assert tr.feed(results("Hello there", is_final=False)) == []
    assert tr.interim == "Hello there"
    assert tr.feed(results("Hello there.")) == [(" Hello there.", False)]
    assert tr.interim == ""


def test_speech_final_ends_no_turn():
    # Endpointing fires after 300 ms, within "twenty ... two".
    tr = d.Transcript()
    assert tr.feed(results("", speech_final=True)) == []
    assert tr.feed(results("")) == []


def test_keyterms_stop_at_the_character_budget():
    terms = ["a" * 400, "b" * 400, "c" * 300, "d"]
    assert d.keyterms_that_fit(terms) == ["a" * 400, "b" * 400]
    assert d.keyterms_that_fit(["x" * 1001]) == []
    assert d.keyterms_that_fit(["x" * 1000]) == ["x" * 1000]
    got = query(d.stream_url(d.DEFAULT_URL, "nova-3", "en", terms))
    assert [v for k, v in got if k == "keyterm"] == ["a" * 400, "b" * 400]
    got = query(d.listen_url("https://api.deepgram.com/v1/listen", None, "en", terms))
    assert [v for k, v in got if k == "keyterm"] == ["a" * 400, "b" * 400]


def test_utterance_end_ends_a_turn():
    tr = d.Transcript()
    event = {"type": "UtteranceEnd", "channel": [0, 1], "last_word_end": 4.3}
    assert tr.feed(event) == [("", True)]


def test_line_breaks_become_spaces():
    assert d.Transcript().handle(results("one\ntwo\r\x1b")) == " one two"


def test_a_result_without_alternatives_is_no_text():
    tr = d.Transcript()
    assert (
        tr.feed({"type": "Results", "is_final": True, "channel": {"alternatives": []}})
        == []
    )
    assert tr.feed({"type": "Results", "is_final": True}) == []
    assert tr.feed({"type": "Results", "is_final": True, "channel": "x"}) == []


def test_metadata_after_close_stream_ends_the_transcript():
    tr = d.Transcript()
    tr.handle(results("Before."))
    assert not tr.done()
    tr.committing()
    assert not tr.done()
    assert tr.handle(results("After.", speech_final=True)) == " After."
    tr.feed(METADATA)
    assert tr.done() and tr.error is None
    # Nothing after the end.
    assert tr.feed(results("Late.")) == []
    assert tr.feed({"type": "Error", "variant": "x", "description": "y"}) == []
    assert tr.error is None


def test_metadata_before_close_stream_ends_nothing():
    tr = d.Transcript()
    tr.feed(METADATA)
    assert not tr.done() and tr.error is None
    assert tr.handle(results("Still here.")) == " Still here."


def test_committing_after_the_end_keeps_it_ended():
    tr = d.Transcript()
    tr.committing()
    tr.feed(METADATA)
    tr.committing()
    assert tr.done()


def test_an_error_message_ends_the_session_with_its_description():
    tr = d.Transcript()
    tr.feed({"type": "Error", "variant": "SchemaError", "description": "bad\nmessage"})
    assert tr.error == "bad message (SchemaError)"
    tr.feed({"type": "Error", "description": "second"})
    assert tr.error == "bad message (SchemaError)"  # the first one stays


@pytest.mark.parametrize(
    "event,reason",
    [
        ({"type": "Error"}, "unknown error"),
        ({"type": "Error", "message": "legacy"}, "legacy"),
        (
            {
                "type": "Error",
                "description": "key 0123456789abcdef0123456789abcdef01234567 bad",
            },
            "key [redacted] bad",
        ),
    ],
)
def test_error_reasons(event, reason):
    tr = d.Transcript()
    tr.feed(event)
    assert tr.error == reason


def test_flush_writes_no_interim_result():
    tr = d.Transcript()
    tr.feed(results("maybe wrong", is_final=False))
    assert tr.flush() == ""


# --- the pre-recorded endpoint ---


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.deepgram.com/v1/listen", True),
        ("https://deepgram.com/v1/listen", True),
        ("https://api.eu.deepgram.com/v1/listen", True),
        ("https://deepgram.com.example.org/v1/listen", False),
        ("https://example.org/deepgram", False),
        ("https://api.openai.com/v1/audio/transcriptions", False),
        ("https://[::1", False),
        (None, False),
    ],
)
def test_is_deepgram(url, expected):
    assert d.is_deepgram(url) is expected


def test_the_listen_url_carries_model_language_and_smart_format():
    url = d.listen_url("https://api.deepgram.com/v1/listen", "nova-3", "de", ["ONNX"])
    assert dict(query(url)) == {
        "model": "nova-3",
        "language": "de",
        "smart_format": "true",
        "keyterm": "ONNX",
    }
    assert "encoding" not in url  # the WAV header says it


def test_the_listen_url_defaults_to_nova_3_multilingual():
    url = d.listen_url(
        "https://api.deepgram.com/v1/listen?smart_format=false", None, None
    )
    assert dict(query(url)) == {
        "smart_format": "false",
        "model": "nova-3",
        "language": "multi",
    }


@pytest.mark.parametrize(
    "body,message",
    [
        ('{"err_code": "X", "err_msg": "Bad model."}', "Bad model."),
        ('{"err_msg": "key 0123456789abcdef0123456789abcdef01234567"}', "key [redacted]"),
        ('{"err_msg": "' + "ab " * 70 + '"}', ("ab " * 40).strip()),
        ('{"err_msg": "user_0123456789abcdef0123456789abcdef01234567 denied"}', "user_[redacted] denied"),
        ('{"err_msg": 3}', ""),
        ("[1]", ""),
        ("not json", ""),
    ],
)
def test_error_message(body, message):
    assert d.error_message(body) == message


def test_the_pre_recorded_transcript():
    body = json.dumps(
        {
            "metadata": {},
            "results": {
                "channels": [{"alternatives": [{"transcript": "Hello\nthere."}]}]
            },
        }
    )
    assert d.transcript(body) == "Hello there."
    empty = {"results": {"channels": [{"alternatives": [{"transcript": ""}]}]}}
    assert d.transcript(json.dumps(empty)) == ""


@pytest.mark.parametrize(
    "body", ["not json", "{}", '{"results": {"channels": []}}', "[1]", '{"results": {"channels": [null]}}', '{"results": {"channels": [3]}}']
)
def test_an_answer_without_a_channel_is_an_error(body):
    with pytest.raises(ValueError, match="no transcript"):
        d.transcript(body)
