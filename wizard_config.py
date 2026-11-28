"""The config the setup wizard writes: the existing one, its answers on top (#78).

The wizard asks for a few keys (mode, API, record key, model, language);
everything else in config.yaml (replacements, text, sounds, recording, the
other hotkeys, streaming) stays as it was. No pynput or terminal
dependencies, so it can be tested on its own.
"""

import copy

from profiles import merge

# Written only where the config has no value yet.
DEFAULTS = {"ui": {"minimal": False}, "history": {"limit": 100}}

# What belongs to one API provider: dropped when the wizard sets another URL,
# so the old provider's key never goes to the new one.
PROVIDER_KEYS = ("api_model", "api_key_env", "api_key_command")


def updated(existing, answers: dict) -> dict:
    """`existing` (the parsed config.yaml, possibly empty or not a mapping)
    with `answers` on top, deep for mappings; an answer of None (language:
    auto-detect) replaces the old value. Neither argument is changed."""
    base = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    old = base.get("transcription")
    url = (answers.get("transcription") or {}).get("api_url")
    if url is not None and isinstance(old, dict) and old.get("api_url") != url:
        for key in PROVIDER_KEYS:
            old.pop(key, None)
    return merge(merge(DEFAULTS, base), answers)
