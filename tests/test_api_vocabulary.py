"""The vocabulary sent with API requests (text.api_vocabulary, #86 step 3)."""

import os
import sys

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_final_api import URL, api  # noqa: E402,F401
from test_nemotron_pending import LOUD  # noqa: E402
from test_replacements_session import env  # noqa: E402,F401

from talktype import apikey  # noqa: E402
import talktype.app as t  # noqa: E402

MISTRAL = "https://api.mistral.ai/v1/audio/transcriptions"


def sent(api):  # noqa: F811
    t.transcribe_api(t.to_wav(LOUD))
    return api.requests[-1][1]


def test_off_by_default_no_terms_leave_the_machine(api, env):  # noqa: F811
    env.config.vocabulary = ["ONNX", "LiveKit"]
    data = sent(api)
    assert "prompt" not in data and "context_bias" not in data


def test_on_openai_gets_the_terms_as_its_prompt(api, env):  # noqa: F811
    env.config.vocabulary = ["ONNX", "LiveKit"]
    env.config.api_vocabulary = True
    assert sent(api)["prompt"] == "Glossary: ONNX, LiveKit."


def test_on_mistral_gets_them_as_context_bias(api, env):  # noqa: F811
    env.config.vocabulary = ["ONNX", "LiveKit"]
    env.config.api_vocabulary = True
    env.config.api_url = MISTRAL
    data = sent(api)
    assert data["context_bias"] == ["ONNX", "LiveKit"] and "prompt" not in data


def test_a_custom_server_gets_no_terms(api, env, monkeypatch):  # noqa: F811
    env.config.vocabulary = ["ONNX"]
    env.config.api_vocabulary = True
    env.config.api_url = "http://localhost:8002/transcribe"
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())  # no key, as for a local server
    assert sent(api) == {"language": env.config.language}
    env.config.language = "en-GB"  # faster-whisper, as whisper_server runs it, takes en (#139)
    assert sent(api) == {"language": "en"}


def test_the_start_up_lines_say_how_many_terms_go_to_the_api(api, env, capsys):  # noqa: F811
    env.config.vocabulary = ["ONNX", "LiveKit"]
    env.config.api_vocabulary = True
    env.config.stream = True
    env.config.stream_engine = "parakeet"
    env.config.stream_interval = 1.0
    t.print_banner()
    assert "API vocabulary: 2 terms as prompt" in capsys.readouterr().out


def test_the_start_up_lines_say_when_nothing_goes(api, env, capsys):  # noqa: F811
    env.config.stream = False
    env.config.api_vocabulary = True
    env.config.vocabulary = []
    t.print_banner()
    assert (
        "API vocabulary: none sent, text.vocabulary is empty" in capsys.readouterr().out
    )
    env.config.vocabulary = ["ONNX"]
    env.config.api_url = "http://localhost:8002/transcribe"
    t.print_banner()
    assert "custom server takes no hint" in capsys.readouterr().out


def test_no_start_up_line_while_off(api, env, capsys):  # noqa: F811
    env.config.stream = False
    env.config.vocabulary = ["ONNX"]
    t.print_banner()
    assert "API vocabulary" not in capsys.readouterr().out


def test_the_start_up_line_counts_terms_that_dont_fit():
    terms = [f"Term{i:03d}" for i in range(200)]
    line = t.api_vocabulary_line(
        "https://api.openai.com/v1/audio/transcriptions", terms
    )
    fit = int(line.split()[2])
    assert 0 < fit < 200
    assert line.endswith(f"the other {200 - fit} don't fit")


def test_the_start_up_lines_say_when_no_api_is_in_use(api, env, capsys):  # noqa: F811
    env.config.stream = False
    env.config.final_engine = "whisper"
    env.config.api_vocabulary = True
    env.config.vocabulary = ["ONNX"]
    t.print_banner()
    assert "API vocabulary: on, but no API is in use" in capsys.readouterr().out


def test_api_vocabulary_must_be_true_or_false(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t, "load_config_file", lambda: {"text": {"api_vocabulary": "yes"}}
    )
    with pytest.raises(SystemExit):
        t.parse_args()
    assert "text.api_vocabulary must be true or false" in capsys.readouterr().err
