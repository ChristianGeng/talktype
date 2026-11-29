"""The config the setup wizard writes: the existing one, its answers on top (#78).

The wizard asks for a few keys (mode, API, record key, model, language);
everything else in config.yaml (replacements, text, sounds, recording, the
other hotkeys, streaming) stays as it was. No pynput or terminal
dependencies, so it can be tested on its own.
"""

import copy
import urllib.parse

from talktype.profiles import SECTIONS, merge

# Written only where the config has no value yet.
DEFAULTS = {"ui": {"minimal": False}, "history": {"limit": 100}}

# What belongs to one API provider: dropped when the wizard sets another URL,
# so the old provider's key never goes to the new one.
PROVIDER_KEYS = ("api_model", "api_key_env", "api_key_command")

# The other keys TalkType listens to; one equal to the record key stops it
# from starting (undo) or takes the key's presses (retry, recovery).
OTHER_HOTKEYS = ("undo", "retry", "recovery")


def same_name(a, b) -> bool:
    """Key names compared as written, without case or spaces; the wizard
    passes keynames.same_key, which knows X key aliases."""
    return a.strip().lower() == b.strip().lower()


def clashes(existing, record: str, same=same_name) -> list[str]:
    """The kept hotkeys (hotkeys.undo, retry, recovery) bound to `record`,
    as `same(a, b)` compares key names."""
    hotkeys = existing.get("hotkeys") if isinstance(existing, dict) else None
    if not isinstance(hotkeys, dict) or not isinstance(record, str):
        return []
    return [
        name
        for name in OTHER_HOTKEYS
        if isinstance(hotkeys.get(name), str) and same(hotkeys[name], record)
    ]


def dropped(existing) -> list[str]:
    """The config sections updated() drops: present, but not a mapping."""
    if not isinstance(existing, dict):
        return []
    return [s for s in SECTIONS if s in existing and not isinstance(existing[s], dict)]


def updated(existing, answers: dict, same=same_name) -> dict:
    """`existing` (the parsed config.yaml, possibly empty or not a mapping)
    with `answers` on top, deep for mappings; an answer of None (language:
    auto-detect) replaces the old value. A kept hotkey that is the new
    record key is unbound (clashes()). Neither argument is changed."""
    base = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    answers = copy.deepcopy(answers)
    old = base.get("transcription")
    url = (answers.get("transcription") or {}).get("api_url")
    if url is not None and isinstance(old, dict) and old.get("api_url") != url:
        for key in PROVIDER_KEYS:
            old.pop(key, None)
    elif isinstance(old, dict) and (old.get("api_key_env") or old.get("api_key_command")):
        # The same provider: its key comes from where it came from; the
        # wizard's default variable (OPENAI_API_KEY) is no question it asked.
        if isinstance(answers.get("transcription"), dict):
            answers["transcription"].pop("api_key_env", None)
    record = (answers.get("hotkeys") or {}).get("record")
    for name in clashes(base, record, same):
        base["hotkeys"][name] = None
    for section in dropped(base):
        # "ui:" with nothing under it, or "recording: 60": TalkType needs a
        # mapping there; the old value stays in the backup.
        base.pop(section)
    # A copy throughout: nothing returned is shared with DEFAULTS or answers.
    return copy.deepcopy(merge(merge(DEFAULTS, base), answers))


def shown(url: str) -> str:
    """`url` for the screen: scheme, host and path, without a user, a
    password or a query that may hold credentials."""
    try:
        parts = urllib.parse.urlsplit(url or "")
    except ValueError:
        return "(not a URL)"
    host = parts.netloc.rpartition("@")[2]
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))
