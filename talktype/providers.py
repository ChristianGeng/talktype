"""API providers, defined once (#130).

`providers:` in config.yaml (or a profile) names each provider's connection
settings; `transcription.provider: NAME` in a profile then fills them in,
so a key or URL changes in one place:

    providers:
      mistral:
        api_url: https://api.mistral.ai/v1/audio/transcriptions
        api_key_command: gopass show -o api/mistral
        api_model: voxtral-mini-latest
        realtime_url: wss://api.mistral.ai/v1/audio/transcriptions/realtime

`resolve` takes config.yaml and the profile as two layers, before the
language file, in the app and in `usage.load_config` alike, so
`talktype-profile` and `talktype-usage` see what TalkType runs with.

URL and key travel together, so a key never reaches a host its provider
didn't name: a layer with its own `api_url` gets neither URL nor key from
its provider; otherwise the provider supplies both, unless that layer has
a key source of its own (`api_key_env` and `api_key_command` count as one,
so there are never two). A key inherited from config.yaml is dropped when
the profile selects a provider or sets its own `api_url`. Other settings
set directly under `transcription` win. `realtime_url` fills the URL key
of the `stream_engine` in the merged config (`realtime_url`,
`mistral_realtime_url`, ...; nothing for a local engine); the app applies
it again once `--stream-engine` is known.

Messages name the provider and the keys, never a value (a key command may
hold a secret). No app, audio or X11 imports.
"""

import copy
from collections.abc import Mapping
from typing import NamedTuple

from talktype import capabilities, profiles

# What a provider may set: the `transcription` key of the same name, except
# `realtime_url`, which fills the URL key of the stream engine in use.
KEYS = ("api_url", "api_key_env", "api_key_command", "api_model", "realtime_url")
KEY_SOURCES = ("api_key_env", "api_key_command")


class ProviderError(Exception):
    """The providers or the chosen provider are invalid; the message says why."""


class Resolved(NamedTuple):
    config: dict
    supplied: frozenset  # transcription keys a provider filled in
    realtime_url: str | None  # the provider's, for the final stream engine


def _is_set(value) -> bool:
    return value is not None and value != ""


def check(providers) -> dict:
    """`providers` as a mapping of name -> mapping of known keys with
    text values. ProviderError otherwise."""
    if providers is None:
        return {}
    if not isinstance(providers, Mapping):
        raise ProviderError("providers must be a mapping of provider names")
    for name, settings in providers.items():
        if not isinstance(name, str) or not name.strip():
            raise ProviderError("provider names must be non-empty text")
        if name != name.strip():
            raise ProviderError(
                f"provider name {name.strip()!r} must not have leading or trailing spaces"
            )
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
    return dict(providers)


def _transcription(layer: Mapping) -> Mapping:
    trans = layer.get("transcription")
    return trans if isinstance(trans, Mapping) else {}


def _chosen(layer: Mapping) -> str | None:
    chosen = _transcription(layer).get("provider")
    if chosen is None:
        return None
    if not isinstance(chosen, str) or not chosen.strip():
        raise ProviderError("transcription.provider must be a provider name")
    if chosen != chosen.strip():
        raise ProviderError(
            f"transcription.provider {chosen.strip()!r} must not have "
            "leading or trailing spaces"
        )
    return chosen


def _layer(layer: Mapping, available: dict):
    """One layer with its provider's URL, key and model filled in: (layer,
    supplied keys, the provider's realtime_url or None)."""
    name = _chosen(layer)
    if name is None:
        return dict(layer), set(), None
    if name not in available:
        known = ", ".join(sorted(available)) or "none defined"
        raise ProviderError(
            f"unknown provider {name!r} in transcription.provider "
            f"(providers: {known})"
        )
    provider = available[name]
    trans = _transcription(layer)
    filled = dict(trans)
    supplied: set = set()
    realtime = None
    if _is_set(provider.get("api_model")) and not _is_set(trans.get("api_model")):
        filled["api_model"] = provider["api_model"]
        supplied.add("api_model")
    # URL and key travel together: an own api_url takes neither.
    if not _is_set(trans.get("api_url")):
        if _is_set(provider.get("api_url")):
            filled["api_url"] = provider["api_url"]
            supplied.add("api_url")
        if _is_set(provider.get("realtime_url")):
            realtime = provider["realtime_url"]
        if not any(_is_set(trans.get(k)) for k in KEY_SOURCES):
            for key in KEY_SOURCES:
                if _is_set(provider.get(key)):
                    filled[key] = provider[key]
                    supplied.add(key)
    out = dict(layer)
    out["transcription"] = filled
    return out, supplied, realtime


def resolve(base: Mapping, profile: Mapping | None = None) -> Resolved:
    """config.yaml (`base`) and the `profile` on top, each with its own
    provider applied, then merged; neither argument is changed.
    ProviderError for an unknown provider or invalid settings."""
    profile = profile or {}
    # Providers merge by name, key by key, like the other sections.
    available = profiles.merge(
        check(base.get("providers")), check(profile.get("providers"))
    )
    b_layer, b_supplied, b_realtime = _layer(base, available)
    p_layer, p_supplied, p_realtime = _layer(profile, available)
    p_trans = _transcription(profile)
    selects = _chosen(profile) is not None
    if selects or _is_set(p_trans.get("api_url")):
        # The profile's URL decides where a key goes: what config.yaml's
        # provider supplied (its key included) stays behind.
        trans = dict(_transcription(b_layer))
        for key in b_supplied - {"api_model"}:
            trans.pop(key, None)
        b_layer["transcription"] = trans
        b_supplied = b_supplied & {"api_model"}
        b_realtime = None
    merged = profiles.merge(b_layer, p_layer)
    trans = dict(_transcription(merged))
    supplied = set(p_supplied) | {k for k in b_supplied if not _is_set(p_trans.get(k))}
    realtime = p_realtime if selects else b_realtime
    if (
        "api_url" in p_supplied
        and not any(_is_set(p_trans.get(k)) for k in KEY_SOURCES)
    ):
        # A key inherited from config.yaml must not go to this provider's URL.
        for key in KEY_SOURCES:
            if key not in p_supplied and _is_set(trans.get(key)):
                trans[key] = None
    url_key = capabilities.STREAM_URLS.get(str(trans.get("stream_engine") or ""), (None,))[0]
    if realtime and url_key and not _is_set(trans.get(url_key)):
        trans[url_key] = realtime
        supplied.add(url_key)
    if isinstance(merged.get("transcription"), Mapping):
        merged = copy.copy(dict(merged))
        merged["transcription"] = trans
    return Resolved(merged, frozenset(supplied), realtime)


def apply(config: Mapping, profile: Mapping | None = None) -> dict:
    """`resolve(config, profile).config`: a copy; without any
    `transcription.provider` the config is as it was (the `providers:`
    sections are still checked)."""
    return resolve(config, profile).config
