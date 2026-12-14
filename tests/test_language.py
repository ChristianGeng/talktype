"""The dictation language on top of the profile (#139); no display needed."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from talktype import capabilities, language, profile_cli, usage

LOCAL = "transcription:\n  mode: local\n  streaming: true\n  stream_engine: whisper\n  language: en\n"
PROFILES = {
    "nemotron": "transcription:\n  stream_engine: nemotron\n",
    "parakeet": "transcription:\n  stream_engine: parakeet\n",
    "parakeet-whisper": "transcription:\n  stream_engine: parakeet\n  final_engine: whisper\n",
    "deepgram": "transcription:\n  stream_engine: deepgram-realtime\n",
    "mistral": "transcription:\n  stream_engine: mistral-realtime\n",
    "german": "transcription:\n  language: de\n",
    "broken": "transcription:\n  stream_engine: nope\n",
}


class Systemctl:
    """A fake subprocess.run: the service runs and restarts."""

    def __init__(self, running=True):
        self.running = running
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if "is-active" in cmd:
            state = "active" if self.running else "inactive"
            return subprocess.CompletedProcess(
                cmd, 0 if self.running else 3, state + "\n", ""
            )
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / ".config" / "talktype"
    (directory / "profiles").mkdir(parents=True)
    (directory / "config.yaml").write_text(LOCAL)
    for name, text in PROFILES.items():
        (directory / "profiles" / f"{name}.yaml").write_text(text)
    return directory


def use(home, name):
    link = home / "profile.yaml"
    link.unlink(missing_ok=True)
    os.symlink(f"profiles/{name}.yaml", link)


def setup(transcription):
    return capabilities.capabilities_for({"transcription": transcription})


# --- the module


@pytest.mark.parametrize(
    "given, stored",
    [
        ("de", "de"),
        ("DE", "de"),
        (" en ", "en"),
        ("en-GB", "en-GB"),
        ("EN_gb", "en-gb"),
        ("auto", "auto"),
        ("AUTO", "auto"),
        ("yue", "yue"),
    ],
)
def test_codes_are_normalised(given, stored):
    assert language.normalised(given) == stored


@pytest.mark.parametrize(
    "given", ["", "d", "deutsch", "en-", "../x", "de en", "1e", None, 3]
)
def test_other_values_are_refused(given):
    with pytest.raises(language.LanguageError):
        language.normalised(given)


def test_write_read_clear(tmp_path):
    assert language.read(tmp_path) is None
    language.write(tmp_path, "DE")
    assert (tmp_path / "language.yaml").read_text() == "language: de\n"
    assert language.read(tmp_path) == "de"
    language.write(tmp_path, "auto")
    assert language.read(tmp_path) == "auto"
    assert [p.name for p in tmp_path.iterdir()] == [
        "language.yaml"
    ]  # no temporary left
    language.clear(tmp_path)
    language.clear(tmp_path)  # twice is fine
    assert language.read(tmp_path) is None


@pytest.mark.parametrize(
    "text",
    [
        "- de\n",
        "language: [de]\n",
        "language: deutsch\n",
        "lang: de\n",
        "language: de\nother: 1\n",
        "language: [\n",
    ],
)
def test_a_bad_file_is_an_error(tmp_path, text):
    (tmp_path / "language.yaml").write_text(text)
    with pytest.raises(language.LanguageError, match="language.yaml"):
        language.read(tmp_path)


def test_an_empty_file_is_no_override(tmp_path):
    (tmp_path / "language.yaml").write_text("# nothing\n")
    assert language.read(tmp_path) is None


def test_apply_sets_or_unsets_the_language_and_changes_nothing_given():
    config = {"transcription": {"language": "en", "mode": "local"}, "ui": {}}
    assert language.apply(config, "de")["transcription"] == {
        "language": "de",
        "mode": "local",
    }
    assert language.apply(config, "auto")["transcription"] == {"mode": "local"}
    assert language.apply(config, None) == config
    assert config["transcription"]["language"] == "en"
    assert language.apply({}, "de") == {"transcription": {"language": "de"}}


def test_nemotron_takes_only_its_codes():
    nemotron = setup({"streaming": True, "stream_engine": "nemotron"})
    language.check(nemotron, "de")
    language.check(nemotron, "auto")
    with pytest.raises(language.LanguageError, match="Nemotron takes no 'yue'"):
        language.check(nemotron, "yue")
    offered, only = language.choices(nemotron)
    assert only and "de" in offered and "en" in offered and "yue" not in offered


def test_engines_that_take_any_code_accept_it_and_offer_common_ones():
    for transcription in (
        {"streaming": True, "stream_engine": "whisper"},
        {"streaming": True, "stream_engine": "mistral-realtime"},
        {"streaming": True, "stream_engine": "deepgram-realtime"},
        {"mode": "api", "api_url": "https://api.openai.com/v1/audio/transcriptions"},
    ):
        chosen = setup(transcription)
        language.check(chosen, "yue")
        language.check(chosen, "auto")
        offered, only = language.choices(chosen)
        assert not only and "de" in offered


def test_parakeet_accepts_a_language_that_has_no_effect():
    parakeet = setup({"streaming": True, "stream_engine": "parakeet"})
    language.check(parakeet, "de")
    assert "no effect: Parakeet detects the language itself" in language.notes(
        parakeet, "de"
    )
    # With Whisper's final pass the language does something.
    mixed = setup(
        {"streaming": True, "stream_engine": "parakeet", "final_engine": "whisper"}
    )
    assert language.notes(mixed, "de") == ["Parakeet ignores it"]


def test_deepgram_gets_multi_for_auto():
    deepgram = setup({"streaming": True, "stream_engine": "deepgram-realtime"})
    assert "Deepgram Nova-3 gets multi" in language.notes(deepgram, None)
    assert not any("multi" in n for n in language.notes(deepgram, "de"))


def test_numbers_need_a_fixed_language():
    whisper = setup({"streaming": True})
    assert language.notes(whisper, "de") == []
    assert language.notes(whisper, "fr") == []
    assert language.notes(whisper, None) == [
        "numbers as digits off: they need en, de, fr, es, pt, it or nl set"
    ]
    assert language.notes(whisper, "ja") == [
        "numbers as digits off: they need en, de, fr, es, pt, it or nl"
    ]
    assert language.notes(whisper, None, numbers=False) == []


def test_the_start_up_line():
    whisper = setup({"streaming": True})
    assert (
        language.line(whisper, "de", True)
        == "Language: de (set by talktype-profile language)"
    )
    assert language.line(whisper, "en", False) == "Language: en"
    assert language.line(None, None, False, numbers=False) == "Language: auto-detect"
    assert language.line(whisper, None, True) == (
        "Language: auto-detect (set by talktype-profile language; "
        "numbers as digits off: they need en, de, fr, es, pt, it or nl set)"
    )


# --- the config TalkType and talktype-usage read


def test_the_override_goes_on_top_of_the_profile(home):
    use(home, "german")
    assert usage.load_config(home, environ={})["transcription"]["language"] == "de"
    language.write(home, "en")
    assert usage.load_config(home, environ={})["transcription"]["language"] == "en"
    language.write(home, "auto")
    assert "language" not in usage.load_config(home, environ={})["transcription"]
    assert (
        usage.load_config(home, environ={}, with_language=False)["transcription"][
            "language"
        ]
        == "de"
    )


def test_no_profile_means_config_yaml_alone(home):
    language.write(home, "de")
    assert (
        usage.load_config(home, environ={"TALKTYPE_PROFILE": "none"})["transcription"][
            "language"
        ]
        == "en"
    )
    assert usage.load_config(home, environ={})["transcription"]["language"] == "de"


def test_a_bad_override_is_a_config_error(home):
    (home / "language.yaml").write_text("language: [de]\n")
    with pytest.raises(ValueError, match="language.yaml"):
        usage.load_config(home, environ={})


# --- talktype-profile language


def test_set_a_language_and_restart(home, capsys):
    systemctl = Systemctl()
    assert profile_cli.main(["language", "de"], run=systemctl) == 0
    assert language.read(home) == "de"
    assert capsys.readouterr().out == (
        "Language: de (set by talktype-profile language). TalkType restarted.\n"
    )
    assert systemctl.calls[-1] == ["systemctl", "--user", "try-restart", "talktype"]


def test_a_stopped_service_is_not_started(home, capsys):
    systemctl = Systemctl(running=False)
    assert profile_cli.main(["language", "de"], run=systemctl) == 0
    assert len(systemctl.calls) == 1
    assert "applies at the next start" in capsys.readouterr().out


def test_no_restart(home, capsys):
    systemctl = Systemctl()
    assert profile_cli.main(["language", "auto", "--no-restart"], run=systemctl) == 0
    assert systemctl.calls == []
    out = capsys.readouterr().out
    assert out.startswith(
        "Language: auto-detect (set by talktype-profile language; numbers as digits off"
    )
    assert language.read(home) == "auto"


def test_a_code_the_engine_cannot_take_is_refused_and_nothing_changes(home, capsys):
    use(home, "nemotron")
    language.write(home, "de")
    systemctl = Systemctl()
    assert profile_cli.main(["language", "yue"], run=systemctl) == 1
    assert "Nemotron takes no 'yue'" in capsys.readouterr().err
    assert language.read(home) == "de"
    assert systemctl.calls == []


def test_a_bad_code_is_refused(home, capsys):
    assert profile_cli.main(["language", "deutsch"], run=Systemctl()) == 1
    assert "not a language code" in capsys.readouterr().err
    assert language.read(home) is None


def test_a_config_with_unknown_engines_refuses(home, capsys):
    use(home, "broken")
    assert profile_cli.main(["language", "de"], run=Systemctl()) == 1
    assert "TalkType would not start" in capsys.readouterr().err
    assert language.read(home) is None


@pytest.mark.parametrize("word", ["none", "off", "NONE"])
def test_none_removes_the_override(home, capsys, word):
    use(home, "german")
    language.write(home, "en")
    assert profile_cli.main(["language", word, "--no-restart"], run=Systemctl()) == 0
    assert language.read(home) is None
    assert capsys.readouterr().out.startswith("Language: de. ")


def test_parakeet_says_no_effect(home, capsys):
    use(home, "parakeet")
    assert profile_cli.main(["language", "de", "--no-restart"], run=Systemctl()) == 0
    assert "no effect: Parakeet detects the language itself" in capsys.readouterr().out


def test_deepgram_auto_says_multi(home, capsys):
    use(home, "deepgram")
    assert profile_cli.main(["language", "auto", "--no-restart"], run=Systemctl()) == 0
    assert "Deepgram Nova-3 gets multi" in capsys.readouterr().out


def test_show_the_language(home, capsys):
    assert profile_cli.main(["language"], run=Systemctl()) == 0
    assert capsys.readouterr().out == "language: en\n"
    language.write(home, "de")
    assert profile_cli.main(["language"], run=Systemctl()) == 0
    assert (
        capsys.readouterr().out == "language: de (set by talktype-profile language)\n"
    )


def test_show_the_language_as_json_for_emacs(home, capsys):
    use(home, "nemotron")
    language.write(home, "de")
    assert profile_cli.main(["language", "--json"], run=Systemctl()) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["language"] == "de" and data["override"] == "de"
    assert (
        data["only"] is True
        and "de" in data["choices"]
        and "yue" not in data["choices"]
    )
    assert data["engines"] == ["Nemotron"]
    assert data["notes"] == []


def test_set_with_json(home, capsys):
    assert (
        profile_cli.main(["language", "de", "--json", "--no-restart"], run=Systemctl())
        == 0
    )
    data = json.loads(capsys.readouterr().out)
    assert data["language"] == "de" and data["restart"].startswith("Not restarted")


def test_the_listing_names_the_language(home, capsys):
    use(home, "german")
    assert profile_cli.main([], run=Systemctl()) == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        "active: german",
        "language: de",
    ]
    language.write(home, "auto")
    assert profile_cli.main(["--json"], run=Systemctl()) == 0
    data = json.loads(capsys.readouterr().out)["language"]
    assert data["language"] is None and data["override"] == "auto"


def test_the_listing_survives_a_bad_override(home, capsys):
    (home / "language.yaml").write_text("language: [de]\n")
    assert profile_cli.main([], run=Systemctl()) == 0
    assert "language: unknown (" in capsys.readouterr().out
    assert profile_cli.main(["language"], run=Systemctl()) == 1


def test_the_service_profile_counts_not_the_variable(home, capsys, monkeypatch):
    # conftest sets TALKTYPE_PROFILE=none; the service reads profile.yaml.
    use(home, "nemotron")
    assert os.environ["TALKTYPE_PROFILE"] == "none"
    assert profile_cli.main(["language", "yue"], run=Systemctl()) == 1


def test_a_profile_named_language_is_still_reachable_with_use(home, capsys):
    (home / "profiles" / "language.yaml").write_text("{}\n")
    assert profile_cli.main(["use", "language", "--no-restart"], run=Systemctl()) == 0
    assert profile_cli.active(home)[0] == "language"


def test_too_many_words_are_a_usage_error(home):
    with pytest.raises(SystemExit):
        profile_cli.main(["language", "de", "en"], run=Systemctl())
# --- review round 1 on #144


@pytest.fixture(autouse=True)
def every_extra_installed(monkeypatch):
    """The configured engines run, whatever extras this venv has."""
    monkeypatch.setattr(language, "installed", lambda extra: True)


def test_norwegian_survives_the_round_trip(tmp_path):
    # Devin review: `language: no` reads back as false.
    language.write(tmp_path, "no")
    assert language.read(tmp_path) == "no"
    language.write(tmp_path, "on")
    assert language.read(tmp_path) == "on"


def test_a_missing_extra_is_checked_as_the_fallback_runs(home, capsys, monkeypatch):
    # Devin review: without the nemotron extra, Whisper streams; yue is fine.
    use(home, "nemotron")
    monkeypatch.setattr(language, "installed", lambda extra: extra == "local")
    assert profile_cli.main(["language", "yue", "--no-restart"], run=Systemctl()) == 0
    assert language.read(home) == "yue"
    monkeypatch.setattr(language, "installed", lambda extra: True)
    assert profile_cli.main(["language", "yue", "--no-restart"], run=Systemctl()) == 1


def test_no_whisper_at_all_is_refused_as_talktype_would_not_start(
    home, capsys, monkeypatch
):
    monkeypatch.setattr(language, "installed", lambda extra: False)
    assert profile_cli.main(["language", "de"], run=Systemctl()) == 1
    assert "TalkType would not start" in capsys.readouterr().err


def test_a_transcription_that_is_no_mapping_keeps_the_listing(home, capsys):
    # Devin review: transcription: local raised AttributeError.
    (home / "config.yaml").write_text("transcription: local\n")
    assert profile_cli.main(["--json"], run=Systemctl()) == 0
    data = json.loads(capsys.readouterr().out)
    assert (
        data["profiles"]
        and "transcription must be a mapping" in data["language"]["error"]
    )
    assert profile_cli.main(["language", "de"], run=Systemctl()) == 1
    assert "transcription must be a mapping" in capsys.readouterr().err
    assert language.apply({"transcription": "local"}, "de") == {
        "transcription": "local"
    }


def test_a_stale_language_is_named_after_a_profile_switch(home, capsys):
    # Devin review: yue set for Whisper, then a Nemotron profile.
    assert profile_cli.main(["language", "yue", "--no-restart"], run=Systemctl()) == 0
    capsys.readouterr()
    assert profile_cli.main(["nemotron", "--no-restart"], run=Systemctl()) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Profile: nemotron. Not restarted: restart TalkType to apply it.",
        "Language: yue (set by talktype-profile language; Nemotron has no yue: "
        "it detects the language; numbers as digits off: they need "
        "en, de, fr, es, pt, it or nl)",
    ]


def test_a_profile_switch_without_a_set_language_says_nothing_more(home, capsys):
    assert profile_cli.main(["nemotron", "--no-restart"], run=Systemctl()) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1
def test_a_failed_restart_after_none_says_cleared(home, capsys):
    class Failing(Systemctl):
        def __call__(self, cmd, **kwargs):
            done = super().__call__(cmd, **kwargs)
            return (
                done
                if "is-active" in cmd
                else subprocess.CompletedProcess(cmd, 1, "", "")
            )

    assert profile_cli.main(["language", "none"], run=Failing()) == 1
    assert (
        "the language is cleared, but restarting TalkType failed"
        in capsys.readouterr().err
    )
    assert profile_cli.main(["language", "de"], run=Failing()) == 1
    assert "the language is set, but restarting" in capsys.readouterr().err


def test_a_switch_with_an_unreadable_language_file_says_so(home, capsys):
    # Claude review on #144: TalkType would stop with a config error.
    (home / "language.yaml").write_text("language: [de]\n")
    assert profile_cli.main(["nemotron", "--no-restart"], run=Systemctl()) == 0
    assert "language: unknown (" in capsys.readouterr().out.lower()


def test_regional_codes_are_accepted_for_every_engine_but_nemotrons_slots():
    # Whisper gets the base (app.whisper_language); Nemotron its base's slot.
    for transcription in (
        {"streaming": True},
        {"streaming": True, "stream_engine": "nemotron"},
        {"streaming": True, "stream_engine": "deepgram-realtime"},
    ):
        language.check(setup(transcription), "en-GB")


def test_a_stale_language_from_the_config_is_named_after_a_switch(home, capsys):
    # Local Devin review on #144: yue in config.yaml, no language.yaml.
    (home / "config.yaml").write_text(LOCAL.replace("language: en", "language: yue"))
    assert profile_cli.main(["nemotron", "--no-restart"], run=Systemctl()) == 0
    assert "Nemotron has no yue: it detects the language" in capsys.readouterr().out
def test_whisper_codes():
    assert language.whisper_code("en-GB") == "en"
    assert language.whisper_code("EN_gb") == "en"
    assert language.whisper_code("de") == "de"
    assert language.whisper_code(None) is None
    assert language.whisper_code("") is None
    # Deepgram's and Speechmatics' `multi` (and `auto`) mean detection, a
    # code faster-whisper refuses (Devin review on #205).
    for code in ("multi", "MULTI", "auto"):
        assert language.whisper_code(code) is None


def test_the_bundled_server_hands_faster_whisper_the_base_code():
    # Reviews on #144: the client sends en-GB as configured; whisper_server,
    # which is faster-whisper, takes it apart before both transcribe calls.
    source = (Path(language.__file__).parent / "whisper_server.py").read_text(
        encoding="utf-8"
    )
    normalised = source.index("language = languages.whisper_code(language)")
    assert all(i > normalised for i in _positions(source, "whisper.transcribe("))


def _positions(text, needle):
    found, i = [], text.find(needle)
    while i != -1:
        found.append(i)
        i = text.find(needle, i + 1)
    assert found
    return found


def test_describe_names_the_engines_that_lack_the_language():
    # Claude review on #144: a field, not the wording of a note.
    config = {"transcription": {"streaming": True, "stream_engine": "nemotron"}}
    assert language.describe(config, "yue")["stale"] == ["Nemotron"]
    assert language.describe(config, "de")["stale"] == []
    assert language.describe(config, "auto")["stale"] == []


def test_a_language_that_is_not_text_is_an_error_not_auto(home, capsys):
    # Local Devin review on #144: language: 5 crashes TalkType.
    (home / "config.yaml").write_text("transcription:\n  language: 5\n")
    assert profile_cli.main(["language"], run=Systemctl()) == 1
    assert "transcription.language must be text" in capsys.readouterr().out


@pytest.mark.parametrize("word", ["use", "list", "language"])
def test_command_words_are_no_language(home, capsys, word):
    assert profile_cli.main(["language", word], run=Systemctl()) == 1
    assert "not a language" in capsys.readouterr().err
    assert language.read(home) is None
def test_an_unquoted_no_in_the_config_stays_auto_detect(home, capsys):
    # Devin Review on #144: YAML reads `no` as false, which TalkType treats
    # as unset; the lookup Emacs runs must not fail on it.
    (home / "config.yaml").write_text("transcription:\n  language: no\n")
    assert profile_cli.main(["language", "--json"], run=Systemctl()) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["language"] is None and "error" not in data
    assert profile_cli.main(["language", "de", "--no-restart"], run=Systemctl()) == 0
