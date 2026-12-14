"""The dictation language, set on top of the profile (#139).

`talktype-profile language de` writes `~/.config/talktype/language.yaml`
(`language: de`), which TalkType merges after config.yaml and the profile:
it sets `transcription.language`, whatever the profile says. `auto`
leaves the language unset, so the engine detects it (Deepgram gets
`multi`); `none` removes the file, and the profile's or config's language
applies again. TalkType started with `--profile none` or
TALKTYPE_PROFILE=none does not read it either (`talktype-profile none`,
which only removes the profile link, keeps it).

Which codes an engine takes comes from `capabilities`: Nemotron only its
prompt slots, Parakeet none at all (it detects the language itself, so a
code has no effect), the others any code, passed on as written.

No app, audio or X11 imports: `talktype-profile` uses it beside a running
TalkType.
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path

import yaml

from talktype import capabilities, engines, numerals

FILE_NAME = "language.yaml"
AUTO = "auto"
# Remove the override: the profile's or config's language applies.
CLEAR = ("none", "off")
# A language code as the engines take it: `de`, `en-GB`, `yue`.
_CODE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})?")
# Offered for engines that take any code (Whisper, the cloud ones): the
# codes Nemotron has slots for, a set of widely spoken languages; any
# other code can still be given.
COMMON = tuple(sorted(capabilities.ENTRIES["nemotron"].languages or ()))


class LanguageError(Exception):
    """The language can't be set or read; the message says why."""


def path(directory: Path) -> Path:
    return directory / FILE_NAME


def normalised(value: str) -> str:
    """`value` as stored: `auto`, or a code with its language part in
    lower case (`en-GB`). LanguageError for anything else."""
    text = value.strip() if isinstance(value, str) else ""
    if text.lower() == AUTO:
        return AUTO
    if not _CODE.fullmatch(text):
        raise LanguageError(
            f"not a language code: {value!r} (e.g. en, de, en-GB, or auto)"
        )
    base, sep, region = text.partition("-") if "-" in text else text.partition("_")
    return base.lower() + (f"-{region}" if sep else "")


def base(code: str) -> str:
    """A code's language part: `en` of `en-GB`."""
    return code.lower().replace("_", "-").split("-")[0]


def read(directory: Path) -> str | None:
    """The override in `directory`: a code, `auto`, or None without one."""
    file = path(directory)
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as e:
        raise LanguageError(
            f"{file} can't be read: {getattr(e, 'strerror', None) or e}"
        ) from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise LanguageError(f"{file} can't be read: {e}") from None
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) != {"language"}:
        raise LanguageError(f"{file} must hold only `language: CODE` (or auto)")
    try:
        return normalised(data["language"])
    except LanguageError as e:
        raise LanguageError(f"{file}: {e}") from None


def write(directory: Path, value: str) -> None:
    """Store `value` (normalised) as the override, replacing the file whole."""
    file = path(directory)
    temporary = directory / f".{FILE_NAME}.{os.getpid()}"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        # Dumped, so that a code YAML reads as something else stays a
        # string: Norwegian `no` would read back as false.
        text = yaml.safe_dump({"language": normalised(value)})
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, file)
    except OSError as e:
        temporary.unlink(missing_ok=True)
        raise LanguageError(f"can't write {file}: {e.strerror or e}") from None


def clear(directory: Path) -> None:
    file = path(directory)
    try:
        file.unlink(missing_ok=True)
    except OSError as e:
        raise LanguageError(f"can't remove {file}: {e.strerror or e}") from None


def apply(config: Mapping, override: str | None) -> dict:
    """`config` with the override on top; neither is changed. `auto` unsets
    transcription.language, so the engine detects the language."""
    config = dict(config)
    trans = config.get("transcription")
    if override is None or not (trans is None or isinstance(trans, Mapping)):
        return config  # a broken section stays as broken, for its error
    trans = dict(trans or {})
    if override == AUTO:
        trans.pop("language", None)
    else:
        trans["language"] = override
    config["transcription"] = trans
    return config


def installed(extra: str) -> bool:
    """Whether an engine's extra is installed (tests replace it)."""
    return engines.installed(extra)


def setup_for(config: Mapping) -> capabilities.Setup:
    """The engines a start with `config` writes with, the extras installed
    here counted (talktype-profile runs from TalkType's own installation),
    as app.resolve_engines decides. API keys count as set: the service's
    environment may differ from this command's. LanguageError if TalkType
    would not start with it."""
    trans = config.get("transcription")
    if trans is not None and not isinstance(trans, Mapping):
        raise LanguageError(
            f"transcription must be a mapping, got {type(trans).__name__}"
        )
    given = (trans or {}).get("language")
    if given and not isinstance(given, str):
        # TalkType fails on it (Numerals, Nemotron); a false value (YAML `no`)
        # it treats as unset, so that stays auto-detect.
        raise LanguageError(f"transcription.language must be text, got {given!r}")
    try:
        return capabilities.capabilities_for(config, installed=installed)
    except ValueError as e:
        raise LanguageError(f"TalkType would not start with this config: {e}") from None


