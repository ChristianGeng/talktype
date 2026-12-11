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

MISTRAL_URL = "https://api.mistral.ai/v1/audio/transcriptions"
OPENAI_URL = "https://api.openai.com/v1/audio/transcriptions"
PROVIDERS = {
    "mistral": {
        "api_url": MISTRAL_URL,
        "api_key_command": "gopass show -o api/mistral",
        "api_model": "voxtral-mini-latest",
        "realtime_url": "wss://api.mistral.ai/v1/audio/transcriptions/realtime",
    },
    "openai": {"api_url": OPENAI_URL, "api_key_env": "OPENAI_API_KEY"},
}


def layer(**transcription):
    return {"providers": copy.deepcopy(PROVIDERS), "transcription": transcription}


def trans(base, profile=None):
    return providers.resolve(base, profile).config["transcription"]


# Without a provider, everything is as it was.


def test_without_a_provider_the_merge_is_unchanged():
    base = {"transcription": {"api_key_env": "BASE", "mode": "api"}}
    profile = {"transcription": {"api_url": "https://x.example/t"}}
    assert providers.apply(base, profile) == profiles.merge(base, profile)
    assert providers.resolve(base, profile).selected is None


def test_the_given_config_is_not_changed():
    base = layer(provider="mistral")
    before = copy.deepcopy(base)
    providers.resolve(base, {"transcription": {"api_url": "https://x.example"}})
    assert base == before


# Rule 2: the provider supplies URL, key source and model; nothing else's.


def test_a_provider_supplies_url_key_and_model():
    out = trans(layer(provider="mistral"))
    assert out["api_url"] == MISTRAL_URL
    assert out["api_key_command"] == "gopass show -o api/mistral"
    assert out["api_model"] == "voxtral-mini-latest"
    assert "api_key_env" not in out


def test_the_profiles_provider_wins_and_config_yamls_key_and_model_are_dropped():
    base = layer(provider="openai", api_key_env="OTHER", api_model="whisper-1")
    out = trans(base, {"transcription": {"provider": "mistral"}})
    assert out["api_url"] == MISTRAL_URL
    assert out["api_key_command"] == "gopass show -o api/mistral"
    assert "api_key_env" not in out
    assert out["api_model"] == "voxtral-mini-latest"


def test_a_key_set_directly_in_config_yaml_does_not_go_to_the_profiles_provider():
    base = layer(api_key_env="OPENAI_API_KEY")
    out = trans(base, {"transcription": {"provider": "mistral"}})
    assert "api_key_env" not in out


def test_a_key_set_in_the_selecting_layer_is_not_added_to_the_providers():
    out = trans(layer(provider="mistral", api_key_env="MINE"))
    assert out["api_key_command"] == "gopass show -o api/mistral"
    assert "api_key_env" not in out


def test_a_model_set_in_the_selecting_layer_wins():
    out = trans(layer(provider="mistral", api_model="mine"))
    assert out["api_model"] == "mine"
    base = layer(provider="openai")
    out = trans(base, {"transcription": {"provider": "mistral", "api_model": "mine"}})
    assert out["api_model"] == "mine"


def test_a_models_of_another_layer_is_not_kept_for_a_provider_without_one():
    base = layer(api_model="base-model")
    out = trans(base, {"transcription": {"provider": "openai"}})
    assert "api_model" not in out


def test_the_profile_may_define_providers_replacing_config_yamls_whole():
    base = {"providers": {"x": {"api_url": "https://a", "api_key_env": "A"}}}
    profile = {
        "providers": {"x": {"api_url": "https://b", "api_key_command": "cmd"}},
        "transcription": {"provider": "x"},
    }
    out = trans(base, profile)
    assert out["api_url"] == "https://b"
    assert out["api_key_command"] == "cmd" and "api_key_env" not in out


# Rule 1: an explicit URL: the key only from its own layer, no provider.


def test_a_profiles_own_url_gets_neither_url_nor_key_from_the_provider():
    out = trans(layer(provider="mistral"), {"transcription": {"api_url": "http://localhost:8002/t"}})
    assert out["api_url"] == "http://localhost:8002/t"
    assert "api_key_command" not in out and "api_key_env" not in out
    assert "api_model" not in out or out["api_model"] != "voxtral-mini-latest"


