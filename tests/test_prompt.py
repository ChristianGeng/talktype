"""text.prompt (#192): a free-text prompt, sent only to the engines that take
one (OpenAI realtime and API, OpenAI-compatible APIs, the Whisper server,
local Whisper), never to Deepgram, ElevenLabs, Gemini or Mistral."""

import argparse
import os
import re
import urllib.parse
import sys
from pathlib import Path

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_deepgram_session import api as deepgram_api  # noqa: E402,F401
from test_elevenlabs_session import api as elevenlabs_api  # noqa: E402,F401
from test_final_api import api  # noqa: E402,F401
from test_hotwords import speech, whisper  # noqa: E402,F401
from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import env  # noqa: E402,F401

from talktype import apikey, apiprompt, capabilities, comparison  # noqa: E402
import talktype.app as t  # noqa: E402

CLEAN = "Technisches Diktat, saubere Zeichensetzung, ohne Füllwörter."
MISTRAL = "https://api.mistral.ai/v1/audio/transcriptions"
SERVER = "http://localhost:8002/transcribe"


def parse(monkeypatch, text, argv=()):
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    monkeypatch.setattr(t, "load_config_file", lambda: {"text": text})
    return t.parse_args()


def sent(api):  # noqa: F811
    t.transcribe_api(t.to_wav(LOUD))
    return api.requests[-1][1]


# --- the option ---


def test_no_prompt_by_default(monkeypatch):
    assert parse(monkeypatch, {}).prompt is None


def test_the_config_and_the_flag_set_it(monkeypatch):
    assert parse(monkeypatch, {"prompt": f"  {CLEAN}\n"}).prompt == CLEAN
    assert parse(monkeypatch, {}, ["--prompt", CLEAN]).prompt == CLEAN
    assert parse(monkeypatch, {"prompt": CLEAN}, ["--prompt", ""]).prompt is None
    assert parse(monkeypatch, {"prompt": "   "}).prompt is None


def test_a_prompt_must_be_text(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"prompt": 42})
    assert "text.prompt must be text" in capsys.readouterr().err


# --- the API after the stop and the retry ---


def test_openai_gets_the_prompt(api, env):  # noqa: F811
    env.config.prompt = CLEAN
    assert sent(api)["prompt"] == CLEAN


def test_openai_gets_the_vocabulary_then_the_prompt(api, env):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.vocabulary = ["ONNX", "LiveKit"]
    env.config.api_vocabulary = True
    assert sent(api)["prompt"] == "Glossary: ONNX, LiveKit. " + CLEAN


def test_without_a_prompt_the_request_is_as_before(api, env):  # noqa: F811
    assert "prompt" not in sent(api)
    env.config.prompt = None
    assert "prompt" not in sent(api)


def test_mistral_gets_no_prompt(api, env):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.api_url = MISTRAL
    assert "prompt" not in sent(api)


def test_the_whisper_server_gets_the_prompt(api, env, monkeypatch):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.api_url = SERVER
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())  # no key, as for a local server
    assert sent(api) == {"language": env.config.language, "prompt": CLEAN}


def test_the_server_without_a_prompt_is_as_before(api, env, monkeypatch):  # noqa: F811
    env.config.api_url = SERVER
    monkeypatch.setattr(t, "api_key", apikey.ApiKey())
    assert sent(api) == {"language": env.config.language}


# --- OpenAI realtime ---


def setup_event(conn):
    return next(
        e
        for e in conn.sent
        if isinstance(e, dict) and e.get("type") == "session.update"
    )


def transcription(realtime_api):  # noqa: F811
    t.RealtimeSession().finish()
    return setup_event(realtime_api.conn)["session"]["audio"]["input"]["transcription"]


def test_openai_realtime_gets_the_prompt(realtime_api):  # noqa: F811
    realtime_api.env.config.prompt = CLEAN
    assert transcription(realtime_api)["prompt"] == CLEAN


def test_openai_realtime_without_a_prompt_sends_none(realtime_api):  # noqa: F811
    assert "prompt" not in transcription(realtime_api)


def test_gpt_realtime_whisper_gets_no_prompt(realtime_api):  # noqa: F811
    realtime_api.env.config.prompt = CLEAN
    realtime_api.env.config.realtime_model = "gpt-realtime-whisper"
    assert "prompt" not in transcription(realtime_api)


# --- local Whisper ---


def test_local_whisper_gets_the_prompt_as_initial_prompt(whisper):  # noqa: F811
    t.config.prompt = CLEAN
    t.transcribe(speech())
    assert whisper.calls[-1]["initial_prompt"] == CLEAN


def test_local_whisper_without_a_prompt_gets_none(whisper):  # noqa: F811
    t.transcribe(speech())
    assert whisper.calls[-1]["initial_prompt"] is None


def test_every_whisper_call_but_the_streaming_pass_passes_the_prompt():
    source = Path(t.__file__).read_text(encoding="utf-8")
    calls = re.findall(r"whisper_model\.transcribe\((.*?)\n\s*\)", source, re.S)
    calls += re.findall(r"whisper_model\.transcribe\(([^\n]*)\)\n", source)
    streaming = [c for c in calls if "word_timestamps=True" in c]
    assert len(streaming) == 1 and "initial_prompt=" not in streaming[0]
    others = [c for c in calls if c not in streaming]
    assert len(others) >= 2
    for call in others:
        assert "initial_prompt=whisper_prompt()" in call, call