def used(setup: capabilities.Setup) -> list[capabilities.Capability]:
    """The entries whose text you get: the stream engine and the final one."""
    entries = []
    for entry in (setup.stream, setup.final):
        if entry is not None and entry not in entries:
            entries.append(entry)
    return entries


def choices(setup: capabilities.Setup) -> tuple[list[str], bool]:
    """The codes to offer for `setup` and whether they are all it takes
    (False: any other code works too). An engine with fixed codes limits
    them; one that takes none (Parakeet) doesn't."""
    fixed = [set(e.languages) for e in used(setup) if e.languages]
    if fixed:
        return sorted(set.intersection(*fixed)), True
    return list(COMMON), False


def check(setup: capabilities.Setup, value: str) -> None:
    """LanguageError if an engine of `setup` can't take `value`. Whisper
    gets a regional code's base (app.whisper_language), so `en-GB` works
    wherever it runs, the retry included."""
    if value == AUTO:
        cannot = [e.label for e in used(setup) if not e.detects_language]
        if cannot:
            raise LanguageError(
                f"{', '.join(cannot)} can't detect the language; set one"
            )
        return
    for entry in used(setup):
        if entry.languages and base(value) not in entry.languages:
            raise LanguageError(
                f"{entry.label} takes no {value!r}; one of {', '.join(sorted(entry.languages))} or auto"
            )


def stale(setup: capabilities.Setup, value: str | None) -> list[str]:
    """The engines of `setup` with fixed languages that lack `value` (one
    set for another profile, say): Nemotron then detects the language."""
    if not value:
        return []
    return [e.label for e in used(setup) if e.languages and base(value) not in e.languages]


# Codes that ask a provider to detect the language (Deepgram's and
# Speechmatics' `multi`): to faster-whisper, no language.
DETECT = ("multi", AUTO)


def whisper_code(code: str | None) -> str | None:
    """`code` as faster-whisper takes it: `en` for `en-GB`, which it
    refuses; None for no language or `multi` (detection)."""
    if not (isinstance(code, str) and code.strip()) or base(code) in DETECT:
        return None
    return base(code)


def notes(
    setup: capabilities.Setup, value: str | None, numbers: bool = True
) -> list[str]:
    """What the language does with `setup`, as short phrases: the engines
    that ignore it, Deepgram's `multi`, numbers as digits turned off.
    `value` is the language in use, None for auto-detect."""
    entries = used(setup)
    said = []
    ignoring = [e.label for e in entries if e.languages == ()]
    for label in stale(setup, value):
        said.append(f"{label} has no {value}: it detects the language")
    if value and ignoring:
        if len(ignoring) == len(entries):
            said.append(f"no effect: {', '.join(ignoring)} detects the language itself")
        else:
            said.append(f"{', '.join(ignoring)} ignores it")
    if not value:
        for entry in entries:
            if entry.auto_language:
                said.append(f"{entry.label} gets {entry.auto_language}")
    if numbers and numerals.Numerals(value).language is None:
        said.append(
            "numbers as digits off: they need "
            + ", ".join(numerals.LANGUAGES[:-1])
            + " or "
            + numerals.LANGUAGES[-1]
            + ("" if value else " set")
        )
    return said


def line(
    setup: capabilities.Setup | None,
    value: str | None,
    overridden: bool,
    numbers: bool = True,
) -> str:
    """The start-up line: `Language: de (set by talktype-profile language)`."""
    parts = []
    if overridden:
        parts.append("set by talktype-profile language")
    if setup is not None:
        parts.extend(notes(setup, value, numbers))
    shown = value or "auto-detect"
    return f"Language: {shown}" + (f" ({'; '.join(parts)})" if parts else "")


def describe(config: Mapping, override: str | None) -> dict:
    """The language of `config` (the profile merged, without the override)
    with `override` on top, for `talktype-profile`: `language` (None: auto),
    `override`, `choices` and `only` (whether only those codes work),
    `engines`, `notes`, and `stale` (the engines that lack the language); `error` instead of the engine fields if
    TalkType would not start with the config (`setup_for`)."""
    merged = apply(config, override)
    trans = merged.get("transcription") or {}
    value = trans.get("language") if isinstance(trans, Mapping) else None
    value = value if isinstance(value, str) and value.strip() else None
    data = {"language": value, "override": override}
    try:
        setup = setup_for(merged)
    except LanguageError as e:
        data["error"] = str(e)
        return data
    text = merged.get("text") or {}
    numbers = text.get("numbers", True) if isinstance(text, Mapping) else True
    offered, only = choices(setup)
    data.update(
        choices=offered,
        only=only,
        engines=[e.label for e in used(setup)],
        notes=notes(setup, value, bool(numbers)),
        stale=stale(setup, value),
    )
    return data
