"""Man pages generated from the argparse parsers (#266).

`talktype(1)`, `talktype-profile(1)` and `talktype-usage(1)` list every
option of the parser that parses it, so a new flag shows up in `man`
without anyone writing it twice. Only the prose around the options (NAME,
FILES, ENVIRONMENT, SEE ALSO) is written here.

No pynput, sounddevice or X: the parsers come from `talktype.cli`,
`talktype.profile_cli` and `talktype.usage`, so `--install-man` and `--man`
work beside a running TalkType (the instance lock is not needed).
"""

import argparse
import os
from importlib import metadata
from pathlib import Path

from talktype import cli, profile_cli, usage

README_URL = "https://github.com/ChristianGeng/talktype#readme"

PAGES = ("talktype", "talktype-profile", "talktype-usage")

SHORT = {
    "talktype": "push-to-talk voice typing for the focused window",
    "talktype-profile": "list and switch TalkType's profiles and dictation language",
    "talktype-usage": "TalkType's dictation minutes, cost and provider balances",
}

INTRO = {
    "talktype": (
        "Press the record key, speak, press it again, and the text lands in the "
        "focused window (terminal, Emacs, browser, IDE). Transcription runs "
        "locally (faster-whisper, NVIDIA Parakeet or Nemotron) or through a "
        "Whisper or OpenAI-compatible API. With streaming, words are typed "
        "while you speak."
    ),
    "talktype-profile": (
        "Works beside a running TalkType: it only reads and links files, and "
        "restarts the talktype user service after a switch."
    ),
    "talktype-usage": (
        "Reads the usage file TalkType appends to and asks the providers that "
        "offer a balance query. Works beside a running TalkType."
    ),
}

FILES = {
    "talktype": (
        ("~/.config/talktype/config.yaml",
         "The configuration, written by the setup wizard. Command-line flags override it."),
        ("~/.config/talktype/profile.yaml",
         "A link to the active profile, merged on top of config.yaml."),
        ("~/.config/talktype/profiles/",
         "The profiles; a folder below it is part of a profile's name."),
        ("~/.config/talktype/language.yaml",
         "The dictation language set by talktype-profile language."),
        ("~/.cache/talktype/history.jsonl",
         "The transcription history, for the re-paste key."),
        ("~/.cache/talktype/usage.jsonl",
         "One line per engine use, for talktype-usage."),
        ("~/.cache/talktype/talktype.lock",
         "The single-instance lock."),
    ),
    "talktype-profile": (
        ("~/.config/talktype/config.yaml", "The configuration the profile is merged on."),
        ("~/.config/talktype/profile.yaml", "The link this command sets."),
        ("~/.config/talktype/profiles/", "The profiles it lists."),
        ("~/.config/talktype/language.yaml", "The dictation language it shows and sets."),
    ),
    "talktype-usage": (
        ("~/.cache/talktype/usage.jsonl", "The usage records it adds up."),
        ("~/.cache/talktype/balances.json", "The provider balances asked for last."),
        ("~/.config/talktype/config.yaml", "The usage: section and the cost_per_min: prices."),
    ),
}

ENVIRONMENT = {
    "talktype": (
        ("TALKTYPE_PROFILE",
         "The profile to use instead of profile.yaml; none for no profile."),
        ("EMACS_SOCKET_NAME", "The Emacs server socket to try first."),
        ("XDG_RUNTIME_DIR", "Where Emacs server sockets and the fallback lock are looked for."),
        ("XDG_DATA_HOME", "Where --install-man writes (default ~/.local/share)."),
    ),
    "talktype-profile": (
        ("XDG_CONFIG_HOME", "The configuration directory's parent (default ~/.config)."),
    ),
    "talktype-usage": (
        ("TALKTYPE_PROFILE", "The profile whose settings are read."),
    ),
}


version = cli.package_version


def parser_for(name: str) -> argparse.ArgumentParser:
    """The parser of a page, with the defaults of no config file."""
    if name == "talktype":
        return cli.build_parser({})
    if name == "talktype-profile":
        return profile_cli.parser()
    if name == "talktype-usage":
        return usage.parser()
    raise KeyError(name)


def esc(text: str) -> str:
    """Text safe inside a roff line: backslashes and hyphens escaped."""
    text = text.replace("\\", "\\e").replace("-", "\\-")
    # Non-ASCII as roff's own code points, so no page depends on the input encoding.
    return "".join(c if ord(c) < 128 else f"\\[u{ord(c):04X}]" for c in text)