def test_the_whisper_server_passes_the_prompt_to_whisper():
    source = (Path(t.__file__).parent / "whisper_server.py").read_text(encoding="utf-8")
    assert "prompt: str = Form(None)" in source
    calls = re.findall(r"whisper\.transcribe\((.*?)\)\n", source, re.S)
    assert calls
    for call in calls:
        assert "initial_prompt=prompt or None" in call, call


# --- which engines take it ---


def test_capabilities_say_which_engines_take_a_prompt():
    takes = {name for name, entry in capabilities.ENTRIES.items() if entry.takes_prompt}
    assert takes == {
        "whisper",
        "openai-realtime",
        "openai-api",
        "openrouter-api",
        "compatible-api",
        "server-api",
    }


def test_the_comparison_table_has_a_prompt_column():
    assert "`text.prompt`" in comparison.COLUMNS
    rows = {name: comparison.row(entry) for name, entry in capabilities.ENTRIES.items()}
    column = comparison.COLUMNS.index("`text.prompt`")
    assert rows["openai-realtime"][column] == "yes"
    assert rows["deepgram-realtime"][column] == "no"


# --- the start-up line ---


def test_the_start_up_line_names_where_the_prompt_goes(api, env, capsys):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.stream = False
    t.print_banner()
    out = capsys.readouterr().out
    assert f"Prompt: {len(CLEAN)} characters to the API" in out
    assert CLEAN not in out  # the text itself stays out of the log


def test_the_start_up_line_says_when_no_engine_takes_it(api, env, capsys):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.stream = False
    env.config.api_url = MISTRAL
    t.print_banner()
    assert "Prompt: set, but no engine in use takes one" in capsys.readouterr().out


def test_the_start_up_line_says_when_it_is_cut(api, env, capsys):  # noqa: F811
    env.config.prompt = " ".join(f"word{i}" for i in range(300))
    env.config.stream = False
    t.print_banner()
    out = capsys.readouterr().out
    kept = len(apiprompt.clipped(env.config.prompt))
    assert f"to the API, cut to its last {kept} characters" in out


def test_no_start_up_line_without_a_prompt(api, env, capsys):  # noqa: F811
    env.config.stream = False
    t.print_banner()
    assert "Prompt:" not in capsys.readouterr().out


# --- not sent where no prompt is taken ---


def test_deepgram_stream_gets_no_prompt(deepgram_api):  # noqa: F811
    deepgram_api.env.config.prompt = CLEAN
    t.DeepgramRealtimeSession().finish()
    assert "Diktat" not in urllib.parse.unquote_plus(deepgram_api.opened[0][0])


def test_elevenlabs_stream_gets_no_prompt(elevenlabs_api):  # noqa: F811
    elevenlabs_api.env.config.prompt = CLEAN
    t.ElevenLabsRealtimeSession().finish()
    assert "Diktat" not in urllib.parse.unquote_plus(elevenlabs_api.opened[0][0])
    assert not any("Diktat" in str(m) for m in elevenlabs_api.conn.sent)


def test_the_vocabulary_line_says_when_the_prompt_leaves_no_room(api, env):  # noqa: F811
    env.config.prompt = "x" * apiprompt.PROMPT_CHARS
    line = t.api_vocabulary_line(env.config.api_url, ["ONNX"])
    assert line == "API vocabulary: none sent, text.prompt leaves no room for them"


# --- the prompt never comes back as text (review of #193) ---


def test_streaming_passes_get_no_prompt(whisper):  # noqa: F811
    t.config.prompt = CLEAN
    t.transcribe_partial(speech())
    assert whisper.calls[-1].get("initial_prompt") is None


def test_the_prompt_echoed_back_by_whisper_is_made_up(monkeypatch):
    monkeypatch.setattr(t, "config", argparse.Namespace(prompt=CLEAN), raising=False)
    assert t.made_up("Technisches Diktat, saubere Zeichensetzung.", hosted=False)
    assert not t.made_up("Bitte das Diktat prüfen.", hosted=False)
    # A hosted provider's answer is what was said (#155).
    assert not t.made_up("Technisches Diktat, saubere Zeichensetzung.", hosted=True)


def test_prompt_line_with_streaming_whisper_and_the_api(api, env, capsys):  # noqa: F811
    env.config.prompt = CLEAN
    env.config.api = None
    env.config.stream = True
    env.config.stream_engine = "whisper"
    env.config.final_engine = "api"
    assert t.prompt_line() == f"Prompt: {len(CLEAN)} characters to the API, Whisper"


def test_realtime_line_with_a_prompt_and_no_terms(realtime_api):  # noqa: F811
    realtime_api.env.config.prompt = CLEAN
    line = t.realtime_vocabulary_line([])
    assert line == "Realtime vocabulary: none sent, text.vocabulary is empty"
    assert transcription(realtime_api)["prompt"] == CLEAN
