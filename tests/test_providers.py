"""Providers, defined once (#130); no display needed."""

import copy
import re
from pathlib import Path

import pytest
import yaml

from talktype import profiles, providers, usage

ROOT = Path(__file__).resolve().parent.parent
PROFILE_BLOCK = re.compile(
    r"```yaml\n# ~/\.config/talktype/profiles/(\S+)\.yaml.*?```", re.S
)

PROVIDERS = {
    "mistral": {
        "api_url": "https://api.mistral.ai/v1/audio/transcriptions",
        "api_key_command": "gopass show -o api/mistral",
        "api_model": "voxtral-mini-latest",
        "realtime_url": "wss://api.mistral.ai/v1/audio/transcriptions/realtime",
    },
    "openai": {
        "api_url": "https://api.openai.com/v1/audio/transcriptions",
        "api_key_env": "OPENAI_API_KEY",
    },
}


def config(**transcription):
    return {"providers": copy.deepcopy(PROVIDERS), "transcription": transcription}


def test_without_a_provider_the_config_is_unchanged():
    given = config(mode="api", api_url="http://localhost:8002/transcribe")
    assert providers.apply(given) == given


def test_a_provider_fills_its_settings():
    out = providers.apply(config(provider="mistral", mode="api"))["transcription"]
    assert out["api_url"] == PROVIDERS["mistral"]["api_url"]
    assert out["api_key_command"] == "gopass show -o api/mistral"
    assert out["api_model"] == "voxtral-mini-latest"
    assert out["mode"] == "api"


def test_the_given_config_is_not_changed():
    given = config(provider="mistral")
    before = copy.deepcopy(given)
    providers.apply(given)
    assert given == before


def test_keys_set_in_the_profile_win():
    out = providers.apply(
        config(provider="mistral", api_url="https://example.org/v1", api_model="m")
    )["transcription"]
    assert out["api_url"] == "https://example.org/v1"
    assert out["api_model"] == "m"
    assert out["api_key_command"] == "gopass show -o api/mistral"


def test_an_own_key_source_replaces_the_providers_not_adds_to_it():
    out = providers.apply(config(provider="mistral", api_key_env="MY_KEY"))
    assert out["transcription"]["api_key_env"] == "MY_KEY"
    assert "api_key_command" not in out["transcription"]
    out = providers.apply(config(provider="openai", api_key_command="echo k"))
    assert "api_key_env" not in out["transcription"]


@pytest.mark.parametrize(
    "engine, key",
    [
        ("openai-realtime", "realtime_url"),
        ("mistral-realtime", "mistral_realtime_url"),
        ("deepgram-realtime", "deepgram_realtime_url"),
        ("elevenlabs-realtime", "elevenlabs_realtime_url"),
    ],
)
def test_realtime_url_fills_the_stream_engines_own_key(engine, key):
    out = providers.apply(config(provider="mistral", stream_engine=engine))
    assert out["transcription"][key] == PROVIDERS["mistral"]["realtime_url"]


def test_realtime_url_is_not_used_by_other_engines():
    out = providers.apply(config(provider="mistral", stream_engine="nemotron"))
    assert not [k for k in out["transcription"] if "realtime_url" in k]
    out = providers.apply(config(provider="mistral"))
    assert not [k for k in out["transcription"] if "realtime_url" in k]


def test_a_realtime_url_set_in_the_profile_wins():
    out = providers.apply(
        config(
            provider="mistral",
            stream_engine="mistral-realtime",
            mistral_realtime_url="wss://example.org/rt",
        )
    )
    assert out["transcription"]["mistral_realtime_url"] == "wss://example.org/rt"


def test_an_unknown_provider_is_an_error_naming_the_choices():
    with pytest.raises(providers.ProviderError) as e:
        providers.apply(config(provider="mistrl"))
    assert "mistrl" in str(e.value)
    assert "mistral" in str(e.value) and "openai" in str(e.value)


def test_a_provider_without_any_defined():
    with pytest.raises(providers.ProviderError, match="none defined"):
        providers.apply({"transcription": {"provider": "x"}})


