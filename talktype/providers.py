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

`apply` runs on the merged config (config.yaml, then the profile), before
the language file, in the app and in `usage.load_config` alike, so
`talktype-profile` and `talktype-usage` see what TalkType runs with.

A key set directly under `transcription` wins over the provider's. The two
key sources count as one: a profile with its own `api_key_env` or
`api_key_command` gets none of the provider's, so it never ends up with
two. `realtime_url` fills the URL key of the configured `stream_engine`
(`realtime_url`, `mistral_realtime_url`, ...; nothing for a local engine).

Messages name the provider and the keys, never a value (a key command may
hold a secret). No app, audio or X11 imports.
"""

import copy
from collections.abc import Mapping

from talktype import capabilities

# What a provider may set, as `transcription` keys, except `realtime_url`.
KEYS = ("api_url", "api_key_env", "api_key_command", "api_model", "realtime_url")
KEY_SOURCES = ("api_key_env", "api_key_command")


class ProviderError(Exception):
    """The providers or the chosen provider are invalid; the message says why."""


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


def apply(config: Mapping) -> dict:
    """`config` with the chosen provider's settings filled into
    `transcription`; a copy, `config` itself is unchanged. Without
    `transcription.provider` the config is returned as it is (the
    `providers:` section is still checked). ProviderError for an
    unknown provider or invalid settings."""
    available = check(config.get("providers"))
    trans = config.get("transcription")
    chosen = trans.get("provider") if isinstance(trans, Mapping) else None
    if chosen is None:
        return dict(config)
    if not isinstance(chosen, str) or not chosen.strip():
        raise ProviderError("transcription.provider must be a provider name")
    name = chosen.strip()
    if name not in available:
        known = ", ".join(sorted(available)) or "none defined"
        raise ProviderError(
            f"unknown provider {name!r} in transcription.provider "
            f"(providers: {known})"
        )
    provider = available[name]
    filled = dict(trans)
    own_key = any(_is_set(trans.get(k)) for k in KEY_SOURCES)
    for key in KEYS:
        value = provider.get(key)
        if not _is_set(value):
            continue
        if key in KEY_SOURCES and own_key:
            continue
        if key == "realtime_url":
            key = capabilities.STREAM_URLS.get(
                str(trans.get("stream_engine") or ""), (None,)
            )[0]
            if key is None:
                continue
        if not _is_set(trans.get(key)):
            filled[key] = value
    merged = copy.copy(dict(config))
    merged["transcription"] = filled
    return merged
