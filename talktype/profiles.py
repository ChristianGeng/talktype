"""Profiles: a small YAML file merged on top of the config.

A profile holds only what differs from the config, typically the few
transcription keys that make up a setup (local Nemotron, the API only, …).
`~/.config/talktype/profile.yaml`, usually a symlink to one of several
profile files, is read after `config.yaml`; switching setups is changing
the link and restarting.

Mappings merge key by key, at every depth; any other value, lists
included, replaces the config's. No audio or X11 dependencies, so it can be
tested on its own.
"""

import os
import stat
from pathlib import Path
from typing import NamedTuple

import yaml

# Config sections that must stay mappings after the merge.
SECTIONS = (
    "hotkeys",
    "transcription",
    "ui",
    "history",
    "recording",
    "text",
    "replacements",
    "usage",
    "providers",
    "log",
)


class ProfileError(Exception):
    """The profile can't be read, or isn't a valid profile."""


class Profile(NamedTuple):
    # The path below profiles/ without .yaml (`api/openai`), when `read` was
    # given that directory and the profile is in it (a link there keeps its
    # own name); else the file's name without .yaml, the link target's for
    # a link.
    name: str
    data: dict
    # Whether `name` is a path below profiles/ (an identity), not a bare stem.
    below_root: bool = False


def name_in(entry: Path, root: Path) -> str | None:
    """`entry`'s profile name below `root` (`api/openai`), None if not below.

    Compared as written first (normalised, not resolved), so a config
    directory that is itself a link still names its profiles; then with
    the folders resolved, for a link written with the real path. The
    file itself is never resolved: an entry that links to another
    profile keeps its own name. The name never contains `..`: a path that
    leaves `root` has none.

    A written `..` is collapsed only where that reaches the same folder as
    the system does: after a folder that is a link it leaves the link's
    target, not the folder (`profiles/work/../x.yaml` with `work` ->
    /tmp/shared is /tmp/x.yaml), and such an entry is named only with its
    folders resolved.
    """
    entry = entry.absolute()  # not os.path.abspath, which collapses `..`
    candidates = []
    try:
        folder = entry.parent.resolve()
    except (OSError, RuntimeError):
        folder = None
    written = lexical(entry)
    if ".." not in entry.parts or (
        folder is not None and same_folder(written.parent, folder)
    ):
        candidates.append((written, lexical(root)))
    if folder is not None:
        try:
            candidates.append((folder / entry.name, root.resolve()))
        except (OSError, RuntimeError):
            pass
    for path, base in candidates:
        try:
            relative = path.relative_to(base)
        except ValueError:
            continue
        if relative.parts and ".." not in relative.parts:
            return relative.with_suffix("").as_posix()
    return None


def same_folder(path: Path, resolved: Path) -> bool:
    """Whether `path` resolves to `resolved`."""
    try:
        return path.resolve() == resolved
    except (OSError, RuntimeError):
        return False


def lexical(path: Path) -> Path:
    """`path` absolute and normalised without resolving links."""
    return Path(os.path.normpath(os.path.abspath(path)))


def merge(base: dict, overlay: dict) -> dict:
    """`base` with `overlay` on top, deep for mappings; neither is changed."""
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def read(path: Path, root: Path | None = None) -> Profile | None:
    """The profile at `path`, None if there is none (a dangling link counts).

    With `root`, the profiles directory, a profile in it is named by its
    path below it (`api/openai`), as `talktype-profile` lists it: `path`
    itself if it is in `root` (`--profile` naming a file there), else the
    entry its link points at (profile.yaml). The link is read
    once and the data come from that entry, so name and data match even if
    the link changes meanwhile.
    """
    entry = path
    try:
        entry = path.parent / os.readlink(path)
    except (OSError, ValueError):  # not a link, or gone
        pass
    try:
        target = entry.resolve()
    except (OSError, RuntimeError) as e:  # a link loop: RuntimeError on 3.10
        raise ProfileError(f"profile {path} can't be resolved: {e}") from None
    try:
        mode = os.stat(target).st_mode
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ProfileError(
            f"profile {path} can't be checked: {e.strerror or e}"
        ) from None
    if not stat.S_ISREG(mode):
        raise ProfileError(f"profile {path} is not a regular file")
    try:
        text = target.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except (OSError, UnicodeError, yaml.YAMLError) as e:
        raise ProfileError(f"profile {path} can't be read: {e}") from None
    if data is None:
        if any(
            line.strip() and not line.lstrip().startswith("#")
            for line in text.splitlines()
        ):
            raise ProfileError(f"profile {path} must be a mapping, got null")
        data = {}
    if not isinstance(data, dict):
        raise ProfileError(
            f"profile {path} must be a mapping, got {type(data).__name__}"
        )
    for section in SECTIONS:
        if (
            section in data
            and data[section] is not None
            and not isinstance(data[section], dict)
        ):
            raise ProfileError(
                f"profile {path}: {section} must be a mapping, got {type(data[section]).__name__}"
            )
    name = (name_in(path, root) or name_in(entry, root)) if root is not None else None
    return Profile(name or target.stem, data, bool(name))
