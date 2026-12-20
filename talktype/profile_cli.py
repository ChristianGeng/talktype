"""`talktype-profile`: list the profiles and switch between them (#125).

A profile is `~/.config/talktype/profiles/NAME.yaml`, where NAME may name
folders below profiles/ (`api/openai`, #129); the active one is what the
link `~/.config/talktype/profile.yaml` points at (see `profiles.py`).
Switching validates the profile, relinks, and restarts the `talktype`
user service if it is running, so the new profile applies.

    talktype-profile                 list the profiles, mark the active one
    talktype-profile --json          the same as JSON (for Emacs, scripts)
    talktype-profile use NAME        switch to profiles/NAME.yaml
    talktype-profile NAME            the same
    talktype-profile none            remove the link: config.yaml alone
    talktype-profile language        the language in use (--json: and choices)
    talktype-profile language CODE   set it on top of the profile (#139):
                                     de, en, ...; auto: detect it;
                                     none: the profile's or config's again

No app, pynput, sounddevice or X11 imports: it runs beside a running
TalkType (whose single-instance lock only `talktype.app.main` takes) and
is tested without a display.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from talktype import completion, profiles, usage
from talktype import language as languages

SERVICE = "talktype"
# No profile: `none`, `off`, `use none`, `use off`. A profile with one of
# these names can't be chosen, so none is listed; `use list` reaches one
# named list.
NONE = ("none", "off")
# `systemctl is-active` states in which the service runs or is starting:
# restarting it applies the new profile. inactive and failed are stopped;
# anything else (no answer from the user manager) is an error.
RUNNING = ("active", "activating", "reloading", "refreshing")
STOPPED = ("inactive", "failed", "deactivating", "maintenance", "unknown")
IS_ACTIVE_TIMEOUT_S = 10
RESTART_TIMEOUT_S = 200  # systemd's default stop and start timeouts, 90 s each


class SwitchError(Exception):
    """The switch can't be done; the message says why."""


def config_dir() -> Path:
    return Path.home() / ".config" / "talktype"


def selectable(name: str) -> bool:
    """Whether `use NAME` can choose profiles/NAME.yaml.

    `/` separates folders below profiles/ (`api/openai`). Each part is a
    plain name (`part`), so no part is empty (no leading `/`: no absolute
    path) or `..`. The whole name is not one of the words for no profile.
    """
    return bool(name) and name not in NONE and all(map(part, name.split("/")))


def part(word: str) -> bool:
    """Whether `word` can be one folder or file name in a profile name.

    Not empty, no separator, no leading dot (no `..`, no hidden files), no
    leading dash (no option), and printable, so listing it never writes
    terminal controls.
    """
    return bool(
        word
        and word.isprintable()
        and not any(sep in word for sep in ("/", "\\", os.sep))
        and not word.startswith((".", "-"))
    )


def group(name: str) -> str:
    """The folder a profile name is in, "" for one directly in profiles/."""
    return name.rpartition("/")[0]


def available(directory: Path) -> list[str]:
    """The names `use` accepts in `directory`/profiles: by folder, then name.

    Folders are followed at any depth, links to folders too (a link is the
    user's own choice, like a profile file that links elsewhere); a link
    back to a folder above is skipped, so a loop ends, and so is one to
    profiles/ or a folder holding it (`..`, the config directory, `~`),
    which would list config.yaml or a whole home directory. A folder that can't
    be read is left out, as a missing profiles/ lists nothing (#125); `use`
    on a profile in it says why. `.yaml` is matched in the system's case
    (any case on Windows, where `use` finds `X.YAML` as `X.yaml` too).
    """
    names: list[str] = []
    # Folders still to read, without recursion: (path, name prefix, the
    # folders above it as (device, inode)).
    root = directory / "profiles"
    folders = [(str(root), "", holding(root))]
    while folders:
        folder, prefix, above = folders.pop()
        try:
            info = os.stat(folder)
            key = (info.st_dev, info.st_ino)
            if key in above:
                continue
            with os.scandir(folder) as found:
                for entry in found:
                    try:
                        if entry.is_dir():
                            if part(entry.name):
                                below = (entry.path, f"{prefix}{entry.name}/")
                                folders.append((*below, above | {key}))
                        elif (
                            os.path.normcase(entry.name).endswith(".yaml")
                            and entry.is_file()
                        ):
                            name = prefix + entry.name[: -len(".yaml")]
                            if selectable(name):
                                names.append(name)
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(names, key=lambda name: (group(name), name))