def test_a_profiles_url_takes_config_yamls_key_away():
    base = layer(api_key_env="BASE_KEY")
    profile = {"transcription": {"provider": "mistral", "api_url": "https://proxy.example/x"}}
    assert "api_key_env" not in trans(base, profile)


def test_a_profiles_url_with_its_own_key_keeps_that_key_only():
    base = layer(provider="openai", api_key_env="BASE_KEY")
    profile = {"transcription": {"api_url": "https://proxy.example/x", "api_key_command": "mine"}}
    out = trans(base, profile)
    assert out["api_key_command"] == "mine" and "api_key_env" not in out


def test_config_yamls_url_wins_over_a_provider_selected_by_the_profile():
    # A key-only inheritance path: URL from config.yaml, provider from the profile.
    base = layer(api_url="https://proxy.example/x", api_key_env="PROXY_KEY")
    out = trans(base, {"transcription": {"provider": "mistral"}})
    assert out["api_url"] == "https://proxy.example/x"
    assert out["api_key_env"] == "PROXY_KEY"
    assert "api_key_command" not in out


def test_a_profile_key_does_not_go_with_config_yamls_url():
    base = layer(api_url="https://proxy.example/x", api_key_env="PROXY_KEY")
    out = trans(base, {"transcription": {"provider": "mistral", "api_key_command": "profile-key"}})
    assert out["api_url"] == "https://proxy.example/x"
    assert out["api_key_env"] == "PROXY_KEY" and "api_key_command" not in out


def test_the_profiles_url_is_the_more_specific_one():
    base = layer(api_url="https://base.example", api_key_env="BASE_KEY")
    profile = {"transcription": {"api_url": "https://profile.example", "provider": "openai"}}
    out = trans(base, profile)
    assert out["api_url"] == "https://profile.example"
    assert "api_key_env" not in out


def test_two_key_sources_never_end_up_together():
    base = layer(provider="openai")  # supplies api_key_env
    profile = {"transcription": {"provider": "mistral", "api_key_env": "MINE"}}
    out = trans(base, profile)
    assert ("api_key_env" in out) != ("api_key_command" in out)


# Rule 3: a definition has api_url and exactly one key source.


@pytest.mark.parametrize(
    "definition, message",
    [
        ({"api_key_env": "K"}, "providers.p.api_url is missing"),
        ({"api_url": "https://a"}, "providers.p needs exactly one of"),
        (
            {"api_url": "https://a", "api_key_env": "K", "api_key_command": "c"},
            "providers.p needs exactly one of",
        ),
        ({"api_url": "https://a", "api_key_env": "K", "extra": "x"}, "providers.p.extra"),
        ({"api_url": "https://a", "api_key_env": 5}, "providers.p.api_key_env must be text"),
    ],
)
def test_invalid_definitions_are_errors_even_unused(definition, message):
    with pytest.raises(providers.ProviderError, match=re.escape(message)):
        providers.resolve({"providers": {"p": definition}})


def test_messages_never_hold_a_value():
    secret = "hunter2-secret-command"
    bad = {"api_url": "https://a", "api_key_command": secret, "api_key_env": "ENV_SECRET"}
    with pytest.raises(providers.ProviderError) as e:
        providers.resolve({"providers": {"p": bad}})
    assert secret not in str(e.value) and "ENV_SECRET" not in str(e.value)
    with pytest.raises(providers.ProviderError) as e:
        providers.resolve({"providers": {"p": {"api_url": "https://a", "api_key_env": 3}}})
    assert "https://a" not in str(e.value)


def test_providers_must_be_a_mapping_of_mappings():
    for bad in ("x", ["a"], {"p": "x"}, {1: {"api_url": "u"}}):
        with pytest.raises(providers.ProviderError):
            providers.resolve({"providers": bad})


# Names: unknown, padded, wrong type.