def lines_of(text: str) -> list[str]:
    """Text as roff lines; a line starting with . or ' gets \\& in front."""
    out = []
    for line in esc(text).split("\n"):
        if line[:1] in (".", "'"):
            line = "\\&" + line
        out.append(line)
    return out


def paragraphs(text: str) -> list[str]:
    out: list[str] = []
    for block in text.strip().split("\n\n") if text.strip() else []:
        out += [".PP", *lines_of(" ".join(block.split()))]
    return out


def argument(parser: argparse.ArgumentParser, action: argparse.Action) -> str:
    """The metavar of an option or positional, as argparse shows it."""
    if action.nargs == 0:
        return ""
    formatter = parser._get_formatter()
    default = action.dest.upper() if action.option_strings else action.dest
    try:
        return formatter._format_args(action, default)
    except (TypeError, ValueError):
        return default


def help_of(parser: argparse.ArgumentParser, action: argparse.Action) -> str:
    if not action.help or action.help is argparse.SUPPRESS:
        return ""
    return parser._get_formatter()._expand_help(action)


def option_lines(parser: argparse.ArgumentParser) -> list[str]:
    out = []
    for action in parser._actions:
        if not action.option_strings:
            continue
        meta = argument(parser, action)
        names = []
        for flag in action.option_strings:
            item = "\\fB" + esc(flag) + "\\fR"
            if meta:
                item += " \\fI" + esc(meta) + "\\fR"
            names.append(item)
        out += [".TP", ", ".join(names), *lines_of(" ".join(help_of(parser, action).split()))]
    return out


def positional_lines(parser: argparse.ArgumentParser) -> list[str]:
    out = []
    for action in parser._actions:
        if action.option_strings:
            continue
        out += [".TP", "\\fI" + esc(argument(parser, action)) + "\\fR",
                *lines_of(" ".join(help_of(parser, action).split()))]
    return out


def synopsis(name: str, parser: argparse.ArgumentParser) -> list[str]:
    out = ["\\fB" + esc(name) + "\\fR [\\fIOPTIONS\\fR]"]
    for action in parser._actions:
        if not action.option_strings:
            out[0] += " [\\fI" + esc(argument(parser, action)) + "\\fR]"
    return out


def render(name: str) -> str:
    """One page as roff, from its parser."""
    parser = parser_for(name)
    title = name.upper()
    out = [
        '.\\" Generated by talktype.manpage from the argparse parser: do not edit.',
        f'.TH {title} 1 "" "talktype {esc(version())}" "TalkType"',
        ".SH NAME",
        f"{esc(name)} \\- {esc(SHORT[name])}",
        ".SH SYNOPSIS",
        *synopsis(name, parser),
        ".SH DESCRIPTION",
        *paragraphs(parser.description or ""),
        *paragraphs(INTRO[name]),
    ]
    positionals = positional_lines(parser)
    if positionals:
        out += [".SH ARGUMENTS", *positionals]
    out += [".SH OPTIONS", *option_lines(parser)]
    if parser.epilog and parser.epilog.strip():
        out += [".SH EXAMPLES", ".nf", *lines_of(parser.epilog.strip("\n").rstrip()), ".fi"]
    out += [".SH FILES"]
    for path, what in FILES[name]:
        out += [".TP", "\\fI" + esc(path) + "\\fR", *lines_of(what)]
    out += [".SH ENVIRONMENT"]
    for var, what in ENVIRONMENT[name]:
        out += [".TP", "\\fB" + esc(var) + "\\fR", *lines_of(what)]
    others = ", ".join(f"\\fB{esc(p)}\\fR(1)" for p in PAGES if p != name)
    out += [".SH SEE ALSO", others + ".", ".PP", "The README: " + esc(README_URL)]
    return "\n".join(out) + "\n"


def default_dir(environ=None) -> Path:
    """${XDG_DATA_HOME:-~/.local/share}/man/man1"""
    environ = os.environ if environ is None else environ
    base = environ.get("XDG_DATA_HOME") or ""
    root = Path(base) if base and os.path.isabs(base) else Path.home() / ".local" / "share"
    return root / "man" / "man1"


def install(directory=None) -> list[Path]:
    """Write every page as NAME.1 into the directory; the files written."""
    target = Path(directory) if directory else default_dir()
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for name in PAGES:
        path = target / f"{name}.1"
        path.write_text(render(name), encoding="utf-8")
        written.append(path)
    return written
