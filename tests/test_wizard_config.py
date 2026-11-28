"""The setup wizard keeps the config keys it doesn't ask (#78)."""

import copy

from wizard_config import updated

EXISTING = {
    "hotkeys": {
        "record": "print",
        "retry": "scroll_lock",
        "undo": "pause",
        "record_mode": "auto",
    },
    "transcription": {
        "mode": "local",
        "model": "base",
        "language": "en",
        "streaming": True,
        "stream_engine": "nemotron",
        "final_engine": "api",
        "api_url": "https://api.openai.com/v1/audio/transcriptions",
        "api_model": "gpt-4o-transcribe",
        "api_key_command": "gopass show -o work/openai",
    },
    "replacements": {"onyx": "onnx"},
    "text": {"numbers": True, "vocabulary": ["ONNX", "LiveKit"]},
    "sounds": {"enabled": False},
    "ui": {"minimal": True},
    "history": {"limit": 500},
}


def answers(**transcription):
    base = {"mode": "local", "model": "small", "language": "de"}
    return {"hotkeys": {"record": "f10"}, "transcription": base | transcription}


def test_keys_the_wizard_does_not_ask_stay():
    config = updated(EXISTING, answers())
    for section in ("replacements", "text", "sounds"):
        assert config[section] == EXISTING[section]
    assert config["hotkeys"] == {
        "record": "f10",
        "retry": "scroll_lock",
        "undo": "pause",
        "record_mode": "auto",
    }
    trans = config["transcription"]
    assert (trans["streaming"], trans["stream_engine"], trans["final_engine"]) == (
        True,
        "nemotron",
        "api",
    )


def test_the_answers_replace_what_they_ask():
    trans = updated(EXISTING, answers())["transcription"]
    assert (trans["mode"], trans["model"], trans["language"]) == (
        "local",
        "small",
        "de",
    )


def test_auto_detect_replaces_a_set_language():
    assert (
        updated(EXISTING, answers(language=None))["transcription"]["language"] is None
    )


def test_defaults_fill_only_what_is_unset():
    config = updated(EXISTING, answers())
    assert config["ui"] == {"minimal": True} and config["history"] == {"limit": 500}
    fresh = updated({}, answers())
    assert fresh["ui"] == {"minimal": False} and fresh["history"] == {"limit": 100}


def test_local_mode_keeps_the_api_settings_final_engine_api_uses():
    trans = updated(EXISTING, answers())["transcription"]
    assert trans["api_url"] == EXISTING["transcription"]["api_url"]
    assert trans["api_key_command"] == "gopass show -o work/openai"


def test_another_api_url_drops_the_old_providers_model_and_key():
    # The OpenAI key from gopass must never go to the new provider.
    groq = answers(
        mode="api",
        api_url="https://api.groq.com/openai/v1/audio/transcriptions",
        api_model="whisper-large-v3",
        api_key_env="GROQ_API_KEY",
    )
    trans = updated(EXISTING, groq)["transcription"]
    assert "api_key_command" not in trans
    assert (trans["api_model"], trans["api_key_env"]) == (
        "whisper-large-v3",
        "GROQ_API_KEY",
    )


def test_a_custom_url_gets_no_old_key():
    custom = answers(
        mode="api",
        api_url="https://asr.example.com/v1/audio/transcriptions",
        api_model="m",
    )
    trans = updated(EXISTING, custom)["transcription"]
    assert not {"api_key_command", "api_key_env"} & trans.keys()


def test_the_same_api_url_keeps_its_key():
    same = answers(
        mode="api", api_url=EXISTING["transcription"]["api_url"], api_model="whisper-1"
    )
    trans = updated(EXISTING, same)["transcription"]
    assert trans["api_key_command"] == "gopass show -o work/openai"
    assert trans["api_model"] == "whisper-1"


def test_empty_or_odd_configs_are_written_fresh():
    for existing in ({}, None, [], "text"):
        config = updated(existing, answers())
        assert config["hotkeys"] == {"record": "f10"}
        assert config["history"] == {"limit": 100}


def test_empty_sections_take_the_answers():
    # "hotkeys:" with nothing under it reads as None.
    config = updated({"hotkeys": None, "transcription": None}, answers())
    assert config["hotkeys"] == {"record": "f10"}
    assert config["transcription"]["model"] == "small"


def test_neither_argument_is_changed():
    existing, given = (
        copy.deepcopy(EXISTING),
        answers(mode="api", api_url="https://x.example/v1"),
    )
    before = copy.deepcopy(given)
    updated(existing, given)
    assert existing == EXISTING and given == before