def test_an_unknown_provider_is_an_error_naming_the_choices():
    with pytest.raises(providers.ProviderError, match="unknown provider 'nope'.*mistral, openai"):
        providers.resolve(layer(provider="nope"))
    with pytest.raises(providers.ProviderError, match="none defined"):
        providers.resolve({"transcription": {"provider": "nope"}})


def test_an_unknown_provider_is_an_error_even_if_a_url_makes_it_unused():
    with pytest.raises(providers.ProviderError, match="unknown provider"):
        providers.resolve(layer(provider="nope", api_url="https://x.example"))


@pytest.mark.parametrize("name", [" mistral", "mistral ", " "])
def test_padded_names_are_errors_in_definitions_and_selections(name):
    with pytest.raises(providers.ProviderError):
        providers.resolve({"providers": {name: PROVIDERS["openai"]}})
    with pytest.raises(providers.ProviderError):
        providers.resolve(layer(provider=name))


@pytest.mark.parametrize("value", [5, ["mistral"], ""])
def test_the_provider_name_must_be_text(value):
    with pytest.raises(providers.ProviderError, match="must be a provider name"):
        providers.resolve(layer(provider=value))


# Rule 4: the key for a cloud stream engine.


def resolved(name, **extra):
    return providers.resolve(layer(provider=name, **extra))


def test_a_provider_with_a_realtime_url_may_key_its_stream_engine():
    r = resolved("mistral")
    assert r.realtime_url == PROVIDERS["mistral"]["realtime_url"]
    assert providers.key_for_stream(r, "mistral-realtime", False)
    assert providers.key_for_stream(r, "deepgram-realtime", False)  # the URL is the provider's


def test_a_vendor_may_key_its_own_engine_only():
    r = resolved("openai")
    assert r.realtime_url is None
    assert providers.key_for_stream(r, "openai-realtime", False)
    for engine in ("mistral-realtime", "deepgram-realtime", "elevenlabs-realtime"):
        assert not providers.key_for_stream(r, engine, False)


def test_a_url_set_separately_gets_no_provider_key():
    assert not providers.key_for_stream(resolved("mistral"), "mistral-realtime", True)
    assert not providers.key_for_stream(resolved("openai"), "openai-realtime", True)


def test_local_engines_and_no_provider_are_not_restricted():
    assert providers.key_for_stream(resolved("openai"), "whisper", False)
    base = {"transcription": {"api_key_env": "K"}}
    assert providers.key_for_stream(providers.resolve(base), "deepgram-realtime", True)
    # an explicit URL: the provider is not in use
    r = resolved("openai", api_url="https://x.example", api_key_env="K")
    assert r.used is None and providers.key_for_stream(r, "deepgram-realtime", False)


def test_the_resolution_names_the_own_keys():
    r = providers.resolve(layer(api_key_env="MINE"), {"transcription": {"provider": "openai"}})
    assert r.own_keys == {"api_key_env": "MINE"}
    assert (r.selected, r.used) == ("openai", "openai")


# The sample profiles in README.md and docs/providers.md are unchanged.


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
        assert providers.apply(base, profile) == merged, (path, name)
        assert providers.apply(profile) == profile, (path, name)


def test_the_readme_provider_sample_resolves_by_the_rule():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```yaml\n# config.yaml\nproviders:.*?```", text, re.S)
    assert blocks
    config = yaml.safe_load(blocks[0].removeprefix("```yaml\n").removesuffix("```"))
    out = trans(config, {"transcription": {"mode": "api", "provider": "mistral"}})
    assert out["api_url"].startswith("https://api.mistral.ai/")
    assert out["api_key_command"]


# talktype-profile and talktype-usage resolve it as the app does.


def write_config(tmp_path, text):
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")


def test_usage_load_config_fills_the_provider(tmp_path):
    write_config(
        tmp_path,
        yaml.safe_dump(
            {"providers": PROVIDERS, "transcription": {"provider": "mistral", "mode": "api"}}
        ),
    )
    out = usage.load_config(tmp_path, environ={"TALKTYPE_PROFILE": "none"})
    assert out["transcription"]["api_url"] == MISTRAL_URL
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
    info = profile_cli.listing(tmp_path)["language"]
    assert "provider" not in (info.get("error") or "")