def holding(folder: Path) -> frozenset:
    """The folders that hold `folder`, as (device, inode)."""
    keys = set()
    try:
        for parent in folder.resolve().parents:
            info = os.stat(parent)
            keys.add((info.st_dev, info.st_ino))
    except (OSError, RuntimeError):
        pass
    return frozenset(keys)


def groups(names: list[str]) -> dict[str, list[str]]:
    """`names` by folder: {"": [the flat ones], "api": ["api/openai", ...]}."""
    grouped: dict[str, list[str]] = {}
    for name in names:
        grouped.setdefault(group(name), []).append(name)
    return grouped


def active(directory: Path) -> tuple[str | None, str]:
    """The active profile's name (None without one) and the link's state.

    The state is `link`, `none`, `missing` (a link whose target is gone)
    or `file` (profile.yaml is a file of its own, not a link). The name is
    the entry below profiles/ the link points at, as `use` wrote it
    (`api/openai`), so it matches the listing even if that entry is itself
    a link; a link to a file elsewhere is named by its target path, which
    matches no listed profile.
    """
    link = directory / "profile.yaml"
    if link.is_symlink():
        written = directory / os.readlink(link)
        # Shown as written if it has `..`: collapsed, a `..` after a linked
        # folder would show a path in profiles/ the link does not reach.
        shown = written if ".." in written.parts else os.path.normpath(written)
        name = profiles.name_in(written, directory / "profiles") or str(shown)
        return name, "link" if link.exists() else "missing"
    if link.exists():
        return None, "file"
    return None, "none"


def language_info(directory: Path) -> dict:
    """The language TalkType starts with (#139), as `language.describe`
    gives it, for the profile profile.yaml links to; `error` if the config,
    the profile or language.yaml can't be read."""
    try:
        override = languages.read(directory)
        # The service's profile: profile.yaml, whatever $TALKTYPE_PROFILE says.
        config = usage.load_config(directory, environ={}, with_language=False)
    except (languages.LanguageError, ValueError) as e:
        return {"language": None, "override": None, "error": str(e)}
    return languages.describe(config, override)


def language_text(info: dict) -> str:
    """`language: de (set by talktype-profile language; ...)`."""
    if info.get("error"):
        # One line in the listing: an engine error goes on with how to install.
        return f"language: unknown ({info['error'].splitlines()[0]})"
    parts = []
    if info.get("override") is not None:
        parts.append("set by talktype-profile language")
    parts.extend(info.get("notes") or [])
    shown = info.get("language") or "auto-detect"
    return f"language: {shown}" + (f" ({'; '.join(parts)})" if parts else "")


def set_language(directory: Path, value: str) -> dict:
    """Store `value` (a code, auto, or none to remove the override) once
    the engines of the active profile take it; the language info after."""
    if value.strip().lower() in ("use", "list", "language"):
        # A slip for `use NAME`; as three letters it would pass as a code.
        raise SwitchError(f"not a language: {value!r}; talktype-profile language CODE")
    if value.strip().lower() in languages.CLEAR:
        try:
            languages.clear(directory)
        except languages.LanguageError as e:
            raise SwitchError(str(e)) from None
        return language_info(directory)
    try:
        value = languages.normalised(value)
        config = usage.load_config(directory, environ={}, with_language=False)
    except (languages.LanguageError, ValueError) as e:
        raise SwitchError(str(e)) from None
    try:
        setup = languages.setup_for(languages.apply(config, value))
        languages.check(setup, value)
        languages.write(directory, value)
    except languages.LanguageError as e:
        raise SwitchError(str(e)) from None
    return language_info(directory)


