"""API providers, defined once (#130).

`providers:` in config.yaml (or a profile) names each provider's connection
settings; `transcription.provider: NAME` then fills them in, so a key or
URL changes in one place:

    providers:
      mistral:
        api_url: https://api.mistral.ai/v1/audio/transcriptions
        api_key_command: gopass show -o api/mistral
        api_model: voxtral-mini-latest
        realtime_url: wss://api.mistral.ai/v1/audio/transcriptions/realtime

One rule: an endpoint (URL + key source + model) comes from exactly one
place, so a key never reaches a host that place didn't name.

1. An `api_url` given explicitly wins, the profile's over config.yaml's
   (`--api` over both, in the app). Its key source comes from the same
   layer only; no key there means no key. Providers add nothing.
2. Else the selected provider (the profile's over config.yaml's) supplies
   URL, key source and model; key sources and models of other layers are
   dropped (a model set in the selecting layer wins).
3. A provider has an `api_url` and exactly one key source.
4. A cloud stream engine gets the provider's key only if the provider has a
   `realtime_url` or is that engine's vendor (`key_for_stream`).

Without any `transcription.provider` the config is merged as it always was.
`resolve` runs before the language file, in the app and in
`usage.load_config` alike, so `talktype-profile` and `talktype-usage` see
what TalkType runs with.

Messages name the provider and the keys, never a value (a key command may
hold a secret). No app, audio or X11 imports.
"""

from collections.abc import Mapping
from typing import NamedTuple

from talktype import capabilities, profiles

# What a provider may set: the `transcription` key of the same name, except
# `realtime_url`, the WebSocket URL of the stream engine in use.
KEYS = ("api_url", "api_key_env", "api_key_command", "api_model", "realtime_url")
KEY_SOURCES = ("api_key_env", "api_key_command")
# The cloud stream engine each provider is the vendor of.
VENDORS = {
    "openai": "openai-realtime",
    "mistral": "mistral-realtime",
    "deepgram": "deepgram-realtime",
    "elevenlabs": "elevenlabs-realtime",
}


class ProviderError(Exception):
    """The providers or the chosen provider are invalid; the message says why."""


class Resolved(NamedTuple):
    config: dict
    selected: str | None  # the provider named, whether or not it supplies
    used: str | None  # the provider supplying the endpoint (rule 2)
    realtime_url: str | None  # the used provider's WebSocket URL
    own_keys: dict  # key sources set directly under transcription


def _is_set(value) -> bool:
    return value is not None and value != ""


def _name_ok(what: str, name) -> None:
    if not isinstance(name, str) or not name.strip():
        raise ProviderError(f"{what} must be a provider name")
    if name != name.strip():
        raise ProviderError(
            f"{what} {name.strip()!r} must not have leading or trailing spaces"
        )


def check(providers) -> dict:
    """`providers` as a mapping of name -> mapping of known keys with text
    values, an `api_url` and exactly one key source. ProviderError
    otherwise."""
    if providers is None:
        return {}
    if not isinstance(providers, Mapping):
        raise ProviderError("providers must be a mapping of provider names")
    for name, settings in providers.items():
        _name_ok("provider name", name)
        if not isinstance(settings, Mapping):
            raise ProviderError(f"providers.{name} must be a mapping")
        for key, value in settings.items():
            if key not in KEYS:
                raise ProviderError(
                    f"providers.{name}.{key} is not a provider setting "
                    f"(use {', '.join(KEYS)})"
                )
            if value is not None and not isinstance(value, str):
                raise ProviderError(f"providers.{name}.{key} must be text")
        if not _is_set(settings.get("api_url")):
            raise ProviderError(f"providers.{name}.api_url is missing")
        sources = [k for k in KEY_SOURCES if _is_set(settings.get(k))]
        if len(sources) != 1:
            raise ProviderError(
                f"providers.{name} needs exactly one of {' or '.join(KEY_SOURCES)}"
            )
    return dict(providers)


def _transcription(layer: Mapping) -> Mapping:
    trans = layer.get("transcription")
    return trans if isinstance(trans, Mapping) else {}


def _chosen(layer: Mapping) -> str | None:
    chosen = _transcription(layer).get("provider")
    if chosen is None:
        return None
    _name_ok("transcription.provider", chosen)
    return chosen


def resolve(base: Mapping, profile: Mapping | None = None) -> Resolved:
    """config.yaml (`base`) with the `profile` on top, and the endpoint
    decided once (the rule above); neither argument is changed.
    ProviderError for an unknown provider or invalid settings."""
    profile = profile or {}
    # A profile's definition of a name replaces config.yaml's whole.
    defined = {**check(base.get("providers")), **check(profile.get("providers"))}
    b_name, p_name = _chosen(base), _chosen(profile)
    for name in (b_name, p_name):
        if name is not None and name not in defined:
            known = ", ".join(sorted(defined)) or "none defined"
            raise ProviderError(
                f"unknown provider {name!r} in transcription.provider "
                f"(providers: {known})"
            )
    merged = profiles.merge(base, profile)
    own_keys = {
        k: v for k, v in _transcription(merged).items() if k in KEY_SOURCES and _is_set(v)
    }
    selected = p_name or b_name
    if selected is None or not isinstance(merged.get("transcription"), Mapping):
        return Resolved(merged, None, None, None, own_keys)
    b_trans, p_trans = _transcription(base), _transcription(profile)
    trans = dict(merged["transcription"])
    for key in KEY_SOURCES:
        trans.pop(key, None)
    used = None
    realtime = None
    url_layer = next((t for t in (p_trans, b_trans) if _is_set(t.get("api_url"))), None)
    if url_layer is not None:  # 1: the key only from the layer with the URL
        trans["api_url"] = url_layer["api_url"]
        for key in KEY_SOURCES:
            if _is_set(url_layer.get(key)):
                trans[key] = url_layer[key]
    else:  # 2: everything from the provider
        used = selected
        provider = defined[used]
        layer = p_trans if p_name else b_trans
        trans["api_url"] = provider["api_url"]
        for key in KEY_SOURCES:
            if _is_set(provider.get(key)):
                trans[key] = provider[key]
        trans.pop("api_model", None)
        for source in (layer, provider):
            if _is_set(source.get("api_model")):
                trans["api_model"] = source["api_model"]
                break
        if _is_set(provider.get("realtime_url")):
            realtime = provider["realtime_url"]
    out = dict(merged)
    out["transcription"] = trans
    return Resolved(out, selected, used, realtime, own_keys)


def apply(config: Mapping, profile: Mapping | None = None) -> dict:
    """`resolve(config, profile).config`."""
    return resolve(config, profile).config


def key_for_stream(resolved: Resolved, engine: str, url_is_own: bool) -> bool:
    """Whether the provider's key may go to the cloud stream `engine`: only
    to the URL its `realtime_url` names or to its own vendor's default, never
    to a URL set separately (`url_is_own`). Other engines: True."""
    if resolved.used is None or engine not in capabilities.STREAM_URLS:
        return True
    return not url_is_own and (
        bool(resolved.realtime_url) or VENDORS.get(resolved.used) == engine
    )