@pytest.mark.parametrize("value", [5, "", "  ", ["mistral"]])
def test_the_provider_name_must_be_text(value):
    with pytest.raises(providers.ProviderError, match="provider name"):
        providers.apply(config(provider=value))


@pytest.mark.parametrize(
    "bad",
    [
        ["not", "a", "mapping"],
        {"x": "text"},
        {"x": {"api_urls": "https://a"}},
        {"x": {"api_url": 5}},
        {"x": {"api_key_command": ["a"]}},
    ],
)
def test_invalid_providers_are_errors_even_unused(bad):
    with pytest.raises(providers.ProviderError):
        providers.apply({"providers": bad})


def test_messages_never_hold_a_key_value():
    secret = "gopass show -o SECRET-PATH"
    bad = {"x": {"api_key_command": secret, "api_urls": secret}}
    with pytest.raises(providers.ProviderError) as e:
        providers.apply({"providers": bad, "transcription": {"provider": "x"}})
    assert secret not in str(e.value) and "SECRET" not in str(e.value)
    typed = {"x": {"api_key_command": 5}}
    with pytest.raises(providers.ProviderError) as e:
        providers.apply({"providers": typed})
    assert "api_key_command" in str(e.value)


def test_providers_merge_across_config_and_profile():
    base = {"providers": {"mistral": {"api_url": "https://a", "api_model": "m"}}}
    profile = {
        "providers": {"mistral": {"api_url": "https://b"}},
        "transcription": {"provider": "mistral"},
    }
    out = providers.apply(profiles.merge(base, profile))["transcription"]
    assert (out["api_url"], out["api_model"]) == ("https://b", "m")


def sample_profiles():
    found = {}
    for path in ("README.md", "docs/providers.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        for m in PROFILE_BLOCK.finditer(text):
            block = m.group(0).removeprefix("```yaml\n").removesuffix("```")
            found[(path, m.group(1))] = yaml.safe_load(block)
    return found


def test_the_sample_profiles_merge_to_the_same_config_as_before():
    base = {"transcription": {"mode": "local", "api_key_command": "echo base"}}
    samples = sample_profiles()
    assert samples
    for (path, name), profile in samples.items():
        merged = profiles.merge(base, profile)
        assert providers.apply(merged) == merged, (path, name)
        assert providers.apply(profile) == profile, (path, name)


# talktype-profile and talktype-usage resolve it as the app does.


def write_config(tmp_path, text):
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")


def test_usage_load_config_fills_the_provider(tmp_path):
    write_config(
        tmp_path,
        yaml.safe_dump(
            {
                "providers": PROVIDERS,
                "transcription": {"provider": "mistral", "mode": "api"},
            }
        ),
    )
    out = usage.load_config(tmp_path, environ={"TALKTYPE_PROFILE": "none"})
    assert out["transcription"]["api_url"] == PROVIDERS["mistral"]["api_url"]
    out = usage.load_config(tmp_path, environ={}, with_language=False)
    assert out["transcription"]["api_key_command"] == "gopass show -o api/mistral"


def test_usage_load_config_takes_providers_from_the_profile(tmp_path):
    write_config(tmp_path, yaml.safe_dump({"providers": {"openai": PROVIDERS["openai"]}}))
    (tmp_path / "profile.yaml").write_text(
        yaml.safe_dump(
            {
                "providers": {"mistral": PROVIDERS["mistral"]},
                "transcription": {"provider": "mistral"},
            }
        ),
        encoding="utf-8",
    )
    out = usage.load_config(tmp_path, environ={})
    assert out["transcription"]["api_model"] == "voxtral-mini-latest"


def test_usage_load_config_refuses_an_unknown_provider(tmp_path):
    write_config(tmp_path, yaml.safe_dump({"transcription": {"provider": "nope"}}))
    with pytest.raises(ValueError, match="unknown provider 'nope'"):
        usage.load_config(tmp_path, environ={})
    with pytest.raises(ValueError, match="unknown provider"):
        usage.load_config(tmp_path, environ={}, profile="none")