def language_command(
    directory: Path,
    words: list[str],
    as_json: bool,
    no_restart: bool,
    run,
    dump=None,
) -> int:
    """`language` (show it) or `language CODE` (set it, then restart).

    `as_json`: print the data through `dump` (JSON unless given)."""
    dump = dump or json.dumps
    if len(words) == 1:
        info = language_info(directory)
        print(dump(info) if as_json else language_text(info))
        if info.get("error"):
            if as_json:  # for Emacs, which shows stderr on failure
                print(f"talktype-profile: {info['error']}", file=sys.stderr)
            return 1
        return 0
    try:
        info = set_language(directory, words[1])
        if no_restart:
            note = "Not restarted: restart TalkType to apply it."
        else:
            cleared = words[1].strip().lower() in languages.CLEAR
            note = restart(run, f"the language is {'cleared' if cleared else 'set'}")
    except SwitchError as e:
        print(f"talktype-profile: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(dump({**info, "restart": note}))
    else:
        text = language_text(info)
        print(text[0].upper() + text[1:] + f". {note}")
    return 0


def listing(directory: Path) -> dict:
    name, state = active(directory)
    names = available(directory)
    return {
        "active": name,
        "state": state,
        "profiles": names,
        "groups": groups(names),
        "language": language_info(directory),
    }


def show(directory: Path, as_json: bool, dump=None) -> str:
    data = listing(directory)
    if as_json:
        return (dump or json.dumps)(data)
    name, state = data["active"], data["state"]
    if state == "file":
        head = "active: profile.yaml (a file, not a link)"
    elif state == "missing":
        head = f"active: {name!r} (missing)"
    else:
        head = f"active: {name or 'none'}"
    lines = [head, language_text(data["language"])]
    for folder, names in data["groups"].items():
        if folder:
            lines.append(f"{folder}/")
        for profile in names:
            lines.append(("* " if profile == name else "  ") + profile)
    if not data["profiles"]:
        lines.append(f"  (no profiles in {directory / 'profiles'})")
    return "\n".join(lines)


def check_link(link: Path) -> None:
    if link.exists() and not link.is_symlink():
        raise SwitchError(f"{link} is a file, not a link; move it away first")


def use(directory: Path, name: str) -> None:
    """Point profile.yaml at profiles/`name`.yaml, once it reads as a profile."""
    if not selectable(name):
        raise SwitchError(f"not a profile name: {name!r}")
    root = directory / "profiles"
    target = root / f"{name}.yaml"
    # The parts can't leave profiles/; this also holds where a part could
    # be a drive (Windows `C:`), from which a join would start.
    if not profiles.lexical(target).is_relative_to(profiles.lexical(root)):
        raise SwitchError(f"not a profile name: {name!r}")
    try:
        profile = profiles.read(target)
    except profiles.ProfileError as e:
        raise SwitchError(str(e)) from None
    if profile is None:
        raise SwitchError(f"no profile {name!r} ({target} does not exist)")
    link = directory / "profile.yaml"
    check_link(link)
    # A new link renamed over the old one: never a moment without one.
    temporary = directory / f".profile.yaml.{os.getpid()}"
    try:
        temporary.unlink(missing_ok=True)
        os.symlink(f"profiles/{name}.yaml", temporary)
        os.replace(temporary, link)
    except OSError as e:
        temporary.unlink(missing_ok=True)
        raise SwitchError(f"can't link {link}: {e.strerror or e}") from None


def remove(directory: Path) -> None:
    link = directory / "profile.yaml"
    check_link(link)
    try:
        link.unlink(missing_ok=True)
    except OSError as e:
        raise SwitchError(f"can't remove {link}: {e.strerror or e}") from None


def restart(run=subprocess.run, done_what: str = "the profile is switched") -> str:
    """Restart the service if it is running; what happened, as a sentence.

    `done_what` starts the errors: what was changed before the restart."""
    try:
        asked = run(
            ["systemctl", "--user", "is-active", SERVICE],
            capture_output=True,
            text=True,
            timeout=IS_ACTIVE_TIMEOUT_S,
        )
    except OSError:  # no systemctl
        return "No systemd: restart TalkType to apply it."
    except subprocess.TimeoutExpired:
        raise SwitchError(
            f"{done_what}, but systemd did not say whether TalkType runs"
        ) from None
    state = (asked.stdout or "").strip()
    if state in STOPPED:
        return "The TalkType service is not running; it applies at the next start."
    if state not in RUNNING:
        detail = (asked.stderr or "").strip() or state or f"exit {asked.returncode}"
        raise SwitchError(
            f"{done_what}, but systemd did not say whether TalkType runs: {detail}"
        )
    try:
        done = run(
            # try-restart: should the service stop meanwhile, it stays stopped.
            ["systemctl", "--user", "try-restart", SERVICE],
            capture_output=True,
            text=True,
            timeout=RESTART_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise SwitchError(
            f"{done_what}, but restarting TalkType did not finish in {RESTART_TIMEOUT_S} s; "
            "systemd may still complete it"
        ) from None
    except OSError as e:
        raise SwitchError(f"{done_what}, but restarting TalkType failed: {e}") from None
    if done.returncode != 0:
        detail = (done.stderr or "").strip()
        raise SwitchError(
            f"{done_what}, but restarting TalkType failed"
            + (f": {detail}" if detail else "")
        )
    return "TalkType restarted."


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="talktype-profile",
        description="List TalkType's profiles (~/.config/talktype/profiles/*.yaml, "
        "also in folders: api/openai is profiles/api/openai.yaml) "
        "or switch to one: link ~/.config/talktype/profile.yaml to it and "
        "restart the talktype user service if it is running.",
        epilog="Forms: (nothing) or list; use NAME, or just NAME; none (or off) "
        "for config.yaml alone; language to show the dictation language, "
        "language CODE (de, en, ...) to set it on top of the profile, "
        "language auto to let the engine detect it, language none to use the "
        "profile's or config's again.",
    )
    p.add_argument(
        "words",
        nargs="*",
        metavar="COMMAND",
        help="list, use NAME, NAME, none, language or language CODE",
    )
    usage.add_format_options(
        p,
        "list as JSON: active, state, profiles, groups, language; "
        "with language: language, override, choices, only, engines, notes, "
        "stale, or error; after a set also restart. Indented on a terminal, "
        "one line when piped or redirected (--pretty, --compact force either)",
    )
    p.add_argument(
        "--no-restart",
        action="store_true",
        help="switch without restarting the service",
    )
    completion.add_arguments(p)
    return p


def main(argv=None, run=subprocess.run) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # The shells' Tab (#267): candidates only, before anything can complain.
    answered = completion.hidden(argv)
    if answered is not None:
        return answered
    wanted = completion.requested(argv, "talktype-profile")
    if wanted is not None:
        return completion.run(wanted)
    p = parser()
    args = p.parse_args(argv)
    dump = usage.formatter(p, args)
    structured = dump is not None
    words = args.words
    directory = config_dir()
    if words in ([], ["list"]):
        print(show(directory, structured, dump))
        return 0
    if words[0] == "language" and len(words) <= 2:
        return language_command(
            directory, words, structured, args.no_restart, run, dump
        )
    if len(words) == 2 and words[0] == "use":
        name = words[1]
    elif len(words) == 1 and words[0] not in ("use", "list", "language"):
        name = words[0]
    else:
        if words[0] == "use" and len(words) == 1:
            p.error("use needs a profile name")
        p.error(f"unknown command: {' '.join(words)}")
    try:
        if name in NONE:
            remove(directory)
        else:
            use(directory, name)
        current = active(directory)[0] or "none"
        if args.no_restart:
            note = "Not restarted: restart TalkType to apply it."
        else:
            note = restart(run)
    except SwitchError as e:
        print(f"talktype-profile: {e}", file=sys.stderr)
        return 1
    print(f"Profile: {current}. {note}")
    # The language set with `language CODE` stays across profiles (#139):
    # say what it does with this one's engines, or why TalkType won't start.
    info = language_info(directory)
    if info.get("override") is not None or info.get("error") or info.get("stale"):
        text = language_text(info)
        print(text[0].upper() + text[1:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
