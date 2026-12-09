"""`talktype-profile`: list the profiles and switch between them (#125).

A profile is `~/.config/talktype/profiles/NAME.yaml`; the active one is
what the link `~/.config/talktype/profile.yaml` points at (see
`profiles.py`). Switching validates the profile, relinks, and restarts the
`talktype` user service if it is running, so the new profile applies.

    talktype-profile                 list the profiles, mark the active one
    talktype-profile --json          the same as JSON (for Emacs, scripts)
    talktype-profile use NAME        switch to profiles/NAME.yaml
    talktype-profile NAME            the same
    talktype-profile none            remove the link: config.yaml alone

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

from talktype import profiles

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

    Not a path (no separators, no leading dot), not an option (no leading
    dash), not one of the words for no profile, and printable, so listing
    it never writes terminal controls.
    """
    return bool(
        name
        and name.isprintable()
        and not any(sep in name for sep in ("/", "\\", os.sep))
        and not name.startswith((".", "-"))
        and name not in NONE
    )


def available(directory: Path) -> list[str]:
    """The names `use` accepts in `directory`/profiles, sorted."""
    try:
        return sorted(
            path.stem
            for path in (directory / "profiles").glob("*.yaml")
            if path.is_file() and selectable(path.stem)
        )
    except OSError:
        return []


def active(directory: Path) -> tuple[str | None, str]:
    """The active profile's name (None without one) and the link's state.

    The state is `link`, `none`, `missing` (a link whose target is gone)
    or `file` (profile.yaml is a file of its own, not a link). The name is
    the entry of profiles/ the link points at, as `use` wrote it, so it
    matches the listing even if that entry is itself a link; a link to a
    file elsewhere is named by its target path, which matches no listed
    profile.
    """
    link = directory / "profile.yaml"
    if link.is_symlink():
        target = Path(os.path.normpath(directory / os.readlink(link)))
        if target.parent == Path(os.path.normpath(directory / "profiles")):
            name = target.stem
        else:
            name = str(target)
        return name, "link" if link.exists() else "missing"
    if link.exists():
        return None, "file"
    return None, "none"


def listing(directory: Path) -> dict:
    name, state = active(directory)
    return {"active": name, "state": state, "profiles": available(directory)}


def show(directory: Path, as_json: bool) -> str:
    data = listing(directory)
    if as_json:
        return json.dumps(data)
    name, state = data["active"], data["state"]
    if state == "file":
        head = "active: profile.yaml (a file, not a link)"
    elif state == "missing":
        head = f"active: {name!r} (missing)"
    else:
        head = f"active: {name or 'none'}"
    lines = [head]
    for profile in data["profiles"]:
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
    target = directory / "profiles" / f"{name}.yaml"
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


def restart(run=subprocess.run) -> str:
    """Restart the service if it is running; what happened, as a sentence."""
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
            "the profile is switched, but systemd did not say whether TalkType runs"
        ) from None
    state = (asked.stdout or "").strip()
    if state in STOPPED:
        return "The TalkType service is not running; it applies at the next start."
    if state not in RUNNING:
        detail = (asked.stderr or "").strip() or state or f"exit {asked.returncode}"
        raise SwitchError(
            "the profile is switched, but systemd did not say whether TalkType "
            f"runs: {detail}"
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
            f"the profile is switched, but restarting TalkType did not finish in {RESTART_TIMEOUT_S} s; "
            "systemd may still complete it"
        ) from None
    except OSError as e:
        raise SwitchError(
            f"the profile is switched, but restarting TalkType failed: {e}"
        ) from None
    if done.returncode != 0:
        detail = (done.stderr or "").strip()
        raise SwitchError(
            "the profile is switched, but restarting TalkType failed"
            + (f": {detail}" if detail else "")
        )
    return "TalkType restarted."


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="talktype-profile",
        description="List TalkType's profiles (~/.config/talktype/profiles/*.yaml) "
        "or switch to one: link ~/.config/talktype/profile.yaml to it and "
        "restart the talktype user service if it is running.",
        epilog="Forms: (nothing) or list; use NAME, or just NAME; none (or off) "
        "for config.yaml alone.",
    )
    p.add_argument(
        "words", nargs="*", metavar="COMMAND", help="list, use NAME, NAME or none"
    )
    p.add_argument(
        "--json", action="store_true", help="list as JSON: active, state, profiles"
    )
    p.add_argument(
        "--no-restart",
        action="store_true",
        help="switch without restarting the service",
    )
    return p


def main(argv=None, run=subprocess.run) -> int:
    p = parser()
    args = p.parse_args(argv)
    words = args.words
    directory = config_dir()
    if words in ([], ["list"]):
        print(show(directory, args.json))
        return 0
    if len(words) == 2 and words[0] == "use":
        name = words[1]
    elif len(words) == 1 and words[0] not in ("use", "list"):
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
