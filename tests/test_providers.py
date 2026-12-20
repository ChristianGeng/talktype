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


# Rule 4: a cloud stream engine is keyed only at a host the provider names.


def resolved(name, **extra):
    return providers.resolve(layer(provider=name, **extra))


def only(name, **settings):
    return providers.resolve(
        {
            "providers": {name: {"api_key_env": "K", **settings}},
            "transcription": {"provider": name},
        }
    )


def test_a_realtime_url_on_the_engines_vendor_host_keys_that_engine():
    r = resolved("mistral")
    assert providers.stream_url(r, "mistral-realtime") == PROVIDERS["mistral"]["realtime_url"]


def test_a_realtime_url_of_one_vendor_does_not_key_another_engine():
    r = resolved("mistral")
    for engine in ("openai-realtime", "deepgram-realtime", "elevenlabs-realtime"):
        with pytest.raises(providers.ProviderError, match=engine):
            providers.stream_url(r, engine)


def test_a_vendor_api_host_keys_its_own_engine_at_the_default_url():
    r = resolved("openai")
    assert providers.stream_url(r, "openai-realtime").startswith("wss://api.openai.com/")
    for engine in ("mistral-realtime", "deepgram-realtime", "elevenlabs-realtime"):
        with pytest.raises(providers.ProviderError):
            providers.stream_url(r, engine)


def test_the_providers_name_decides_nothing_only_its_hosts_do():
    # named mistral, but its URL is a proxy: not Mistral's vendor
    r = only("mistral", api_url="https://proxy.example/v1/t")
    with pytest.raises(providers.ProviderError, match="mistral-realtime"):
        providers.stream_url(r, "mistral-realtime")
    # a proxy realtime_url keys the engine of the api_url's vendor
    r = only("p", api_url=MISTRAL_URL, realtime_url="wss://proxy.example/rt")
    assert providers.stream_url(r, "mistral-realtime") == "wss://proxy.example/rt"
    with pytest.raises(providers.ProviderError):
        providers.stream_url(r, "deepgram-realtime")
    # both hosts proxies: no cloud engine
    r = only("p", api_url="https://a.example/t", realtime_url="wss://b.example/rt")
    for engine in ("mistral-realtime", "openai-realtime"):
        with pytest.raises(providers.ProviderError):
            providers.stream_url(r, engine)


def test_a_url_set_separately_must_be_on_a_host_the_provider_names():
    r = resolved("mistral")
    own = "wss://api.mistral.ai/v1/other"
    assert providers.stream_url(r, "mistral-realtime", own) == own
    with pytest.raises(providers.ProviderError):
        providers.stream_url(r, "mistral-realtime", "wss://elsewhere.example/rt")


def test_the_error_names_provider_and_engine_never_a_value():
    r = resolved("openai")
    with pytest.raises(providers.ProviderError) as e:
        providers.stream_url(r, "deepgram-realtime")
    text = str(e.value)
    assert "openai" in text and "deepgram-realtime" in text and "realtime_url" in text
    assert "OPENAI_API_KEY" not in text


def test_a_stream_url_that_is_not_text_is_a_provider_error_not_a_crash():
    r = resolved("mistral")
    for own in (123, ["wss://api.mistral.ai/x"], True):
        with pytest.raises(providers.ProviderError, match="must be text"):
            providers.stream_url(r, "mistral-realtime", own)
    assert providers._host(123) == ""


def test_the_stream_check_is_by_host_not_port_or_scheme():
    r = only("p", api_url="https://proxy.example:8000/t", realtime_url="wss://proxy.example:8000/rt")
    own = "ws://proxy.example:9999/other"
    assert providers.stream_url(r, "mistral-realtime", own) == own


def test_a_profiles_explicit_url_over_a_base_provider_uses_no_provider():
    base = layer(provider="mistral")
    profile = {"transcription": {"api_url": "https://x.example/t", "api_key_env": "X_KEY"}}
    r = providers.resolve(base, profile)
    assert (r.selected, r.used) == ("mistral", None)
    out = r.config["transcription"]
    assert out["api_url"] == "https://x.example/t"
    assert out["api_key_env"] == "X_KEY" and "api_key_command" not in out
    assert "api_model" not in out
    assert providers.stream_url(r, "mistral-realtime") is None


def test_an_empty_own_stream_url_is_no_own_url_for_stream_url_itself():
    # The app keeps an explicit empty flag out of here; stream_url treats "" as unset.
    r = resolved("mistral")
    assert providers.stream_url(r, "mistral-realtime", "") == providers.stream_url(
        r, "mistral-realtime"
    )


def test_local_engines_and_no_provider_are_not_restricted():
    assert providers.stream_url(resolved("openai"), "whisper") is None
    base = {"transcription": {"api_key_env": "K"}}
    assert providers.stream_url(providers.resolve(base), "deepgram-realtime") is None
    # an explicit URL: the provider is not in use, as without a provider
    r = resolved("openai", api_url="https://x.example", api_key_env="K")
    assert r.used is None and providers.stream_url(r, "deepgram-realtime") is None


def test_the_resolution_names_the_provider_in_use():
    r = providers.resolve(layer(api_key_env="MINE"), {"transcription": {"provider": "openai"}})
    assert (r.selected, r.used, r.api_url) == ("openai", "openai", OPENAI_URL)
    assert "MINE" not in r.config["transcription"].values()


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


# #273 review: a key kept for the cloud stream goes to no batch host. When
# the command line makes the API the final engine (`--final-engine api`),
# resolve is asked with it and the url layer's own key rules again.
def _soniox_beside_unused_url():
    base = layer(
        provider="openai", api_url="https://batch.example.org/t", api_key_env="BATCH_KEY"
    )
    profile = {
        "transcription": {
            "stream_engine": "soniox-realtime",
            "final_engine": "whisper",
            "api_key_env": "SONIOX_API_KEY",
        }
    }
    return base, profile


def test_an_unused_url_keeps_the_stream_key():
    base, profile = _soniox_beside_unused_url()
    assert trans(base, profile)["api_key_env"] == "SONIOX_API_KEY"


def test_the_command_lines_api_final_engine_makes_the_url_called():
    base, profile = _soniox_beside_unused_url()
    out = providers.resolve(base, profile, final_engine="api").config["transcription"]
    assert out["api_url"] == "https://batch.example.org/t"
    assert out["api_key_env"] == "BATCH_KEY"  # the URL layer's, not the stream's


def test_the_final_engine_argument_changes_nothing_else():
    base, profile = _soniox_beside_unused_url()
    assert providers.resolve(base, profile, final_engine="whisper") == providers.resolve(
        base, profile
    )
