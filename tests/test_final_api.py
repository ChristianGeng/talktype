"""Stream locally, use the API for retry and the end (#91)."""

import argparse
import os
import sys

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_nemotron_pending import LOUD, QUIET, PendingHistory, no_speech, run  # noqa: E402,F401
from test_replacements_session import ChunkStream, env  # noqa: E402,F401

import apikey  # noqa: E402
import talktype as t  # noqa: E402

URL = "https://api.openai.com/v1/audio/transcriptions"
SECRET = "sk-test-0123456789"


class Response:
    status_code = 200

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return {"text": self.text}


@pytest.fixture
def api(env, monkeypatch):  # noqa: F811
    """final_engine api with a fake OpenAI endpoint; returns what it received."""
    env.config.final_engine = "api"
    env.config.api_url = URL
    env.config.api_model = "gpt-4o-transcribe"
    env.config.api = None
    monkeypatch.setenv("TT_TEST_KEY", SECRET)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_TEST_KEY"))
    calls = argparse.Namespace(requests=[], answer="hello from the API")

    def post(url, files, data, timeout, auth=None):
        request = argparse.Namespace(headers={})
        if auth:
            auth(request)
        calls.requests.append((url, data, request.headers))
        return Response(calls.answer)

    monkeypatch.setattr(t.requests, "post", post)
    return calls


def test_nemotron_hearing_no_words_asks_the_api(run, api, env):  # noqa: F811
    result = run(LOUD)  # Nemotron decodes nothing
    assert len(api.requests) == 1
    url, data, headers = api.requests[0]
    assert url == URL and data["model"] == "gpt-4o-transcribe"
    assert headers == {"Authorization": f"Bearer {SECRET}"}
    assert env.pasted == [" hello from the API"]
    assert result.history.pending is None  # written: nothing left to retry
    assert no_speech(result.shown) == []


def test_nemotron_with_words_makes_no_api_call(run, api, env):  # noqa: F811
    run(LOUD, [" hello world"])
    assert api.requests == []


def test_silence_makes_no_api_call(run, api, env):  # noqa: F811
    result = run(QUIET)
    assert api.requests == []
    assert no_speech(result.shown)[0].startswith("too quiet")


def test_an_empty_api_answer_keeps_the_recording_for_retry(run, api, env):  # noqa: F811
    api.answer = ""
    result = run(LOUD)
    assert len(api.requests) == 1
    assert result.history.pending is not None
    assert env.pasted == []


def test_retry_goes_to_the_api(run, api, env, monkeypatch):  # noqa: F811
    api.answer = ""
    result = run(LOUD)  # kept for retry
    api.answer = "second try"
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock")
    assert len(api.requests) == 2
    assert env.pasted == [" second try"]
    assert result.history.pending is None


@pytest.mark.parametrize("engine", ["whisper", "parakeet"])
def test_the_final_pass_after_whisper_or_parakeet_streaming_goes_to_the_api(
    api, env, monkeypatch, engine
):
    env.config.stream_engine = engine
    monkeypatch.setattr(t, "history", PendingHistory())
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    api.answer = "hello world again"
    t.transcribe_and_paste(LOUD)  # no streaming session: the final pass alone
    assert len(api.requests) == 1
    assert env.pasted == [" hello world again"]


def test_the_api_url_is_read_without_mode_api(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {
            "transcription": {"mode": "local", "final_engine": "api", "api_url": URL}
        },
    )
    args = t.parse_args()
    assert args.api is None and args.api_url == URL and args.final_engine == "api"


def test_the_start_up_lines_say_where_the_final_pass_goes(api, env, capsys):
    env.config.stream = True
    env.config.stream_engine = "nemotron"
    env.config.stream_interval = 1.0
    t.print_banner()
    assert f"Final pass: API gpt-4o-transcribe ({URL})" in capsys.readouterr().out


def test_mode_api_is_unchanged(api, env):
    env.config.api = URL
    env.config.final_engine = "whisper"
    assert t.uses_api_after_stop() and t.api_endpoint() == URL
