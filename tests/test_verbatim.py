"""text.verbatim (#188) in the app: the option and what the sessions and the
API requests send with it."""

import io
import os
import sys
import urllib.parse

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_deepgram_session import api as deepgram_api  # noqa: E402,F401
from test_elevenlabs_session import api as elevenlabs_api  # noqa: E402,F401
from test_elevenlabs_session import rest  # noqa: E402,F401
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import env  # noqa: E402,F401

import talktype.app as t  # noqa: E402


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def parse(monkeypatch, text, argv=()):
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    monkeypatch.setattr(t, "load_config_file", lambda: {"text": text})
    return t.parse_args()


def test_verbatim_is_on_by_default(monkeypatch):
    assert parse(monkeypatch, {}).verbatim is True


def test_the_config_and_the_flag_turn_it_off(monkeypatch):
    assert parse(monkeypatch, {"verbatim": False}).verbatim is False
    assert parse(monkeypatch, {}, ["--no-verbatim"]).verbatim is False
    assert parse(monkeypatch, {"verbatim": False}, ["--verbatim"]).verbatim is True


def test_verbatim_must_be_true_or_false(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"verbatim": "no"})
    assert "text.verbatim must be true or false" in capsys.readouterr().err


def test_elevenlabs_stream_asks_for_no_verbatim(elevenlabs_api):  # noqa: F811
    elevenlabs_api.env.config.verbatim = False
    t.ElevenLabsRealtimeSession().finish()
    assert query(elevenlabs_api.opened[0][0])["no_verbatim"] == "true"


def test_elevenlabs_stream_without_the_option_is_as_before(elevenlabs_api):  # noqa: F811
    t.ElevenLabsRealtimeSession().finish()
    assert "no_verbatim" not in query(elevenlabs_api.opened[0][0])


def test_deepgram_stream_asks_for_no_filler_words(deepgram_api):  # noqa: F811
    deepgram_api.env.config.verbatim = False
    t.DeepgramRealtimeSession().finish()
    assert query(deepgram_api.opened[0][0])["filler_words"] == "false"


def test_elevenlabs_retry_sends_no_verbatim(rest):  # noqa: F811
    t.config.verbatim = False
    t.transcribe_api(io.BytesIO(b"RIFF"), kind="retry")
    data = rest.calls[0][2]
    assert ("no_verbatim", "true") in data and ("tag_audio_events", "false") in data


def test_elevenlabs_retry_without_the_option_is_as_before(rest):  # noqa: F811
    t.transcribe_api(io.BytesIO(b"RIFF"), kind="retry")
    assert rest.calls[0][2] == [("model_id", "scribe_v2"), ("language_code", "en")]


from test_deepgram_session import rest as deepgram_rest  # noqa: E402,F401
from test_final_api import api  # noqa: E402,F401


def test_deepgram_retry_asks_for_no_filler_words(deepgram_rest):  # noqa: F811
    t.config.verbatim = False
    t.transcribe_api(io.BytesIO(b"RIFF"), kind="retry")
    assert query(deepgram_rest.calls[0][0])["filler_words"] == "false"


def test_deepgram_retry_without_the_option_is_as_before(deepgram_rest):  # noqa: F811
    t.transcribe_api(io.BytesIO(b"RIFF"), kind="retry")
    assert "filler_words" not in query(deepgram_rest.calls[0][0])


def test_the_start_up_line_names_the_switches_sent(api, env, capsys):  # noqa: F811
    env.config.verbatim = False
    env.config.stream = True
    env.config.stream_engine = "elevenlabs-realtime"
    env.config.api_url = "https://api.deepgram.com/v1/listen"
    assert t.verbatim_line() == "Verbatim: off: no_verbatim (stream), filler_words (API)"


def test_the_start_up_line_says_when_nothing_has_a_switch(api, env, capsys):  # noqa: F811
    env.config.verbatim = False
    env.config.stream = False  # final_engine api at OpenAI
    t.print_banner()
    out = capsys.readouterr().out
    assert "Verbatim: off, but no engine in use has a switch for it" in out


def test_no_start_up_line_while_verbatim(api, env, capsys):  # noqa: F811
    env.config.stream = False
    t.print_banner()
    assert "Verbatim" not in capsys.readouterr().out
