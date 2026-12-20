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
place. A provider's key never reaches a host the provider didn't name.

1. An `api_url` given explicitly wins, the profile's over config.yaml's
   (`--api` over both, in the app). Its key source comes from the same
   layer only; no key there means no key. Providers add nothing.
2. Else the selected provider (the profile's over config.yaml's) supplies
   URL, key source and model; key sources and models of other layers are
   dropped (a model set in the selecting layer wins).
3. A provider has an `api_url` and exactly one key source.
4. A provider that supplies the endpoint keys a cloud stream engine only at
   a host it names (`stream_url`): its `realtime_url` host or its `api_url`
   host must be the engine's vendor host (the host of the engine's default
   URL), whatever the provider is called. Else it is a config error; no
   other layer's key takes the provider's place. An explicit `api_url`
   (rule 1) behaves as it does without a provider.

Without any `transcription.provider` the config is merged as it always was.
`resolve` runs before the language file, in the app and in
`usage.load_config` alike, so `talktype-profile` and `talktype-usage` see
what TalkType runs with.

Messages name the provider and the keys, never a value (a key command may
hold a secret). No app, audio or X11 imports.
"""

import urllib.parse
from collections.abc import Mapping
from typing import NamedTuple

from talktype import capabilities, engines, profiles

# What a provider may set: the `transcription` key of the same name, except
# `realtime_url`, the WebSocket URL of the stream engine in use.
KEYS = ("api_url", "api_key_env", "api_key_command", "api_model", "realtime_url")
KEY_SOURCES = ("api_key_env", "api_key_command")


class ProviderError(Exception):
    """The providers or the chosen provider are invalid; the message says why."""


class Resolved(NamedTuple):
    config: dict
    selected: str | None  # the provider named, whether or not it supplies
    used: str | None  # the provider supplying the endpoint (rule 2)
    realtime_url: str | None  # the used provider's WebSocket URL
    api_url: str | None  # the used provider's API URL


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


def resolve(
    base: Mapping, profile: Mapping | None = None, final_engine: str | None = None
) -> Resolved:
    """config.yaml (`base`) with the `profile` on top, and the endpoint
    decided once (the rule above); neither argument is changed.
    `final_engine` is the command line's `--final-engine`: it, not the
    files' value, decides whether an `api_url` is called (#273).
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
    selected = p_name or b_name
    if selected is None or not isinstance(merged.get("transcription"), Mapping):
        return Resolved(merged, None, None, None, None)
    b_trans, p_trans = _transcription(base), _transcription(profile)
    trans = dict(merged["transcription"])
    # With a cloud stream engine, an api_url no request goes to (neither the
    # API mode nor final_engine api, #273) decides no key: the merged ones,
    # the stream's, stay.
    final = final_engine or trans.get("final_engine")
    batch = trans.get("mode") == "api" or final == "api"
    batch = batch or trans.get("stream_engine") not in engines.CLOUD
    kept = {key: trans[key] for key in KEY_SOURCES if key in trans}
    for key in KEY_SOURCES:
        trans.pop(key, None)
    used = None
    realtime = None
    url_layer = next((t for t in (p_trans, b_trans) if _is_set(t.get("api_url"))), None)
    if url_layer is not None:  # 1: the key only from the layer with the URL
        trans["api_url"] = url_layer["api_url"]
        if batch:
            for key in KEY_SOURCES:
                if _is_set(url_layer.get(key)):
                    trans[key] = url_layer[key]
        else:
            trans.update(kept)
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
    return Resolved(out, selected, used, realtime, defined[used]["api_url"] if used else None)


def apply(config: Mapping, profile: Mapping | None = None) -> dict:
    """`resolve(config, profile).config`."""
    return resolve(config, profile).config


def _host(url: object) -> str:
    """The lower-case host of `url`; empty for anything that isn't a URL
    text (a number in the config, say). Only the host is compared, never
    port or scheme."""
    if not isinstance(url, str):
        return ""
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def stream_url(resolved: Resolved, engine: str, own_url: str | None = None) -> str | None:
    """The URL the cloud stream `engine` connects to when the provider that
    supplies the endpoint keys it; None when no provider is used or `engine`
    isn't a cloud one. `own_url` is a URL set separately: its host must be
    one the provider names. Without it, a vendor host of the engine (that of
    its default URL, or a region's, capabilities.vendor_hosts) must be the host of the provider's `realtime_url`, or,
    when that host is no vendor's, of its `api_url`. ProviderError otherwise:
    the key would go to a host the provider didn't name. The check is by
    host: port and scheme are not compared."""
    if resolved.used is None or engine not in capabilities.STREAM_URLS:
        return None
    if own_url is not None and not isinstance(own_url, str):
        raise ProviderError(
            f"the {engine} URL must be text (provider {resolved.used!r})"
        )
    default = capabilities.STREAM_URLS[engine][1]
    vendor = capabilities.vendor_hosts(engine)
    vendors = set().union(*(capabilities.vendor_hosts(e) for e in capabilities.STREAM_URLS))
    named = {_host(resolved.api_url), _host(resolved.realtime_url)}
    named.discard("")
    if own_url:
        ok = _host(own_url) in named
    elif resolved.realtime_url:
        rt = _host(resolved.realtime_url)
        ok = rt in vendor or (rt not in vendors and _host(resolved.api_url) in vendor)
    else:
        ok = _host(resolved.api_url) in vendor
    if not ok:
        raise ProviderError(
            f"provider {resolved.used!r} cannot key {engine}: its key would "
            "go to a host the provider doesn't name. Set realtime_url for "
            "that engine's host, choose that engine's vendor as provider, "
            "or don't select a provider"
        )
    return own_url or resolved.realtime_url or default
