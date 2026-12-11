"""TalkType reads the profile on top of config.yaml (#89)."""

import os
import sys

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

BASE = """\
hotkeys:
  record: print
transcription:
  mode: local
  streaming: true
  stream_engine: nemotron
  language: en
replacements:
  onyx: onnx
"""

API = """\
transcription:
  mode: api
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_model: gpt-4o-transcribe
  api_key_command: gopass show -o aud/api/openai/openai_api_key
  streaming: false
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(BASE)
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "api.yaml").write_text(API)
    monkeypatch.setattr(t, "CONFIG_PATH", config)
    monkeypatch.setattr(t, "PROFILE_PATH", tmp_path / "profile.yaml")
    monkeypatch.setattr(t, "active_profile", None)
    monkeypatch.delenv("TALKTYPE_PROFILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return tmp_path


def test_without_a_profile_the_config_is_as_before(home):
    assert t.load_config_file()["transcription"]["mode"] == "local"
    assert t.active_profile is None


def test_a_linked_profile_goes_on_top(home):
    (home / "profile.yaml").symlink_to(home / "profiles" / "api.yaml")
    config = t.load_config_file()
    assert config["transcription"]["mode"] == "api"
    assert config["transcription"]["api_model"] == "gpt-4o-transcribe"
    assert config["transcription"]["language"] == "en"  # from config.yaml
    assert config["replacements"] == {"onyx": "onnx"}
    assert t.active_profile == "api"


def test_the_profile_reaches_the_parsed_arguments(home):
    (home / "profile.yaml").symlink_to(home / "profiles" / "api.yaml")
    args = t.parse_args()
    assert args.api == "https://api.openai.com/v1/audio/transcriptions"
    assert args.api_key_command == "gopass show -o aud/api/openai/openai_api_key"
    assert args.stream is False


def test_the_profile_flag_and_variable_choose_another_file(home, monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["talktype", "--profile", str(home / "profiles" / "api.yaml")]
    )
    assert t.load_config_file()["transcription"]["mode"] == "api"
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setenv("TALKTYPE_PROFILE", str(home / "profiles" / "api.yaml"))
    assert t.load_config_file()["transcription"]["mode"] == "api"


def test_profile_none_ignores_the_link(home, monkeypatch):
    (home / "profile.yaml").symlink_to(home / "profiles" / "api.yaml")
    monkeypatch.setattr(sys, "argv", ["talktype", "--profile", "none"])
    assert t.load_config_file()["transcription"]["mode"] == "local"
    assert t.active_profile is None


def test_a_named_profile_that_is_missing_stops(home, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["talktype", "--profile", str(home / "profiles" / "nope.yaml")]
    )
    with pytest.raises(SystemExit):
        t.load_config_file()
    assert "does not exist" in capsys.readouterr().out


def test_a_bad_profile_stops_with_a_config_error(home, capsys):
    (home / "profile.yaml").write_text("- not\n- a mapping\n")
    with pytest.raises(SystemExit):
        t.load_config_file()
    assert "Config error: profile" in capsys.readouterr().out


def test_the_start_up_lines_name_the_profile(home, monkeypatch, capsys):
    (home / "profile.yaml").symlink_to(home / "profiles" / "api.yaml")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Profile: api" in capsys.readouterr().out


def test_a_profile_in_a_folder_is_named_by_its_path(home, monkeypatch, capsys):
    # #129: profile.yaml -> profiles/api/openai.yaml starts as api/openai.
    (home / "profiles" / "api").mkdir()
    (home / "profiles" / "api" / "openai.yaml").write_text(API)
    (home / "profile.yaml").symlink_to("profiles/api/openai.yaml")
    assert t.load_config_file()["transcription"]["mode"] == "api"
    assert t.active_profile == "api/openai"
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Profile: api/openai" in capsys.readouterr().out
    # Named by its path, it is api/openai too.
    path = str(home / "profiles" / "api" / "openai.yaml")
    monkeypatch.setattr(sys, "argv", ["talktype", "--profile", path])
    t.load_config_file()
    assert t.active_profile == "api/openai"


def test_naming_the_missing_default_path_is_still_an_error(home, monkeypatch, capsys):
    # Reviews on #90: an explicitly named profile.yaml that is missing was ignored.
    monkeypatch.setattr(
        sys, "argv", ["talktype", "--profile", str(home / "profile.yaml")]
    )
    with pytest.raises(SystemExit):
        t.load_config_file()
    assert "does not exist" in capsys.readouterr().out


def test_an_empty_profile_option_wins_over_the_variable(home, monkeypatch):
    monkeypatch.setenv("TALKTYPE_PROFILE", str(home / "profiles" / "api.yaml"))
    monkeypatch.setattr(sys, "argv", ["talktype", "--profile", ""])
    assert t.load_config_file()["transcription"]["mode"] == "local"
    assert t.active_profile is None


def test_help_still_works_with_a_broken_profile(home, monkeypatch, capsys):
    (home / "profile.yaml").write_text("- broken\n")
    monkeypatch.setattr(sys, "argv", ["talktype", "--help"])
    assert t.load_config_file()["transcription"]["mode"] == "local"
    assert "Config error: profile" in capsys.readouterr().out


def test_an_empty_selected_profile_is_named(home):
    (home / "profiles" / "quiet.yaml").write_text("# nothing differs yet\n")
    (home / "profile.yaml").symlink_to(home / "profiles" / "quiet.yaml")
    assert t.load_config_file()["transcription"]["mode"] == "local"
    assert t.active_profile == "quiet"


# The language set by `talktype-profile language` (#139)


def test_language_yaml_goes_on_top_of_the_profile(home):
    (home / "profiles" / "german.yaml").write_text("transcription:\n  language: de\n")
    (home / "profile.yaml").symlink_to(home / "profiles" / "german.yaml")
    assert t.load_config_file()["transcription"]["language"] == "de"
    (home / "language.yaml").write_text("language: fr\n")
    assert t.load_config_file()["transcription"]["language"] == "fr"
    assert t.language_override == "fr"
    (home / "language.yaml").write_text("language: auto\n")
    assert "language" not in t.load_config_file()["transcription"]
    assert t.parse_args().language is None


def test_language_yaml_applies_without_a_profile_link(home):
    (home / "language.yaml").write_text("language: de\n")
    assert t.parse_args().language == "de"


def test_no_profile_reads_no_language_yaml(home, monkeypatch):
    (home / "language.yaml").write_text("language: de\n")
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    assert t.load_config_file()["transcription"]["language"] == "en"
    assert t.language_override is None


def test_a_bad_language_yaml_stops_with_a_config_error(home, capsys):
    (home / "language.yaml").write_text("language: deutsch\n")
    with pytest.raises(SystemExit):
        t.load_config_file()
    assert "Config error:" in capsys.readouterr().out


def test_the_start_up_lines_name_the_language(home, monkeypatch, capsys):
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Language: en\n" in capsys.readouterr().out
    (home / "language.yaml").write_text("language: de\n")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Language: de (set by talktype-profile language)\n" in capsys.readouterr().out
    (home / "language.yaml").write_text("language: auto\n")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert (
        "Language: auto-detect (set by talktype-profile language; "
        "numbers as digits off: they need en, de, fr, es, pt, it or nl set)\n"
    ) in capsys.readouterr().out


def test_the_language_flag_wins_and_is_not_called_an_override(home, monkeypatch, capsys):
    (home / "language.yaml").write_text("language: de\n")
    monkeypatch.setattr(sys, "argv", ["talktype", "--language", "en"])
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Language: en\n" in capsys.readouterr().out


def test_the_start_up_line_says_deepgram_gets_multi(home, monkeypatch, capsys):
    (home / "profiles" / "dg.yaml").write_text(
        "transcription:\n  stream_engine: deepgram-realtime\n  api_key_env: DG\n"
    )
    (home / "profile.yaml").symlink_to("profiles/dg.yaml")
    (home / "language.yaml").write_text("language: auto\n")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.print_banner()
    assert "Deepgram Nova-3 gets multi" in capsys.readouterr().out


def test_the_start_up_line_says_parakeet_ignores_it(home, monkeypatch, capsys):
    (home / "profiles" / "pk.yaml").write_text("transcription:\n  stream_engine: parakeet\n")
    (home / "profile.yaml").symlink_to("profiles/pk.yaml")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.config.final_engine = "parakeet"  # what resolve_engines makes of it
    t.print_banner()
    assert "Language: en (no effect: Parakeet detects the language itself)" in capsys.readouterr().out
def test_the_language_flag_equal_to_the_file_is_not_called_an_override(
    home, monkeypatch, capsys
):
    # Claude review on #144: --language de with language.yaml de.
    (home / "language.yaml").write_text("language: de\n")
    for argv in (
        ["talktype", "--language", "de"],
        ["talktype", "-l", "de"],
        ["talktype", "--language=de"],
        ["talktype", "--lang", "de"],  # argparse's abbreviation
        ["talktype", "-lde"],
    ):
        monkeypatch.setattr(sys, "argv", argv)
        monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
        t.print_banner()
        assert "Language: de\n" in capsys.readouterr().out


def test_the_start_up_line_says_when_nemotron_has_no_slot(home, monkeypatch, capsys):
    # Devin review on #144: yue set for Whisper, then a Nemotron profile.
    (home / "language.yaml").write_text("language: yue\n")
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)  # BASE: nemotron
    t.print_banner()
    assert "Nemotron has no yue: it detects the language" in capsys.readouterr().out
def test_the_retry_entry_is_the_api_with_final_engine_api(home, monkeypatch):
    # Local Devin review on #144: as capabilities_for decides it.
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    t.config.final_engine = "api"
    t.config.api_url = "https://api.deepgram.com/v1/listen"
    assert t.engines_in_use().retry.name == "deepgram-api"
    t.config.final_engine = "whisper"
    assert t.engines_in_use().retry.name == "whisper"
def test_whisper_gets_a_regional_codes_base(home, monkeypatch):
    # Reviews on #144: faster-whisper refuses en-GB, in every pass and the retry.
    monkeypatch.setattr(t, "config", t.parse_args(), raising=False)
    for given, sent in (("en-GB", "en"), ("de", "de"), (None, None), ("", None)):
        t.config.language = given
        assert t.whisper_language() == sent
    source = open(t.__file__, encoding="utf-8").read()
    assert "language=config.language" not in source.replace(
        "language=config.language)", ""
    )


# Providers, defined once (#130).

PROVIDER_CONFIG = (
    BASE
    + "providers:\n  mistral:\n"
    "    api_url: https://api.mistral.ai/v1/audio/transcriptions\n"
    "    api_key_command: gopass show -o api/mistral\n"
)


def test_a_provider_fills_the_settings_the_profile_leaves_out(home):
    (home / "config.yaml").write_text(PROVIDER_CONFIG)
    (home / "profile.yaml").write_text(
        "transcription:\n  mode: api\n  provider: mistral\n"
        "  api_model: voxtral-mini-latest\n"
    )
    trans = t.load_config_file()["transcription"]
    assert trans["api_url"] == "https://api.mistral.ai/v1/audio/transcriptions"
    assert trans["api_key_command"] == "gopass show -o api/mistral"


def test_a_provider_is_not_filled_with_profile_none(home, monkeypatch):
    (home / "config.yaml").write_text(PROVIDER_CONFIG)
    (home / "profile.yaml").write_text("transcription:\n  provider: mistral\n")
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    assert "api_url" not in t.load_config_file()["transcription"]
    monkeypatch.delenv("TALKTYPE_PROFILE")
    assert "api_url" in t.load_config_file()["transcription"]


def test_a_provider_named_in_config_yaml_is_filled_without_a_profile(home, monkeypatch):
    (home / "config.yaml").write_text(
        PROVIDER_CONFIG.replace("  mode: local\n", "  mode: local\n  provider: mistral\n")
    )
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    assert "api_url" in t.load_config_file()["transcription"]


def test_an_unknown_provider_stops_with_a_config_error(home, capsys):
    (home / "profile.yaml").write_text("transcription:\n  provider: nope\n")
    with pytest.raises(SystemExit):
        t.load_config_file()
    assert "Config error: unknown provider 'nope'" in capsys.readouterr().out


def test_help_still_works_with_an_unknown_provider(home, monkeypatch, capsys):
    (home / "profile.yaml").write_text("transcription:\n  provider: nope\n")
    monkeypatch.setattr(sys, "argv", ["talktype", "--help"])
    t.load_config_file()
    assert "unknown provider" in capsys.readouterr().out


STREAM_PROVIDER = (
    BASE.replace("  stream_engine: nemotron\n", "")
    + "providers:\n  mistral:\n"
    "    api_url: https://api.mistral.ai/v1/audio/transcriptions\n"
    "    api_key_command: gopass show -o api/mistral\n"
    "    realtime_url: wss://api.mistral.ai/v1/audio/transcriptions/realtime\n"
)
MISTRAL_WS = "wss://api.mistral.ai/v1/audio/transcriptions/realtime"


def test_realtime_url_follows_the_stream_engine_of_the_command_line(home, monkeypatch):
    (home / "config.yaml").write_text(STREAM_PROVIDER)
    (home / "profile.yaml").write_text("transcription:\n  provider: mistral\n")
    monkeypatch.setattr(sys, "argv", ["talktype", "--stream-engine", "mistral-realtime"])
    assert t.parse_args().mistral_realtime_url == MISTRAL_WS


def test_realtime_url_flag_and_config_key_win(home, monkeypatch):
    (home / "config.yaml").write_text(STREAM_PROVIDER)
    (home / "profile.yaml").write_text("transcription:\n  provider: mistral\n")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "talktype",
            "--stream-engine",
            "mistral-realtime",
            "--mistral-realtime-url",
            "wss://example.org/rt",
        ],
    )
    assert t.parse_args().mistral_realtime_url == "wss://example.org/rt"
    (home / "profile.yaml").write_text(
        "transcription:\n  provider: mistral\n"
        "  mistral_realtime_url: wss://own.example/rt\n"
    )
    monkeypatch.setattr(sys, "argv", ["talktype", "--stream-engine", "mistral-realtime"])
    assert t.parse_args().mistral_realtime_url == "wss://own.example/rt"


def test_the_api_flag_takes_the_providers_url_and_key_away(home, monkeypatch):
    (home / "config.yaml").write_text(STREAM_PROVIDER)
    (home / "profile.yaml").write_text("transcription:\n  mode: api\n  provider: mistral\n")
    args = t.parse_args()
    assert args.api_key_command == "gopass show -o api/mistral"
    monkeypatch.setattr(sys, "argv", ["talktype", "--api", "http://localhost:8002/t"])
    args = t.parse_args()
    assert args.api == "http://localhost:8002/t"
    assert args.api_key_command is None and args.api_url is None


def test_config_yamls_key_does_not_go_to_the_profiles_provider(home):
    (home / "config.yaml").write_text(
        STREAM_PROVIDER.replace("transcription:\n", "transcription:\n  api_key_env: OTHER_KEY\n")
        .replace("    api_key_command: gopass show -o api/mistral\n", "")
    )
    (home / "profile.yaml").write_text("transcription:\n  provider: mistral\n")
    trans = t.load_config_file()["transcription"]
    assert trans["api_url"].startswith("https://api.mistral.ai/")
    assert not trans.get("api_key_env")
