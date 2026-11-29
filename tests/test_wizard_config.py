"""The setup wizard keeps the config keys it doesn't ask (#78)."""

import copy

from talktype.wizard_config import updated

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
def test_a_kept_hotkey_equal_to_the_record_key_is_unbound():
    # Devin Review on #95: an undo key equal to the record key stops
    # TalkType from starting; a retry key would take its presses.
    from talktype.wizard_config import clashes

    existing = {
        "hotkeys": {"record": "f9", "undo": "F10", "retry": "f10", "recovery": "f11"}
    }
    assert clashes(existing, "f10") == ["undo", "retry"]
    config = updated(existing, answers())
    assert config["hotkeys"] == {
        "record": "f10",
        "undo": None,
        "retry": None,
        "recovery": "f11",
    }
    assert clashes({"hotkeys": None}, "f10") == clashes({}, "f10") == []


def test_shown_urls_hide_credentials():
    from talktype.wizard_config import shown

    assert shown("https://user:secret@api.example.com:8443/v1/x?key=abc") == (
        "https://api.example.com:8443/v1/x"
    )
    assert shown("http://[::1") == "(not a URL)"
def test_empty_default_sections_get_the_defaults():
    # Local Devin review on #95: "ui:" kept as null crashed TalkType's start.
    config = updated({"ui": None, "history": "500"}, answers())
    assert config["ui"] == {"minimal": False} and config["history"] == {"limit": 100}


def test_the_result_shares_nothing_with_defaults_or_answers():
    from talktype import wizard_config

    given = answers()
    config = updated({}, given)
    config["ui"]["minimal"] = True
    config["hotkeys"]["record"] = "x"
    assert wizard_config.DEFAULTS["ui"] == {"minimal": False}
    assert given["hotkeys"]["record"] == "f10"
OPENAI = {  # what the wizard answers for "OpenAI"
    "mode": "api",
    "api_url": "https://api.openai.com/v1/audio/transcriptions",
    "api_model": "whisper-1",
    "api_key_env": "OPENAI_API_KEY",
}


def test_the_same_provider_keeps_its_own_key_variable():
    # CodeRabbit on #95: choosing OpenAI again replaced WORK_OPENAI_KEY.
    existing = {
        "transcription": {
            "api_url": OPENAI["api_url"],
            "api_key_env": "WORK_OPENAI_KEY",
        }
    }
    trans = updated(existing, answers(**OPENAI))["transcription"]
    assert trans["api_key_env"] == "WORK_OPENAI_KEY"
    existing = {
        "transcription": {
            "api_url": OPENAI["api_url"],
            "api_key_command": "gopass show -o k",
        }
    }
    trans = updated(existing, answers(**OPENAI))["transcription"]
    assert trans["api_key_command"] == "gopass show -o k" and "api_key_env" not in trans


def test_the_same_provider_without_a_key_gets_the_wizards_variable():
    existing = {"transcription": {"api_url": OPENAI["api_url"]}}
    assert (
        updated(existing, answers(**OPENAI))["transcription"]["api_key_env"]
        == "OPENAI_API_KEY"
    )


def test_answers_without_transcription_are_fine():
    existing = {"transcription": {"api_key_env": "K"}}
    assert updated(existing, {"hotkeys": {"record": "f10"}})["transcription"] == {
        "api_key_env": "K"
    }
def test_non_mapping_sections_are_dropped():
    # Local Devin review on #95: a kept "recording: 60" crashed TalkType's
    # start; the old value stays in the backup.
    existing = {
        "recording": 60,
        "text": "on",
        "replacements": ["x"],
        "sounds": {"enabled": False},
    }
    config = updated(existing, answers())
    assert not {"recording", "text", "replacements"} & config.keys()
    assert config["sounds"] == {"enabled": False}  # not a section TalkType checks


def test_clashes_use_the_given_comparison():
    from talktype.wizard_config import clashes

    existing = {"hotkeys": {"undo": "XF86_Tools", "retry": "A"}}
    same = lambda a, b: a.lower().replace("_", "") == b.lower().replace("_", "")  # noqa: E731
    assert clashes(existing, "XF86Tools", same) == ["undo"]
    assert (
        updated(existing, answers(), same)["hotkeys"]["undo"] == "XF86_Tools"
    )  # f10 clashes with nothing
def test_dropped_names_the_sections_that_are_not_mappings():
    from talktype.wizard_config import dropped

    assert dropped({"recording": 60, "ui": None, "text": {}, "sounds": 1}) == [
        "ui",
        "recording",
    ]
    assert dropped("text") == dropped({}) == []


# Found by mutation testing (#107): each test kills a mutant that survived.


def test_the_same_provider_leaves_the_answers_unchanged():
    # updated() drops the wizard's api_key_env from its own copy of the
    # answers, not from the caller's nested transcription mapping.
    existing = {
        "transcription": {
            "api_url": OPENAI["api_url"],
            "api_key_env": "WORK_OPENAI_KEY",
        }
    }
    given = answers(**OPENAI)
    before = copy.deepcopy(given)
    updated(existing, given)
    assert given == before


def test_updated_unbinds_with_the_given_comparison():
    # updated() passes `same` on: XF86_Tools is the record key XF86Tools.
    same = lambda a, b: a.lower().replace("_", "") == b.lower().replace("_", "")  # noqa: E731
    existing = {"hotkeys": {"undo": "XF86_Tools"}}
    given = {"hotkeys": {"record": "XF86Tools"}}
    assert updated(existing, given, same)["hotkeys"]["undo"] is None


def test_clashes_of_a_config_that_is_not_a_mapping_are_none():
    from talktype.wizard_config import clashes

    assert clashes("text", "f10") == []


def test_shown_without_a_url_is_empty():
    from talktype.wizard_config import shown

    assert shown(None) == "" and shown("") == ""


def test_shown_strips_a_password_with_an_at_sign():
    # The host follows the last @; an @ in the password is part of it.
    from talktype.wizard_config import shown

    assert shown("https://user:p@ss@api.example.com/v1") == "https://api.example.com/v1"
