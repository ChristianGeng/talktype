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
    # URL and key travel together: an own api_url gets none of the key.
    assert "api_key_command" not in out
    assert "api_key_env" not in out


def test_an_own_url_in_the_profile_takes_the_config_providers_key_away():
    base = config(provider="mistral")
    profile = {"transcription": {"api_url": "http://localhost:9000/x"}}
    out = providers.apply(base, profile)["transcription"]
    assert out["api_url"] == "http://localhost:9000/x"
    assert "api_key_command" not in out and "api_key_env" not in out


def test_a_provider_the_profile_selects_does_not_get_config_yamls_key():
    base = config(api_key_env="OPENAI_API_KEY")
    nokey = {"providers": {"plain": {"api_url": "https://plain.example/v1"}}}
    profile = {"transcription": {"provider": "plain"}}
    out = providers.apply({**base, **nokey}, profile)["transcription"]
    assert out["api_url"] == "https://plain.example/v1"
    assert not out.get("api_key_env")
    # The provider's own key replaces it.
    out = providers.apply(base, {"transcription": {"provider": "mistral"}})[
        "transcription"
    ]
    assert not out.get("api_key_env")
    assert out["api_key_command"] == "gopass show -o api/mistral"


def test_a_key_in_the_selecting_profile_is_kept():
    base = config(api_key_env="OPENAI_API_KEY")
    profile = {"transcription": {"provider": "mistral", "api_key_command": "echo k"}}
    out = providers.apply(base, profile)["transcription"]
    assert out["api_key_command"] == "echo k"
    assert out["api_url"] == PROVIDERS["mistral"]["api_url"]


def test_a_key_in_the_selecting_config_yaml_is_kept():
    base = config(provider="mistral", api_key_env="MY_KEY")
    out = providers.apply(base, {"transcription": {"mode": "api"}})["transcription"]
    assert out["api_key_env"] == "MY_KEY"
    assert "api_key_command" not in out


def test_a_profile_selecting_another_provider_leaves_nothing_of_the_first():
    base = config(provider="openai", stream_engine="mistral-realtime")
    base["providers"]["openai"]["realtime_url"] = "wss://api.openai.com/rt"
    out = providers.apply(base, {"transcription": {"provider": "mistral"}})
    trans = out["transcription"]
    assert trans["api_url"] == PROVIDERS["mistral"]["api_url"]
    assert "api_key_env" not in trans
    assert trans["mistral_realtime_url"] == PROVIDERS["mistral"]["realtime_url"]


def test_resolve_names_what_the_provider_supplied():
    got = providers.resolve(config(provider="mistral", api_key_env="K", mode="api"))
    assert got.supplied == {"api_url", "api_model"}
    assert got.realtime_url == PROVIDERS["mistral"]["realtime_url"]
    got = providers.resolve(config(provider="mistral", stream_engine="mistral-realtime"))
    assert "mistral_realtime_url" in got.supplied


@pytest.mark.parametrize("name", [" mistral", "mistral ", "\tmistral"])
def test_padded_provider_names_are_errors(name):
    with pytest.raises(providers.ProviderError, match="spaces"):
        providers.apply({"providers": {name: {}}})
    with pytest.raises(providers.ProviderError, match="spaces"):
        providers.apply(config(provider=name))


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


def test_the_profile_listing_resolves_providers(tmp_path):
    from talktype import profile_cli

    write_config(tmp_path, yaml.safe_dump({"providers": PROVIDERS}))
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "p.yaml").write_text(
        "transcription:\n  provider: nope\n", encoding="utf-8"
    )
    (tmp_path / "profile.yaml").symlink_to("profiles/p.yaml")
    info = profile_cli.listing(tmp_path)["language"]
    assert "unknown provider 'nope'" in info["error"]
    (tmp_path / "profiles" / "p.yaml").write_text(
        "transcription:\n  provider: mistral\n", encoding="utf-8"
    )
    # No more provider error (a missing extra in the test environment may
    # still be one).
    info = profile_cli.listing(tmp_path)["language"]
    assert "provider" not in (info.get("error") or "")
