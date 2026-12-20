#!/usr/bin/env python3
"""
TalkType - Push-to-talk voice typing for your terminal.

Press a hotkey, speak, press again - your words appear wherever you're typing.
Works on Linux, Windows, and macOS with local Whisper transcription.

Usage:
    talktype [--api URL] [--model MODEL] [--hotkey KEY]

Examples:
    talktype                          # Use faster-whisper locally
    talktype --api http://localhost:8002/transcribe  # Use API
    talktype --model small            # Use small model
    talktype --hotkey f8              # Use F8 instead of F9
    talktype --hotkey XF86Tools       # Any X key name (Linux)
    talktype --which-key              # Name of the next key pressed
"""

import argparse
import atexit
import copy
import io
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyperclip
import requests
import sounddevice as sd
try:
    from pynput import keyboard
except ImportError as _keyboard_error:  # no X display: Wayland without XWayland (#274)
    keyboard = None
    KEYBOARD_ERROR = str(_keyboard_error).splitlines()[0] if str(_keyboard_error) else "no keyboard"
from scipy.io import wavfile
import yaml

from talktype import apikey
from talktype import apiprompt
from talktype import autostop
from talktype import capabilities
from talktype import control
from talktype import credit
from talktype import deepgram
from talktype import elevenlabs
from talktype import soniox
from talktype import assemblyai
from talktype import emacssocket
from talktype import emacstext
from talktype import engines
from talktype import gemini
from talktype import gladia
from talktype import language as languages
from talktype import mistral_realtime
from talktype import modifiers
from talktype import nemotron
from talktype import numerals
from talktype import parakeet
from talktype import profile_cli
from talktype import profiles
from talktype import providers as provider_settings
from talktype import realtime
from talktype import replacements
from talktype import speechmatics
from talktype import streaming
from talktype import undo
from talktype import usage
from talktype.hotkey import MODES, PressGate, RecordKey
from talktype.keynames import hotkey_label, hotkey_name, key_identity, x_keysym, x_keysym_name  # noqa: F401

# === Configuration ===
SAMPLE_RATE = 16000
DEFAULT_MODEL = "base"
SYSTEM = platform.system()  # "Linux", "Windows", "Darwin" (macOS)

# Terminal identifiers per OS
TERMINALS = {
    "Linux": [
        "gnome-terminal", "xterm", "konsole", "alacritty", "kitty",
        "terminator", "tilix", "xfce4-terminal", "urxvt", "st",
        "sakura", "guake", "tilda", "hyper", "wezterm",
        "ghostty", "ptyxis", "qterminal",
    ],
    "Windows": [
        "WindowsTerminal", "cmd.exe", "powershell", "pwsh",
        "ConEmu", "mintty", "Hyper", "Terminus"
    ],
    "Darwin": [
        "Terminal", "iTerm", "iTerm2", "Hyper", "kitty",
        "alacritty", "wezterm"
    ]
}


# === State ===
class State:
    IDLE = 0
    RECORDING = 1
    TRANSCRIBING = 2


state = State.IDLE
state_lock = threading.Lock()
audio_chunks: list[np.ndarray] = []
stream: sd.InputStream | None = None
target_window = None
# A recording the control socket started for Emacs (#274): the route is
# "emacs" with the server in emacs_socket_used, and no window is looked at
# (no xdotool, no xprop: that is what Wayland lacks). Cleared when the
# dictation ends, so the other keys go by the window again.
control_emacs = False
# (start, stop) of the record key's handlers, which the control socket drives.
recording_actions = None
# xdotool getactivewindow got no answer when target_window was taken: the
# window is unknown, not merely unnamed (no EWMH), so nothing goes there
# by keys or Ctrl+V (#117). Set with target_window by take_target().
target_lost = False
whisper_model = None
stream_model = None  # Parakeet model for streaming passes (--stream-engine parakeet)
nemotron_engine = None  # Nemotron model (--stream-engine nemotron)
credit_local = None  # the local engine a used-up credit switched to (#153), else None
config = None
history = None  # TranscriptionHistory instance
replacer = replacements.Replacer()  # the config's replacements:, applied before typing
numbers = numerals.Numerals()  # text.numbers: spoken numbers as digits, before replacer
api_key = apikey.ApiKey()  # the API mode's key, read on the first request
hotwords: str | None = None  # text.vocabulary for Whisper to listen for (text.hotwords)
session = None  # StreamingSession while recording with --stream
engine_notes_shown: set[str] = set()  # engine warning lines printed already
recording_guard: autostop.AutoStop | None = None  # this recording's auto-stop, if any
recording_meter: autostop.LoudnessMeter | None = None  # its speech detection, if any
AUTOSTOP_CHECK_S = 1.0  # how often the watchdog asks recording_guard
autostop_clock = time.monotonic  # the auto-stop's clock; tests replace it
last_dictation = undo.LastDictation()  # what the undo key removes
UNDO_TIMEOUT_S = 1  # for each emacsclient or kitten call of the undo key
READY_PAUSE_S = 1.5  # the last status stays this long before READY
CLIPBOARD_RESTORE_S = 1.0  # a session's last paste reads the clipboard first
CLIPBOARD_RESTORE_THREAD = "clipboard-restore"  # tests wait for it by name
EMACS_END_RETRY_S = 0.5  # between tries to close the Emacs dictation region
# ThinkPads send XF86WakeUp for the Fn key itself, before the key it modifies.
FN_KEYSYM = 0x1008FF2B

# Debouncing to prevent double-paste and accidental re-triggers
_last_hotkey_time: float = 0.0
_last_paste_time: float = 0.0
HOTKEY_DEBOUNCE_MS = 300  # Ignore hotkey presses within 300ms
PASTE_DEBOUNCE_MS = 500   # Ignore paste calls within 500ms

# Debug logging for paste investigation (set to True to diagnose issues)
DEBUG_PASTE = False


class TranscriptionHistory:
    """Persists transcriptions to ~/.cache/talktype/history.jsonl for recovery."""

    def __init__(self, max_entries: int = 100):
        self.max_entries = self._limit(max_entries)
        self.cache_dir = Path.home() / ".cache" / "talktype"
        self.history_file = self.cache_dir / "history.jsonl"
        self.pending_audio = self.cache_dir / "pending.wav"
        self._last: dict | None = None
        self._ensure_dir()
        # A lowered limit holds from the start, not from the first
        # dictation: get_last() reads this file.
        self._maybe_trim()

    @staticmethod
    def _limit(value) -> int:
        """`history.limit` as a number of entries; 0 is no limit.

        A YAML value that is no string skips argparse's int(), so None
        (a blank `limit:`), 500.0, 0.5 or .inf can arrive here. A blank
        one is the default; one that is no whole number trims nothing,
        since the start-up trim would delete entries for good.
        """
        if value is None:
            return 100
        if isinstance(value, bool):
            pass
        elif isinstance(value, int):
            return value
        elif isinstance(value, float) and value.is_integer():
            return int(value)
        print(f"⚠️  history.limit {value!r} is no whole number; keeping every entry")
        return 0

    def _ensure_dir(self):
        """Create the cache directory, readable by this user only.

        It holds the dictated text and the last failed recording; an
        existing one made with the default umask is tightened too.
        """
        try:
            self.cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as e:
            # Start anyway: the last text is kept in memory, and every
            # write below already survives a failure.
            print(f"⚠️  History not saved: cannot create {self.cache_dir} "
                  f"({e.strerror or e})")
            return
        try:
            self.cache_dir.chmod(0o700)
        except OSError:
            pass

    def add(self, text: str, raw: str | None = None):
        """Add transcription to history; `raw` is the engine's text before replacements."""
        entry = {"timestamp": datetime.now().isoformat(), "text": text}
        if raw is not None and raw != text:
            entry["raw"] = raw
        self._last = entry
        try:
            data = (json.dumps(entry) + "\n").encode("utf-8")
            if not self._ends_a_line():
                data = b"\n" + data
            with open(self.history_file, "ab") as f:
                f.write(data)
            self._maybe_trim()
        except Exception:
            pass  # Don't crash on history write failure

    def _ends_a_line(self) -> bool:
        """Whether the next entry may start right at the end of the file.

        A crash in the middle of a write leaves half a line; the next
        entry must start on a new one, or it is glued to it and lost too.
        Read apart from the append, so a file that can't be read is still
        written; then a blank line, which costs nothing, is safer.
        """
        try:
            if self.history_file.stat().st_size == 0:
                return True
        except OSError:
            return True  # no file yet
        try:
            with open(self.history_file, "rb") as f:
                f.seek(-1, os.SEEK_END)
                return f.read(1) == b"\n"
        except OSError:
            return False

    def get_last(self) -> str | None:
        """Get last transcription text."""
        if self._last:
            return self._last["text"]
        # Fallback: read from file; a damaged byte costs only its own line.
        try:
            with open(self.history_file, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except Exception:
            return None
        # The newest entry that parses: skip a broken or half-written line.
        for line in reversed(lines):
            text = self._entry_text(line)
            if text is not None:
                return text
        return None

    @staticmethod
    def _entry_text(line: str) -> str | None:
        """The text of a history line, None for a broken one."""
        try:
            text = json.loads(line)["text"]
        except Exception:
            return None
        return text if isinstance(text, str) else None

    def _maybe_trim(self):
        """Trim history file if it exceeds max_entries."""
        keep = self.max_entries
        # 0 (or less): no limit, as `max_s: 0` and the code before #102
        # did; reading it as "keep none" would wipe a history at start.
        if keep <= 0:
            return
        try:
            with open(self.history_file, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            if len(lines) <= keep * 1.5:  # Only trim when 50% over
                return
            # Broken lines take no place: a half-written entry must not
            # push out the last good one.
            good = [
                line if line.endswith("\n") else line + "\n"
                for line in lines
                if self._entry_text(line) is not None
            ]
            if not good:
                return  # nothing readable: leave it for a person to look at
            # Into a new private file (0600, unique, in the cache directory)
            # that replaces the old one when complete: an interrupted trim
            # must not leave the history empty.
            fd, tmp = tempfile.mkstemp(
                dir=self.cache_dir, prefix="history.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.writelines(good[-keep:])
                os.replace(tmp, self.history_file)
            finally:
                Path(tmp).unlink(missing_ok=True)
        except Exception:
            pass

    def save_pending_audio(self, wav_buffer: io.BytesIO):
        """Save audio before transcription attempt."""
        try:
            wav_buffer.seek(0)
            with open(self.pending_audio, "wb") as f:
                f.write(wav_buffer.read())
            wav_buffer.seek(0)  # Reset for transcription
        except Exception:
            pass

    def clear_pending_audio(self):
        """Delete pending audio after successful transcription."""
        try:
            self.pending_audio.unlink(missing_ok=True)
        except Exception:
            pass

    def get_pending_audio(self) -> bytes | None:
        """Get pending audio for retry (expires after 1 hour)."""
        try:
            if self.pending_audio.exists():
                # Check if not too old (1 hour max)
                age = time.time() - self.pending_audio.stat().st_mtime
                if age > 3600:
                    self.clear_pending_audio()
                    return None
                return self.pending_audio.read_bytes()
        except Exception:
            pass
        return None


# === Config File Loading ===
CONFIG_PATH = Path.home() / ".config" / "talktype" / "config.yaml"
# Merged on top of the config: usually a symlink to one of several profiles.
PROFILE_PATH = CONFIG_PATH.with_name("profile.yaml")
active_profile: str | None = None  # the profile's name, for the start-up lines
# What usage records name: the profile's path below profiles/, or
# usage.EXTERNAL_PROFILE for a file elsewhere (its bare name could be another
# profile's, #255).
usage_profile: str | None = None
# language.yaml's language (a code or auto), set by `talktype-profile
# language` on top of the profile (#139); None without one.
language_override: str | None = None
# What transcription.provider resolved to (#130), for parse_args(): the
# provider's stream URL and which key goes where depend on the command line.
provider_resolved: "provider_settings.Resolved | None" = None
# The profile profile.yaml links to, for the credit fallback (#246): the
# `transcription` keys it sets, whether it was chosen by the link (not
# --profile / $TALKTYPE_PROFILE), and, decided by parse_args() with the
# command line, what it selected: the stream engine, the batch API.
profile_keys: set = set()
profile_linked = False
profile_owns = {"stream": False, "batch": False}
# Also for it: config.yaml's `transcription` keys; the link's target as read
# at start (None: profile.yaml was no link); what the command line gave of
# the stream flag, the engines and --api.
base_keys: set = set()
profile_link: str | None = None
cli_values: dict = {}


def profile_path() -> tuple[Path | None, bool]:
    """The profile to read and whether it was asked for by name.

    --profile PATH, else $TALKTYPE_PROFILE, else profile.yaml next to the
    config (optional: missing is fine). `none` or an empty value: no profile.
    """
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--profile")
    chosen = early.parse_known_args()[0].profile
    if chosen is None:
        chosen = os.environ.get("TALKTYPE_PROFILE")
    if chosen is None:
        return PROFILE_PATH, False
    if chosen.strip().lower() in ("", "none"):
        return None, True
    return Path(chosen).expanduser(), True


def with_providers(config: dict, profile_data: dict | None, wants_help: bool) -> dict:
    """config.yaml and the profile merged, the endpoint decided by
    `providers.resolve` (#130); a config error, as for a broken profile.
    Sets `provider_resolved` for parse_args()."""
    global provider_resolved
    provider_resolved = None
    try:
        resolved = provider_settings.resolve(config, profile_data)
    except provider_settings.ProviderError as e:
        print(f"Config error: {e}")
        if wants_help:
            return profiles.merge(config, profile_data or {})
        sys.exit(1)
    provider_resolved = resolved
    return resolved.config


def load_config_file() -> dict:
    """Load config from YAML file if it exists, with the profile on top."""
    global active_profile, language_override, profile_keys, profile_linked
    global base_keys, profile_link, usage_profile
    profile_keys, profile_linked = set(), False
    base_keys, profile_link = set(), None
    config = {}
    if CONFIG_PATH.exists():
        try:
            # UTF-8 whatever the locale: the wizard writes it so (#95), and
            # profiles are read so.
            with open(CONFIG_PATH, encoding="utf-8") as f:
                config = yaml.safe_load(f) or {}
        except Exception:
            pass
    section = config.get("transcription") if isinstance(config, dict) else None
    # Only a set value is explicit, as providers.resolve counts it.
    base_keys = (
        {k for k, v in section.items() if provider_settings._is_set(v)}
        if isinstance(section, dict) else set()
    )
    active_profile = None
    usage_profile = None
    language_override = None
    path, named = profile_path()
    # --help still shows the help with a broken profile, after the error.
    wants_help = any(arg in ("-h", "--help") for arg in sys.argv[1:])
    if path is None:  # config.yaml alone: no language.yaml either
        return with_providers(config, None, wants_help)
    try:
        profile = profiles.read(path, CONFIG_PATH.with_name("profiles"))
        if profile is None and named:
            raise profiles.ProfileError(f"profile {path} does not exist")
        override = languages.read(CONFIG_PATH.parent)
    except (profiles.ProfileError, languages.LanguageError) as e:
        print(f"Config error: {e}")
        if wants_help:
            return config
        sys.exit(1)
    if profile is not None:
        active_profile = profile.name
        usage_profile = profile.name if profile.below_root else usage.EXTERNAL_PROFILE
        section = profile.data.get("transcription")
        profile_keys = set(section) if isinstance(section, dict) else set()
        profile_linked = not named
        if profile_linked and path.is_symlink():
            profile_link = os.readlink(path)
    language_override = override
    resolved = with_providers(
        config, profile.data if profile is not None else None, wants_help
    )
    return languages.apply(resolved, override)


# === Argument Parsing ===
def given_options(parser) -> set[str]:
    """The options (by dest) the command line gave, abbreviations and a
    value equal to the default included: parsed again without defaults."""
    probe = copy.deepcopy(parser)
    for action in probe._actions:
        action.default = argparse.SUPPRESS
    probe._defaults.clear()
    return set(vars(probe.parse_args()))


def provider_after_args(parser, args, trans: dict) -> None:
    """The provider's endpoint against the command line (#130). `--api URL`
    is an explicit URL: its key source is only the command line's own key
    flags. Otherwise a provider that supplied the endpoint gives the final
    stream engine its realtime_url (unless the config or the engine's URL
    flag sets one); a cloud stream engine the provider doesn't name the
    host of is a config error (`providers.stream_url`)."""
    resolved = provider_resolved
    if resolved is None or resolved.selected is None:
        return
    given = given_options(parser)
    if "api" in given:
        for key in provider_settings.KEY_SOURCES:
            if key not in given:
                setattr(args, key, None)
        args.api_url = None
        return
    # A key flag given alone is the one key source, provider used or not:
    # every other source (the provider's, the profile's, config's) is cleared.
    flagged = [k for k in provider_settings.KEY_SOURCES if k in given]
    if flagged:
        for key in provider_settings.KEY_SOURCES:
            if key not in flagged:
                setattr(args, key, None)
    engine = args.stream_engine
    if resolved.used is None or engine not in capabilities.STREAM_URLS:
        return
    url_key = capabilities.STREAM_URLS[engine][0]
    flag_given = url_key in given
    own_url = getattr(args, url_key) if flag_given else trans.get(url_key)
    if isinstance(own_url, str) and not own_url.strip():
        if flag_given:
            return  # parse_args refuses it: "must be text"
        own_url = None
    try:
        url = provider_settings.stream_url(resolved, engine, own_url)
    except provider_settings.ProviderError as e:
        print(f"Config error: {e}")
        sys.exit(1)
    # An explicit flag is never replaced.
    if own_url is None and not flag_given:
        setattr(args, url_key, url)


STREAM_URL_FLAGS = tuple(url_key for url_key, _ in capabilities.STREAM_URLS.values())


def decide_profile_owns(given: set, args=None) -> None:
    """What the linked profile selected, given the command line (#246), and
    the values the command line gave that a fallback profile won't replace."""
    global profile_owns, cli_values
    profile_owns = {
        kind: credit.profile_selected(kind, profile_keys, profile_linked, given, base_keys)
        for kind in ("stream", "batch")
    }
    cli_values = {
        key: getattr(args, key, None)
        for key in ("stream", "stream_engine", "final_engine", "api", *STREAM_URL_FLAGS)
        if args is not None and key in given
    }


def parse_args():
    # Load config file first (CLI args will override)
    file_config = load_config_file()
    hotkeys = file_config.get("hotkeys", {})
    trans = file_config.get("transcription", {})
    ui = file_config.get("ui", {})
    log_section = file_config.get("log") or {}
    if not isinstance(log_section, dict):
        print(f"Config error: log must be a mapping, got {log_section!r}")
        sys.exit(1)
    hist = file_config.get("history", {})
    rec = file_config.get("recording") or {}
    text = file_config.get("text") or {}
    if not isinstance(text, dict):
        print(f"Config error: text must be a mapping, got {text!r}")
        sys.exit(1)

    # Determine API default from config
    api_default = None
    if trans.get("mode") == "api":
        api_default = trans.get("api_url")

    parser = argparse.ArgumentParser(
        description="Push-to-talk voice typing for your terminal.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  talktype                     # Use local faster-whisper
  talktype --api http://localhost:8002/transcribe
  talktype --model small       # Use 'small' model for better accuracy
  talktype --hotkey f8         # Use F8 instead of F9
  talktype --setup             # Run setup wizard
        """
    )
    parser.add_argument(
        "--profile",
        help="Profile merged on top of the config (default: ~/.config/talktype/profile.yaml, "
             "or $TALKTYPE_PROFILE; 'none' for no profile)"
    )
    parser.add_argument(
        "--api", "-a",
        default=api_default,
        help="Whisper API URL (if not set, uses local faster-whisper)"
    )
    parser.add_argument(
        "--api-model",
        default=trans.get("api_model"),
        help="Model name for OpenAI-compatible APIs, Deepgram and ElevenLabs "
             f"(default: {trans.get('api_model') or 'whisper-1'}; Deepgram: {deepgram.DEFAULT_MODEL}; "
             f"ElevenLabs: {elevenlabs.BATCH_MODEL})"
    )
    parser.add_argument(
        "--api-key-env",
        default=trans.get("api_key_env"),
        help="Environment variable with the API key, sent as 'Authorization: Bearer' "
             "('Token' to Deepgram, 'xi-api-key' to ElevenLabs, 'x-gladia-key' to Gladia) (e.g. MISTRAL_API_KEY)"
    )
    parser.add_argument(
        "--api-key-command",
        default=trans.get("api_key_command"),
        help="Command that prints the API key, run on the first request "
             "(e.g. 'gopass show -o api/mistral')"
    )
    parser.add_argument(
        "--model", "-m",
        default=trans.get("model", DEFAULT_MODEL),
        help=f"Whisper model size: tiny, base, small, medium, large-v3 (default: {DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--record-mode",
        choices=MODES,
        default=hotkeys.get("record_mode", "toggle"),
        help="toggle: press to start, press to stop (default); hold: hold to talk; "
             "auto: tap to toggle, hold at least --hold-ms to talk"
    )
    parser.add_argument(
        "--hold-ms",
        type=int,
        default=hotkeys.get("hold_ms", 500),
        help="In auto mode, how long the record key must be held to stop on release "
             "(default: 500)"
    )
    parser.add_argument(
        "--silence-stop-s",
        type=int,
        default=rec.get("silence_stop_s", 60),
        help="Stop recording after this many seconds without speech, with a warning "
             "beep 10 s before; 0: never (default: 60)"
    )
    parser.add_argument(
        "--silence-warn-before-s",
        type=lambda text: autostop.number_or_text(text),
        default=rec.get("silence_warn_before_s"),
        help="Seconds before the silence stop that the warning beep plays; 0: no "
             "warning; must be less than --silence-stop-s (default: 10, none for a "
             "stop of 10 s or less)"
    )
    parser.add_argument(
        "--max-recording-s",
        dest="max_s",
        type=int,
        default=rec.get("max_s", 600),
        help="Stop recording after this many seconds in any case; 0: no limit (default: 600)"
    )
    parser.add_argument(
        "--hotkey", "-k",
        default=hotkeys.get("record", "f9"),
        help="Hotkey to use (default: f9). Examples: f10, pause, scroll_lock, menu"
    )
    parser.add_argument(
        "--language", "-l",
        default=trans.get("language"),
        help="Language code for transcription (default: auto-detect)"
    )
    parser.add_argument(
        "--stream",
        action=argparse.BooleanOptionalAction,
        default=trans.get("streaming", False),
        help="Type words while you are still speaking (mode local; see --stream-engine)"
    )
    parser.add_argument(
        "--cpu-threads",
        type=int,
        default=trans.get("cpu_threads", min(8, os.cpu_count() or 4)),
        help="CPU threads for the local model (default: up to 8; faster-whisper alone uses 4)"
    )
    parser.add_argument(
        "--stream-engine",
        choices=engines.ENGINES,
        default=trans.get("stream_engine", "whisper"),
        help="Engine for streaming (default: whisper). parakeet, nemotron, openai-realtime, "
             "mistral-realtime, deepgram-realtime, elevenlabs-realtime, gemini-realtime and "
             "speechmatics-realtime, soniox-realtime, assemblyai-realtime and gladia-realtime "
             "need their extras; "
             "nemotron streams natively, each chunk decoded once; openai-realtime, "
             "mistral-realtime, deepgram-realtime, elevenlabs-realtime, gemini-realtime, "
             "speechmatics-realtime, soniox-realtime, assemblyai-realtime and gladia-realtime "
             "send the audio to "
             "OpenAI's Realtime API, Mistral's Voxtral Realtime, Deepgram, ElevenLabs Scribe "
             "Realtime, Gemini Transcribe Live, Speechmatics, Soniox, AssemblyAI or Gladia "
             "while you speak"
    )
    parser.add_argument(
        "--stream-output",
        choices=["auto", "emacs", "kitty", "type", "paste"],
        default=trans.get("stream_output", "auto"),
        help="How streamed words reach the window: auto (default: emacsclient into Emacs, "
             "kitty remote control in kitty, one Ctrl+Shift+V paste per chunk "
             "(terminal-paste) in other Linux terminals such as GNOME Terminal, "
             "Tilix or Alacritty, but not xterm or urxvt; else keystrokes, pasting "
             "chunks with non-ASCII characters), emacs (emacsclient and talktype.el), kitty, "
             "type (keystrokes via xdotool) or paste (clipboard and Ctrl+V per chunk)"
    )
    parser.add_argument(
        "--credit-fallback",
        nargs="?",
        const="local",
        default=trans.get("credit_fallback", "local"),
        metavar="{local,error,off}",
        help="When a cloud engine's credit or quota is used up: local (default) transcribes "
             "that recording locally (Nemotron if installed, else Whisper, loaded on demand "
             "if nothing local runs) and streams with it until TalkType restarts; error shows "
             "a clear ❌ CREDIT status, keeps the recording for the retry key and refuses "
             "further dictations with that engine; off is an ordinary stream failure. "
             "true means local, false off"
    )
    parser.add_argument(
        "--no-credit-fallback",
        dest="credit_fallback",
        action="store_const",
        const="off",
        help="The same as --credit-fallback off"
    )
    parser.add_argument(
        "--stream-tail",
        action=argparse.BooleanOptionalAction,
        default=trans.get("stream_tail", True),
        help="In Emacs, show the words a whisper or parakeet pass has not settled "
             "on yet, or deepgram-realtime's interim result, elevenlabs-realtime's "
             "or speechmatics-realtime's or assemblyai-realtime's or gladia-realtime's "
             "partial transcript or "
             "soniox-realtime's provisional words, dimmed after the settled "
             "text, rewritten every pass (default: on)"
    )
    parser.add_argument(
        "--numbers",
        action=argparse.BooleanOptionalAction,
        default=text.get("numbers", True),
        help='Write spoken numbers as digits ("ninety nine" as 99); needs --language '
             "set to en, de, fr, es, pt, it or nl (default: on)"
    )
    parser.add_argument(
        "--hotwords",
        action=argparse.BooleanOptionalAction,
        default=text.get("hotwords", True),
        help="Give Whisper the vocabulary (text.vocabulary) as hotwords, so it hears "
             "those terms better; Whisper only (default: on)"
    )
    parser.add_argument(
        "--api-vocabulary",
        action=argparse.BooleanOptionalAction,
        default=text.get("api_vocabulary", False),
        help="Send the vocabulary (text.vocabulary) with every API request, as the "
             "prompt (OpenAI, OpenRouter) or context_bias (Mistral); the terms leave "
             "this machine with the recording (default: off)"
    )
    parser.add_argument(
        "--verbatim",
        action=argparse.BooleanOptionalAction,
        default=text.get("verbatim", True),
        help="Keep filler words and disfluencies (uh, um) as the provider writes "
             "them; --no-verbatim asks ElevenLabs (no_verbatim) and Deepgram "
             "(filler_words=false) to leave them out; the other engines have no "
             "such switch (default: on)"
    )
    parser.add_argument(
        "--prompt",
        default=text.get("prompt"),
        help="Free text sent as the prompt where the engine takes one: OpenAI "
             "realtime (not gpt-realtime-whisper), OpenAI-compatible APIs, the "
             "Whisper server and local Whisper (initial_prompt); after the "
             "vocabulary, within 600 characters (default: none)"
    )
    parser.add_argument(
        "--kitty-socket",
        default=trans.get("kitty_socket", "unix:@kitty"),
        help="kitty's remote-control socket, as set by listen_on in kitty.conf; "
             "{kitty_pid} is filled in from the focused window (default: unix:@kitty)"
    )
    parser.add_argument(
        "--kitten",
        default=trans.get("kitten") or shutil.which("kitten") or "kitten",
        help="Path of kitty's kitten command (default: found on PATH)"
    )
    parser.add_argument(
        "--emacsclient",
        default=trans.get("emacsclient") or shutil.which("emacsclient") or "emacsclient",
        help="Path of the emacsclient command for the emacs route (default: found on PATH)"
    )
    parser.add_argument(
        "--emacs-socket",
        default=trans.get("emacs_socket"),
        help="Emacs server socket name or path, as emacsclient -s takes it "
             "(default: EMACS_SOCKET_NAME, then the sockets in $XDG_RUNTIME_DIR/emacs, "
             "the one of the focused Emacs frame)"
    )
    parser.add_argument(
        "--final-engine",
        choices=engines.FINAL_ENGINES,
        default=trans.get("final_engine"),
        help="Engine for the transcription after you stop (default: the streaming engine "
             "when streaming, else whisper; mixing engines can repeat a word). api: retry, "
             "the final pass and what Nemotron heard nothing in go to transcription.api_url"
    )
    parser.add_argument(
        "--parakeet-model",
        default=trans.get("parakeet_model", parakeet.DEFAULT_MODEL),
        help=f"onnx-asr model name for --stream-engine parakeet (default: {parakeet.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--nemotron-model",
        default=trans.get("nemotron_model", nemotron.DEFAULT_MODEL),
        help=f"Hugging Face repo of the Nemotron ONNX export (default: {nemotron.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--nemotron-threads",
        type=int,
        default=trans.get("nemotron_threads", 4),
        help="CPU threads for Nemotron (default: 4; on laptops with efficiency cores, "
             "more threads were slower)"
    )
    parser.add_argument(
        "--realtime-model",
        # Only absent or null means the default: `false` must be a config error.
        default=realtime.DEFAULT_MODEL if trans.get("realtime_model") is None else trans.get("realtime_model"),
        help=f"Transcription model for --stream-engine openai-realtime (default: {realtime.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--realtime-url",
        default=realtime.DEFAULT_URL if trans.get("realtime_url") is None else trans.get("realtime_url"),
        help=f"WebSocket URL for --stream-engine openai-realtime (default: {realtime.DEFAULT_URL})"
    )
    parser.add_argument(
        "--mistral-realtime-model",
        default=(
            mistral_realtime.DEFAULT_MODEL
            if trans.get("mistral_realtime_model") is None
            else trans.get("mistral_realtime_model")
        ),
        help="Transcription model for --stream-engine mistral-realtime "
             f"(default: {mistral_realtime.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--mistral-realtime-url",
        default=(
            mistral_realtime.DEFAULT_URL
            if trans.get("mistral_realtime_url") is None
            else trans.get("mistral_realtime_url")
        ),
        help="WebSocket URL for --stream-engine mistral-realtime, without the model "
             f"(default: {mistral_realtime.DEFAULT_URL})"
    )
    parser.add_argument(
        "--mistral-realtime-delay-ms",
        type=int,
        default=(
            mistral_realtime.DEFAULT_DELAY_MS
            if trans.get("mistral_realtime_delay_ms") is None
            else trans.get("mistral_realtime_delay_ms")
        ),
        help="How far mistral-realtime's text may lag the speech, in ms: lower types "
             "sooner, higher is more accurate; 80 to 1200 in steps of 80, or 2400 "
             f"(default: {mistral_realtime.DEFAULT_DELAY_MS})"
    )
    parser.add_argument(
        "--deepgram-realtime-model",
        default=(
            deepgram.DEFAULT_MODEL
            if trans.get("deepgram_realtime_model") is None
            else trans.get("deepgram_realtime_model")
        ),
        help=f"Model for --stream-engine deepgram-realtime (default: {deepgram.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--deepgram-realtime-url",
        default=(
            deepgram.DEFAULT_URL
            if trans.get("deepgram_realtime_url") is None
            else trans.get("deepgram_realtime_url")
        ),
        help="WebSocket URL for --stream-engine deepgram-realtime; its query may set "
             f"Deepgram options such as endpointing (default: {deepgram.DEFAULT_URL})"
    )
    parser.add_argument(
        "--elevenlabs-realtime-model",
        default=(
            elevenlabs.DEFAULT_MODEL
            if trans.get("elevenlabs_realtime_model") is None
            else trans.get("elevenlabs_realtime_model")
        ),
        help=f"Model for --stream-engine elevenlabs-realtime (default: {elevenlabs.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--elevenlabs-realtime-url",
        default=(
            elevenlabs.DEFAULT_URL
            if trans.get("elevenlabs_realtime_url") is None
            else trans.get("elevenlabs_realtime_url")
        ),
        help="WebSocket URL for --stream-engine elevenlabs-realtime; its query may set "
             "ElevenLabs options such as vad_silence_threshold_secs "
             f"(default: {elevenlabs.DEFAULT_URL})"
    )
    parser.add_argument(
        "--speechmatics-realtime-model",
        default=(
            speechmatics.DEFAULT_MODEL
            if trans.get("speechmatics_realtime_model") is None
            else trans.get("speechmatics_realtime_model")
        ),
        help="Model for --stream-engine speechmatics-realtime: enhanced, standard, or "
             "melia-1 / oak-1, which detect the language "
             f"(default: {speechmatics.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--speechmatics-realtime-url",
        default=(
            speechmatics.DEFAULT_URL
            if trans.get("speechmatics_realtime_url") is None
            else trans.get("speechmatics_realtime_url")
        ),
        help="WebSocket URL for --stream-engine speechmatics-realtime: the region "
             f"(default: {speechmatics.DEFAULT_URL}, EU)"
    )
    parser.add_argument(
        "--speechmatics-max-delay",
        type=float,
        default=trans.get("speechmatics_max_delay", speechmatics.DEFAULT_MAX_DELAY),
        help="For --stream-engine speechmatics-realtime: seconds a final transcript may "
             "lag the speech, 0.7 to 4; lower types sooner, higher is more accurate "
             f"(default: {speechmatics.DEFAULT_MAX_DELAY:g})"
    )
    parser.add_argument(
        "--soniox-realtime-model",
        default=(
            soniox.DEFAULT_MODEL
            if trans.get("soniox_realtime_model") is None
            else trans.get("soniox_realtime_model")
        ),
        help=f"Model for --stream-engine soniox-realtime (default: {soniox.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--soniox-realtime-url",
        default=(
            soniox.DEFAULT_URL
            if trans.get("soniox_realtime_url") is None
            else trans.get("soniox_realtime_url")
        ),
        help=f"WebSocket URL for --stream-engine soniox-realtime (default: {soniox.DEFAULT_URL})"
    )
    parser.add_argument(
        "--assemblyai-realtime-model",
        default=(
            assemblyai.DEFAULT_MODEL
            if trans.get("assemblyai_realtime_model") is None
            else trans.get("assemblyai_realtime_model")
        ),
        help=f"Model (speech_model) for --stream-engine assemblyai-realtime (default: {assemblyai.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--assemblyai-realtime-url",
        default=(
            assemblyai.DEFAULT_URL
            if trans.get("assemblyai_realtime_url") is None
            else trans.get("assemblyai_realtime_url")
        ),
        help=f"WebSocket URL for --stream-engine assemblyai-realtime (default: {assemblyai.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gladia-realtime-model",
        default=(
            gladia.DEFAULT_MODEL
            if trans.get("gladia_realtime_model") is None
            else trans.get("gladia_realtime_model")
        ),
        help=f"Model for --stream-engine gladia-realtime (default: {gladia.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--gladia-realtime-url",
        default=(
            gladia.DEFAULT_URL
            if trans.get("gladia_realtime_url") is None
            else trans.get("gladia_realtime_url")
        ),
        help="https URL of the init request for --stream-engine gladia-realtime, which "
             f"answers with the WebSocket URL (default: {gladia.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gemini-realtime-model",
        default=(
            gemini.DEFAULT_MODEL
            if trans.get("gemini_realtime_model") is None
            else trans.get("gemini_realtime_model")
        ),
        help=f"Model for --stream-engine gemini-realtime (default: {gemini.DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--gemini-realtime-url",
        default=(
            gemini.DEFAULT_URL
            if trans.get("gemini_realtime_url") is None
            else trans.get("gemini_realtime_url")
        ),
        help="WebSocket URL for --stream-engine gemini-realtime, without the key (TalkType "
             f"adds it as the key query parameter) (default: {gemini.DEFAULT_URL})"
    )
    parser.add_argument(
        "--gemini-silence-ms",
        type=int,
        default=trans.get("gemini_silence_ms", gemini.DEFAULT_SILENCE_MS),
        help="For --stream-engine gemini-realtime: milliseconds of silence after which the "
             "server ends a turn, with high end-of-speech sensitivity; 0 sends nothing "
             f"(Google's default) (default: {gemini.DEFAULT_SILENCE_MS})"
    )
    parser.add_argument(
        "--type-interim",
        action=argparse.BooleanOptionalAction,
        default=trans.get("type_interim"),
        help="For the cloud stream engines with interim results (deepgram-realtime, "
             "elevenlabs-realtime, gemini-realtime, speechmatics-realtime, soniox-realtime, "
             "assemblyai-realtime, gladia-realtime) outside Emacs: type the interim words "
             "that two interim results agree on before the final text arrives; typed words "
             "are never corrected (default: off; for gemini-realtime "
             "--gemini-type-interim when unset)"
    )
    parser.add_argument(
        "--gemini-type-interim",
        action=argparse.BooleanOptionalAction,
        default=trans.get("gemini_type_interim", False),
        help="For --stream-engine gemini-realtime outside Emacs: type the interim words "
             "that two interim results agree on before the final text arrives; typed "
             "words are never corrected (default: off)"
    )
    parser.add_argument(
        "--stream-interval",
        type=float,
        default=trans.get("stream_interval", 1.0),
        help="Seconds between re-transcriptions while streaming (default: 1.0)"
    )
    parser.add_argument(
        "--minimal", "-M",
        action="store_true",
        default=ui.get("minimal", False),
        help="Minimal UI - only show status (great for demos)"
    )
    parser.add_argument(
        "--log-dictated-text",
        action=argparse.BooleanOptionalAction,
        default=log_section.get("dictated_text", False),
        help="Show the dictated words in the status lines even when stdout is not "
             "a terminal (the systemd journal); by default only a word count "
             "(default: off)"
    )
    parser.add_argument(
        "--history-limit",
        type=int,
        default=hist.get("limit", 100),
        help="Maximum transcriptions to keep in history (default: 100)"
    )
    # Re-paste and retry take a key away from every window, and are rarely
    # needed (the paste route seldom fails; the local model saves no retry
    # audio for Nemotron), so they are unbound unless configured.
    parser.add_argument(
        "--recovery-hotkey",
        default=hotkeys.get("recovery"),
        help="Hotkey to re-paste the last transcription (default: none)"
    )
    parser.add_argument(
        "--retry-hotkey",
        default=hotkeys.get("retry"),
        help="Hotkey to retry a failed transcription from saved audio (default: none)"
    )
    parser.add_argument(
        "--undo-hotkey",
        default=hotkeys.get("undo"),
        help="Hotkey to remove the last dictation, in Emacs and in a kitty prompt (default: none)"
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run setup wizard (reconfigure settings)"
    )
    parser.add_argument(
        "--which-key",
        action="store_true",
        help="Print the name of the next key pressed, for hotkeys.record, and exit"
    )
    # Run by talktype.cli without this module (no pynput, no sounddevice): they
    # are here for --help and for a command line that reaches the app anyway (#263).
    parser.add_argument(
        "--file", metavar="PATH",
        help="Transcribe this audio or video file with the final engine, print the text "
             "and exit; needs no display or microphone and runs beside the service"
    )
    parser.add_argument(
        "--output", "-o", metavar="FILE",
        help="With --file: write the text to FILE instead of stdout"
    )
    args = parser.parse_args()
    # talktype.cli runs --file before this module loads; one that gets here
    # (an option it did not recognise) must not start a dictation (#263).
    if args.output and not args.file:
        parser.error("--output needs --file")
    if args.file:
        parser.error("--file was not recognised by the command's entry point; write it as --file PATH")
    if args.which_key:
        return args
    # YAML values bypass argparse's choices; `stream_engine:` left empty is the default.
    if args.stream_engine is None:
        args.stream_engine = "whisper"
    for key, allowed in (("stream_engine", engines.ENGINES), ("final_engine", engines.FINAL_ENGINES)):
        value = getattr(args, key)
        if value is not None and value not in allowed:
            parser.error(f"transcription.{key} must be one of {', '.join(allowed)}, got {value!r}")
    try:
        args.credit_fallback = credit.mode(args.credit_fallback)  # true: local, false: off (#238)
    except ValueError as e:
        parser.error(str(e))
    try:
        args.credit_fallback_profile = credit.profile_setting(trans.get("credit_fallback_profile"))
    except ValueError as e:
        parser.error(str(e))
    # The API's address also without mode: api, for final_engine: api (#91).
    args.api_url = trans.get("api_url")
    provider_after_args(parser, args, trans)
    decide_profile_owns(given_options(parser), args)
    # Recovery and retry may stay unbound; recording needs a key.
    if not args.setup and get_hotkey(args.hotkey) is None:
        parser.error("hotkeys.record must name a key, such as f10")
    undo_key = get_hotkey(args.undo_hotkey)
    if undo_key is not None and undo_key == get_hotkey(args.hotkey):
        parser.error(f"hotkeys.undo must differ from hotkeys.record ({args.undo_hotkey})")
    # Empty means unset: final_engine api then falls back to Whisper.
    if isinstance(args.api_url, str) and not args.api_url.strip():
        args.api_url = None
    # The endpoint in use: --api overrides transcription.api_url.
    endpoint = args.api or args.api_url
    if endpoint is not None and not (isinstance(endpoint, str) and endpoint.strip()):
        parser.error(f"transcription.api_url must be text, got {endpoint!r}")
    if endpoint and (args.api or args.final_engine == "api"):
        try:
            urllib.parse.urlsplit(endpoint)
        except ValueError as e:  # e.g. "http://[::1": the start-up line would crash
            parser.error(f"transcription.api_url is not a URL: {e}")
    for key in ("api_key_env", "api_key_command"):
        value = getattr(args, key)
        if value is not None and not (isinstance(value, str) and value.strip()):
            parser.error(f"transcription.{key} must be text, got {value!r}")
    for key in (
        "realtime_model", "realtime_url", "mistral_realtime_model", "mistral_realtime_url",
        "deepgram_realtime_model", "deepgram_realtime_url",
        "elevenlabs_realtime_model", "elevenlabs_realtime_url",
        "gemini_realtime_model", "gemini_realtime_url",
        "speechmatics_realtime_model", "speechmatics_realtime_url",
        "soniox_realtime_model", "soniox_realtime_url",
        "assemblyai_realtime_model", "assemblyai_realtime_url",
        "gladia_realtime_model", "gladia_realtime_url",
    ):
        value = getattr(args, key)
        if not (isinstance(value, str) and value.strip()):
            parser.error(f"transcription.{key} must be text, got {value!r}")
    silence = args.gemini_silence_ms
    if silence is not None and (isinstance(silence, bool) or not isinstance(silence, int) or silence < 0):
        parser.error(f"transcription.gemini_silence_ms must be a whole number of milliseconds, got {silence!r}")
    if not isinstance(args.gemini_type_interim, bool):
        parser.error(f"transcription.gemini_type_interim must be true or false, got {args.gemini_type_interim!r}")
    if args.type_interim is not None and not isinstance(args.type_interim, bool):
        parser.error(f"transcription.type_interim must be true or false, got {args.type_interim!r}")
    url_key = {
        "openai-realtime": "realtime_url",
        "mistral-realtime": "mistral_realtime_url",
        "deepgram-realtime": "deepgram_realtime_url",
        "elevenlabs-realtime": "elevenlabs_realtime_url",
        "gemini-realtime": "gemini_realtime_url",
        "speechmatics-realtime": "speechmatics_realtime_url",
        "soniox-realtime": "soniox_realtime_url",
        "assemblyai-realtime": "assemblyai_realtime_url",
        "gladia-realtime": "gladia_realtime_url",
    }
    if args.stream_engine in url_key:
        key = url_key[args.stream_engine]
        url = getattr(args, key)
        # Gladia's key goes with an HTTP request: https, or http to this machine.
        schemes = ("https", "http") if args.stream_engine == "gladia-realtime" else ("wss", "ws")
        try:
            parts = urllib.parse.urlsplit(url)
            safe = safe_for_key(url) and parts.scheme in schemes and bool(parts.hostname)
        except ValueError:
            safe = False
        if not safe:
            # The key goes with the connection: wss, or ws to this machine.
            if schemes[0] == "https":
                parser.error(f"transcription.{key} must be an https:// URL (http:// only to this machine)")
            parser.error(f"transcription.{key} must be a wss:// URL (ws:// only to this machine)")
    # Checked only when used, like the URL: a profile with another engine
    # must not fail on it.
    if args.stream_engine == "mistral-realtime" and not mistral_realtime.valid_delay(
        args.mistral_realtime_delay_ms
    ):
        parser.error(
            "transcription.mistral_realtime_delay_ms must be 80 to 1200 in steps of 80, "
            f"or 2400, got {args.mistral_realtime_delay_ms!r}"
        )
    if args.stream and not args.api and args.stream_engine == "speechmatics-realtime":
        if not speechmatics.valid_max_delay(args.speechmatics_max_delay):
            parser.error(
                "transcription.speechmatics_max_delay must be 0.7 to 4 seconds, "
                f"got {args.speechmatics_max_delay!r}"
            )
    if (
        args.stream
        and not args.api
        and args.stream_engine == "elevenlabs-realtime"
        and elevenlabs.unsupported(args.elevenlabs_realtime_url)
    ):
        given = ", ".join(elevenlabs.unsupported(args.elevenlabs_realtime_url))
        parser.error(
            f"transcription.elevenlabs_realtime_url: {given} is not supported; "
            "TalkType types the committed transcript as it is"
        )
    if not isinstance(args.log_dictated_text, bool):
        parser.error(f"log.dictated_text must be true or false, got {args.log_dictated_text!r}")
    if not isinstance(args.numbers, bool):
        parser.error(f"text.numbers must be true or false, got {args.numbers!r}")
    if not isinstance(args.hotwords, bool):
        parser.error(f"text.hotwords must be true or false, got {args.hotwords!r}")
    if not isinstance(args.api_vocabulary, bool):
        parser.error(f"text.api_vocabulary must be true or false, got {args.api_vocabulary!r}")
    if not isinstance(args.verbatim, bool):
        parser.error(f"text.verbatim must be true or false, got {args.verbatim!r}")
    if args.prompt is not None and not isinstance(args.prompt, str):
        parser.error(f"text.prompt must be text, got {type(args.prompt).__name__}")
    args.prompt = (args.prompt or "").strip() or None
    # bool is an int subclass, so `hold_ms: true` must be caught by name.
    if isinstance(args.hold_ms, bool) or not isinstance(args.hold_ms, int) or args.hold_ms < 0:
        parser.error(f"hotkeys.hold_ms must be a whole number of milliseconds >= 0, got {args.hold_ms!r}")
    for key, value in (("silence_stop_s", args.silence_stop_s), ("max_s", args.max_s)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            parser.error(f"recording.{key} must be a whole number of seconds >= 0 (0: off), got {value!r}")
    try:
        args.silence_warn_s = autostop.resolve_warning(
            args.silence_stop_s, args.silence_warn_before_s)
    except ValueError as error:
        parser.error(str(error))
    try:
        args.sounds = parse_sounds(file_config.get("sounds"))
        args.replacements = replacements.parse(file_config.get("replacements"))
        args.vocabulary, warnings = replacements.read_vocabulary(
            text.get("vocabulary"), text.get("vocabulary_files")
        )
        args.spellings = replacements.vocabulary(args.vocabulary)
        # Prices of each dictation's usage record, and the balance keys (#138).
        args.cost_per_min = capabilities.cost_overrides(file_config)
        # The stream in effect (flags over the file), for the Soniox key.
        args.usage = usage.settings(file_config, {
            "stream_engine": args.stream_engine,
            "soniox_realtime_url": args.soniox_realtime_url,
            "api_key_env": args.api_key_env,
            "api_key_command": args.api_key_command,
        })
    except ValueError as e:
        print(f"Config error: {e}")
        sys.exit(1)
    for warning in warnings:
        print(f"Warning: {warning}")
    return args


# === Dependency Checks ===
def check_dependencies():
    """Verify system dependencies based on OS."""
    if SYSTEM == "Linux":
        missing = []
        for cmd in ("xdotool", "xclip"):
            try:
                subprocess.run(["which", cmd], capture_output=True, check=True)
            except (subprocess.CalledProcessError, FileNotFoundError):
                missing.append(cmd)
        if missing:
            print(f"Missing Linux dependencies: {', '.join(missing)}")
            print(f"Install with: sudo apt install {' '.join(missing)}")
            sys.exit(1)

    # Check microphone
    try:
        devices = sd.query_devices()
        if not any(d['max_input_channels'] > 0 for d in devices):
            print("No microphone detected!")
            sys.exit(1)
    except Exception as e:
        print(f"Audio device error: {e}")
        sys.exit(1)


def load_whisper_model():
    """Load local Whisper model if not using API.

    Not either while a cloud engine (engines.CLOUD) streams and the
    API retries: nothing runs locally then (#126, #132, #135).
    """
    global whisper_model
    if not config.api:
        check_realtime()
    if config.api:
        # Test API connection
        try:
            health_url = config.api.rsplit('/', 1)[0] + "/health"
            resp = requests.get(health_url, timeout=2)
            info = resp.json()
            print(f"Using Whisper API: model={info.get('default_model', 'unknown')}")
        except:
            print(f"Using Whisper API: {config.api}")
    elif not needs_local_model():
        print(f"No local model: {config.stream_engine} streams, the API retries")
    else:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            used = ([config.stream_engine] if config.stream else []) + [config.final_engine]
            sys.exit(engines.whisper_missing(engines.install_command(engines.extras(used))))
        print(f"Loading Whisper model '{config.model}'... (first run downloads ~150MB)")
        whisper_model = WhisperModel(
            config.model, device="auto", compute_type="auto", cpu_threads=config.cpu_threads
        )
        print("Model loaded.")
        load_hotwords()
        load_engines()


def load_hotwords():
    """Set `hotwords` from the vocabulary (text.hotwords), for every Whisper call."""
    global hotwords
    hotwords = None
    terms = getattr(config, "vocabulary", [])
    if not (getattr(config, "hotwords", False) and terms):
        return
    # Whisper's own tokenizer (faster-whisper >= 1.0.2, as hotwords are).
    tokenizer = whisper_model.hf_tokenizer

    def count(text):
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    hotwords, fit = engines.whisper_hotwords(terms, count)
    rest = f"; the other {len(terms) - fit} don't fit Whisper's prompt" if fit < len(terms) else ""
    print(f"Whisper hotwords: {fit} vocabulary terms{rest}")


def check_realtime():
    """Import the realtime extra's WebSocket client at start, when it streams.

    engines.choose only finds the module; one that is there but fails to
    import falls back like a local engine that fails to load, instead of
    failing every dictation.
    """
    if not (config.stream and config.stream_engine in engines.CLOUD):
        return
    try:
        import websockets.sync.client  # noqa: F401
    except Exception as error:  # ImportError, or a module failing as it loads
        reason = str(error).splitlines()[0] if str(error) else type(error).__name__
        warn_engines(resolve_engines({config.stream_engine: reason}))


def needs_local_model() -> bool:
    """Whether Whisper loads (with mode local): not if a cloud engine
    (engines.CLOUD) streams and final_engine is api, as then nothing
    transcribes locally (#126, #132, #135, #134, #171, #200)."""
    return not (
        config.stream and config.stream_engine in engines.CLOUD and config.final_engine == "api"
    )


def engines_to_load() -> list[str]:
    """The optional engines that stream or make the final pass."""
    # NemotronSession.finish() is the final pass: final_engine is not loaded then.
    nemotron_streams = config.stream and config.stream_engine == "nemotron"
    used = {config.stream_engine} if config.stream else set()
    if not nemotron_streams:
        used.add(config.final_engine)
    return [engine for engine in ("parakeet", "nemotron") if engine in used]


def load_engines():
    """Load Parakeet and Nemotron as engines_to_load() needs them.

    One whose extra imports but fails to load (half installed, a dependency
    missing) falls back like a missing extra: warn and go on with another.
    A model that can't be downloaded or loaded (engines.ModelError) falls
    back too, with the loader's advice instead of the install command.
    """
    failed, loaded = {}, set()
    while todo := [engine for engine in engines_to_load() if engine not in loaded]:
        engine = todo[0]
        try:
            {"parakeet": load_stream_model, "nemotron": load_nemotron}[engine]()
        except (ImportError, SystemExit) as error:
            reason = str(error).splitlines()[0] if str(error) else type(error).__name__
            if isinstance(error, engines.ModelError):
                reason = engines.ModelFailure(reason)  # no install command (#118)
            failed[engine] = reason
            warn_engines(resolve_engines(failed))
        else:
            loaded.add(engine)


def load_stream_model():
    """Load Parakeet for the streaming passes and/or the final pass."""
    global stream_model
    print(f"Loading Parakeet model '{config.parakeet_model}'... (first run downloads ~640MB)")
    stream_model = parakeet.load(config.parakeet_model, cpu_threads=config.cpu_threads)
    print("Parakeet loaded.")


def load_nemotron():
    """Load Nemotron for native streaming and/or the final pass."""
    global nemotron_engine
    print(f"Loading Nemotron model '{config.nemotron_model}'... (first run downloads ~790MB)")
    nemotron_engine = nemotron.load(config.nemotron_model, cpu_threads=config.nemotron_threads)
    print("Nemotron loaded.")


# === Audio Feedback ===
BEEP_FADE_S = 0.005


def beep_wave(freq: float, duration: float, volume: float = 0.12) -> np.ndarray:
    """A sine tone with short linear fades, so it doesn't click at either end."""
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), False)
    wave = volume * np.sin(2 * np.pi * freq * t)
    fade = min(int(SAMPLE_RATE * BEEP_FADE_S), len(wave) // 2)
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, endpoint=False)
        wave[:fade] *= ramp
        wave[-fade:] *= ramp[::-1]
    return wave.astype(np.float32)


def beep(freq: float, duration: float, volume: float = 0.12, latency: str = "low") -> bool:
    """Play beep without blocking; returns whether playback started.

    The stop beep asks for "high" latency: it plays while the final pass
    starts, and a busy CPU starved the default low-latency stream, so the
    beep stuttered and sounded like two. The other cues stay prompt.
    """
    try:
        sd.play(beep_wave(freq, duration, volume), SAMPLE_RATE, latency=latency)
        return True
    except Exception as error:
        log_beep_error(error, freq, duration, latency)
        return False  # audio errors never stop a recording


# Failures already logged (type, message, PortAudio code, output device), so a
# device that keeps failing fills the journal with one line, not one per beep
# (#161). A key is added only after its line was written.
_beep_errors_logged: set = set()
_beep_errors_pending: set = set()  # being diagnosed now, so none piles up
_beep_errors_lock = threading.Lock()  # beeps come from several threads
BEEP_DIAGNOSIS_THREAD = "beep-diagnosis"


def beep_device_info() -> str:
    """The output device PortAudio would use, for the beep error line.

    Never raises: asking can fail for the very reason the beep did.
    """
    try:
        default = sd.default.device
        configured = list(default) if isinstance(default, (tuple, list)) else default
    except Exception as error:
        configured = f"unknown ({type(error).__name__})"
    try:
        info = sd.query_devices(kind="output")
        device = (f"{info['name']!r} index={info.get('index')} "
                  f"hostapi={info.get('hostapi')} "
                  f"default_samplerate={info.get('default_samplerate')} "
                  f"max_output_channels={info.get('max_output_channels')}")
    except Exception as error:
        device = f"no output device ({type(error).__name__}: {error})"
    return f"configured={configured} output={device}"


def log_beep_error(error: Exception, freq: float, duration: float, latency: str):
    """Log why a beep failed, from a daemon thread. Never raises, never waits.

    Beeps run under `state_lock` on the hotkey path, and asking PortAudio
    for the device can stall when the backend does, so the caller only
    starts the thread.
    """
    try:
        threading.Thread(
            target=_diagnose_beep_error, args=(error, freq, duration, latency),
            name=BEEP_DIAGNOSIS_THREAD, daemon=True).start()
    except Exception:
        pass  # diagnosing must not break starting or stopping


def _diagnose_beep_error(error: Exception, freq: float, duration: float, latency: str):
    """One line per distinct failure (type, message, code, device), not per beep.

    A PortAudioError's code is in `args` after the message.
    """
    try:
        base = (type(error).__name__, str(error), repr(error.args))
        with _beep_errors_lock:
            if base in _beep_errors_pending:
                return
            _beep_errors_pending.add(base)
        try:
            device = beep_device_info()  # may block: outside the lock
            key = base + (device,)
            with _beep_errors_lock:
                if key in _beep_errors_logged:
                    return
                log_stream(
                    f"beep error: {type(error).__name__}: {error} "
                    f"(args={error.args!r}) "
                    f"stream: samplerate={SAMPLE_RATE} channels=1 dtype=float32 "
                    f"latency={latency} freq={freq} duration={duration}; "
                    f"{device}; logged once per distinct error"
                )
                _beep_errors_logged.add(key)  # only after it was written
        finally:
            with _beep_errors_lock:
                _beep_errors_pending.discard(base)
    except Exception:
        pass


SOUNDS = ("start", "stop", "success", "error", "warn", "auto_stop")
# One beep to start and one to stop. "success" (text is in) followed "stop"
# about 0.4 s later and sounded like a double beep; the text appearing says
# as much. "error", "warn" and "auto_stop" stay on: they only play when
# something went wrong or a recording is about to stop by itself.
DEFAULT_SOUNDS = {"start": True, "stop": True, "success": False, "error": True,
                  "warn": True, "auto_stop": True}


def parse_sounds(value) -> dict:
    """Which feedback beeps play, from the config's `sounds:` entry.

    None: the defaults (all but "success"); true: all of them; false: none;
    a mapping switches single beeps, the rest keep their defaults.
    """
    if value is None:
        return dict(DEFAULT_SOUNDS)
    if isinstance(value, bool):
        return dict.fromkeys(SOUNDS, value)
    if not isinstance(value, dict):
        raise ValueError(f"sounds must be true, false or a mapping of {', '.join(SOUNDS)}")
    unknown = set(value) - set(SOUNDS)
    if unknown:
        raise ValueError(f"unknown sound {', '.join(sorted(unknown))}; use {', '.join(SOUNDS)}")
    return {name: bool(value.get(name, DEFAULT_SOUNDS[name])) for name in SOUNDS}


def sound_on(name: str) -> bool:
    sounds = getattr(config, "sounds", None)
    return sounds is None or sounds.get(name, True)


def play_sound(name: str, freq: float, duration: float, latency: str = "low"):
    """Play one of the feedback beeps if it is on, and log what happened."""
    if not sound_on(name):
        return
    played = beep(freq, duration, latency=latency)
    try:
        log_stream(f"beep {name}" if played else f"beep {name} failed to play")
    except Exception:
        pass  # a closed stdout must not break starting or stopping


def beep_start():
    play_sound("start", 880, 0.08)

def beep_stop():
    play_sound("stop", 440, 0.12, latency="high")

def beep_error():
    play_sound("error", 220, 0.2)

def beep_success():
    play_sound("success", 660, 0.08)

def beep_warn():
    play_sound("warn", 1320, 0.05)

def beep_auto_stop():
    play_sound("auto_stop", 330, 0.3, latency="high")


# === Terminal Title (visual status) ===
def stdout_is_terminal() -> bool:
    """True when stdout is a terminal; the service and a pipe are not (#245)."""
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError):  # replaced or closed stdout
        return False


def log_dictated_text() -> bool:
    """`log.dictated_text`: show the dictated words where no terminal reads them."""
    return bool(getattr(config, "log_dictated_text", False))


def dictated(text: str, limit: int = 50) -> str:
    """The detail of a status line that carries dictated words (#245).

    A terminal shows the first `limit` characters. Elsewhere (the systemd
    service, whose stdout lands in the journal) only a word count, unless
    `log.dictated_text` is on.
    """
    if stdout_is_terminal() or log_dictated_text():
        return text[:limit]
    count = len(text.split())
    return f"({count} word{'' if count == 1 else 's'})"


def set_terminal_title(title: str):
    """Set terminal window title for visual status (not into a journal or pipe)."""
    if not stdout_is_terminal():
        return
    # ANSI escape sequence to set terminal title
    sys.stdout.write(f"\033]0;{title}\007")
    sys.stdout.flush()


def show_status(status: str, detail: str = ""):
    """Show status in minimal mode (clears and centers)."""
    if not config.minimal or not stdout_is_terminal():
        if detail:
            print(f"{status} {detail}")
        else:
            print(status)
        return

    # Clear screen and show centered status
    sys.stdout.write("\033[2J\033[H")  # Clear screen, move to top
    sys.stdout.write("\n" * 8)  # Padding from top
    sys.stdout.write(f"{'─' * 40}\n")
    sys.stdout.write(f"{status:^40}\n")
    if detail:
        # Truncate detail if too long
        detail = detail[:36] + "..." if len(detail) > 36 else detail
        sys.stdout.write(f"{detail:^40}\n")
    sys.stdout.write(f"{'─' * 40}\n")
    sys.stdout.flush()


# === Window Management (OS-specific) ===
# Seconds an xdotool or xprop call may take (#117). An X server that stops
# answering, or a window manager that never confirms windowactivate --sync
# (focus-stealing prevention, a window on another desktop), must not block
# the key listener, the paste or the stream for good. xdotool type gets
# X_TYPE_S per character on top: it types 4 ms apart, and a character
# missing from the keymap costs a remapping round trip or more.
X_TIMEOUT_S = 2
X_TYPE_S = 0.05


class XTimeout(Exception):
    """An xdotool or xprop call got no answer within its timeout.

    Not a harmless answer: the window may be anything, and the focus may
    be anywhere. Whoever would write takes it as "write nothing": the
    route becomes "none", a final paste is skipped, and the text stays in
    the history for the re-paste key.
    """


def x_call(argv: list) -> str:
    """An X call as the log names it: "xdotool key", "xprop WM_CLASS",
    "xclip copy" and "xclip paste"."""
    if argv[0] == "xclip":
        return "xclip paste" if "-o" in argv else "xclip copy"
    return f"{argv[0]} {argv[-1] if argv[0] == 'xprop' else argv[1]}"


def x_output(argv: list) -> bytes:
    """check_output for xdotool, xprop and xclip, with X_TIMEOUT_S; XTimeout if it ran out."""
    try:
        return subprocess.check_output(argv, stderr=subprocess.DEVNULL, timeout=X_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise XTimeout(f"{x_call(argv)}: no answer in {X_TIMEOUT_S} s") from error


def x_run(argv: list, timeout: float = X_TIMEOUT_S, input: bytes | None = None):
    """subprocess.run for xdotool and xclip, with a timeout; XTimeout if it ran out.
    input goes to its stdin."""
    try:
        subprocess.run(
            argv, stderr=subprocess.DEVNULL, timeout=timeout, check=False, input=input
        )
    except subprocess.TimeoutExpired as error:
        raise XTimeout(f"{x_call(argv)}: no answer in {timeout:g} s") from error


def x_keys(argv: list, timeout: float = X_TIMEOUT_S, input: bytes | None = None):
    """x_run for `xdotool type` and `xdotool key`, then release_stuck_modifiers(),
    also after a timeout: the xdotool killed then may have held a modifier."""
    try:
        x_run(argv, timeout=timeout, input=input)
    finally:
        release_stuck_modifiers()


# Optional tools (#151): without xinput no modifier is checked, without
# xmodmap the modifier keys are modifiers.FALLBACK's.
XINPUT = "xinput" if shutil.which("xinput") else None
XMODMAP = "xmodmap" if shutil.which("xmodmap") else None
_modifier_keys: dict[int, str] | None = None  # from xmodmap, read once


def log_keys(message: str):
    """One line about the keys TalkType sends, for journalctl."""
    print(f"[keys] {message}", flush=True)


def modifier_keys() -> dict[int, str]:
    """Keycode → name of every modifier key, from `xmodmap -pm` (read once)."""
    global _modifier_keys
    if _modifier_keys is None:
        keys = {}
        if XMODMAP:
            try:
                keys = modifiers.modifier_keys(x_output([XMODMAP, "-pm"]).decode())
            except XTimeout:
                raise  # not kept: X may answer next time
            except Exception:
                keys = {}
        _modifier_keys = keys or dict(modifiers.FALLBACK)
    return _modifier_keys


def held_keys() -> set[int]:
    """The keys down on any keyboard but the XTEST one: what the user holds.

    Asked when XTEST has a modifier down, and before every key send by
    the #194 wait: `xinput --list` and one `--query-state` per keyboard,
    about 11 ms for six calls (the master keyboard can't be queried).
    XTimeout raises; any other failure counts as nothing held.
    """
    try:
        listing = x_output([XINPUT, "--list", "--short"]).decode()
    except XTimeout:
        raise
    except Exception:
        return set()
    held = set()
    for device in modifiers.other_keyboards(listing):
        try:
            held |= modifiers.keys_down(x_output([XINPUT, "--query-state", device]).decode())
        except XTimeout:
            raise
        except Exception:
            continue
    return held


def release_stuck_modifiers():
    """Release the modifiers still down on the XTEST keyboard (#151).

    xdotool presses its keys on that device; a modifier left down there
    turns every key the user presses into Alt+key and the like, and the
    desktop looks frozen. xdotool --clearmodifiers presses the modifiers
    the user held back on XTEST when it ends; one the user still holds is
    down on another keyboard as well, and stays (held_keys()). Every call
    has the #117 timeouts. Without xinput, or without an XTEST device,
    nothing is checked. Never raises: the keys before it went out already.
    """
    if SYSTEM != "Linux" or not XINPUT:
        return
    try:
        state = x_output([XINPUT, "--query-state", modifiers.XTEST_KEYBOARD]).decode()
        down = modifiers.keys_down(state)
        if not down:
            return
        stuck = modifiers.stuck(down, modifier_keys())
        held = held_keys() if stuck else set()
        for code, name in stuck:
            if code in held:
                continue  # the user's finger is on it
            x_run(["xdotool", "keyup", str(code)])  # a number is a keycode to xdotool
            log_keys(f"released stuck modifier {name} (keycode {code})")
    except XTimeout as error:
        log_keys(f"{error}; stuck modifiers not checked")
    except Exception:
        pass


# Keys wait while the user holds a modifier (#194): xdotool --clearmodifiers
# would send it up, which ends an Alt+Tab half way. Asked again every
# MODIFIER_WAIT_S; held for MODIFIER_WAIT_MAX_S, the keys are not sent.
MODIFIER_WAIT_S = 0.05
MODIFIER_WAIT_MAX_S = 30.0
modifier_clock = time.monotonic  # the wait's clock; tests replace it


HOTKEY_OPTIONS = ("hotkey", "recovery_hotkey", "retry_hotkey", "undo_hotkey")


def own_keysyms() -> set[int]:
    """The X keysyms of TalkType's own keys (record, re-paste, retry, undo).

    A modifier bound to one of them (Control_R as a hold-to-talk record
    key) is held on purpose while TalkType writes, so it is not waited for.
    """
    keysyms = set()
    for option in HOTKEY_OPTIONS:
        key = key_identity(getattr(config, option, None))
        if isinstance(key, keyboard.Key):
            key = key.value.vk
        if isinstance(key, int):
            keysyms.add(key)
    return keysyms


def held_modifiers() -> list[tuple[int, str]]:
    """The modifiers the user holds on a keyboard of their own, as
    (keycode, name), but not TalkType's own keys (own_keysyms()); none
    without xinput. XTimeout raises."""
    if SYSTEM != "Linux" or not XINPUT:
        return []
    held = held_keys()
    if not held:
        return []
    own = own_keysyms()
    return [(code, name) for code, name in modifiers.stuck(held, modifier_keys())
            if x_keysym(name) not in own]


def wait_for_modifiers():
    """Wait until the user lets go of every modifier (#194).

    While Alt is held for Alt+Tab, xdotool's --clearmodifiers would send
    Alt up and close the window switcher. The text waits instead, and the
    caller checks the focus afterwards. One log line per wait, without
    text. Held for MODIFIER_WAIT_MAX_S: FocusLeft, as if the focus had
    moved (the text stays in the history). XTimeout raises. Runs where
    the keys would have gone out: a session's writing thread, the final
    paste's or the retry's thread, the re-paste key's listener call (as
    its paste always did); never under state_lock.
    """
    held = held_modifiers()
    if not held:
        return
    names = "+".join(name for _, name in held)
    started = modifier_clock()
    while held:
        waited = modifier_clock() - started
        if waited >= MODIFIER_WAIT_MAX_S:
            reason = f"{names} held for {MODIFIER_WAIT_MAX_S:g} s"
            log_keys(f"{reason}; keys not sent, taken as the focus moved")
            raise FocusLeft(reason)
        time.sleep(MODIFIER_WAIT_S)
        held = held_modifiers()
    log_keys(f"waited {modifier_clock() - started:.1f} s for {names} to be released")


def ready_for_keys(focus: bool):
    """Just before `xdotool type` or `key` into target_window: wait for
    the user's modifiers (#194), then activate target_window (focus), or
    raise FocusLeft if another window has the focus (a streamed chunk,
    #181: checked last, after the wait)."""
    wait_for_modifiers()
    if focus:
        focus_window(target_window)
        time.sleep(0.05)
    elif focus_left(target_window):
        raise FocusLeft


def require_focus(live, pinning: bool = False):
    """FocusLeft if a late write would need the focus the user took away.

    Called by the session's first write after the final pass, so a pass
    that writes nothing checks nothing. An API request or a long final
    pass may end after the user moved on; keystrokes and Ctrl+V go to the
    focus (#92). The recording's window is never activated again (#181):
    the user may have switched on purpose, so the writing stops and the
    history keeps the text. Emacs and kitty write by buffer and window
    id, so they need no focus. With pinning, the route was just chosen or
    is about to be: kitty's Emacs check and kitty_window() read the
    focused pane, so a kitty window needs the focus too. A focus nobody
    can tell (no EWMH) is taken as kept.
    """
    if not target_window or live.route in ("emacs", "none") + (() if pinning else ("kitty",)):
        return
    if focus_left(target_window):  # XTimeout raises: write() stops (#117)
        raise FocusLeft


def get_active_window():
    """Get the currently focused window identifier.

    None if it is unknown: no window has the focus, xdotool is missing or
    fails (no EWMH window manager), or it doesn't answer (XTimeout).
    """
    try:
        return active_window()
    except Exception:
        return None


def active_window():
    """get_active_window(), but XTimeout and xdotool's errors raise."""
    if SYSTEM == "Linux":
        return x_output(["xdotool", "getactivewindow"]).strip()
    try:
        if SYSTEM == "Windows":
            import ctypes
            return ctypes.windll.user32.GetForegroundWindow()
        elif SYSTEM == "Darwin":
            script = 'tell application "System Events" to get name of first process whose frontmost is true'
            result = subprocess.check_output(["osascript", "-e", script], stderr=subprocess.DEVNULL)
            return result.strip()
    except:
        return None
    return None


def take_target():
    """Set target_window to the focused window, and target_lost if xdotool
    didn't answer (XTimeout); get_active_window() would make both None."""
    global target_window, target_lost
    try:
        target_window, target_lost = active_window(), False
    except XTimeout as error:
        print(f"[focus] {error}; nothing is written by keys", flush=True)
        target_window, target_lost = None, True
    except Exception:
        target_window, target_lost = None, False


def check_target():
    """XTimeout if take_target() found no answer: keys would go out blind."""
    if target_lost:
        raise XTimeout("xdotool getactivewindow: no answer when the window was taken")


def focus_left(window_id) -> bool:
    """True if a window other than window_id has the focus.

    False if no window has the focus or xdotool can't tell (no EWMH window
    manager). XTimeout raises if xdotool doesn't answer: the keys would
    go out blind, and the user is told X hangs, not that the focus moved.
    """
    if not window_id:
        return False  # no window was taken (no id): nothing to have left (#181)
    try:
        focused = active_window()
    except XTimeout:
        raise
    except Exception:
        return False
    return focused is not None and focused != window_id


def focus_window(window_id):
    """Focus a specific window.

    A failure is ignored (without an EWMH window manager windowactivate
    fails at once, and the window that has the focus is the right one),
    but XTimeout raises: the window manager never confirmed, so the focus
    may be on another application.
    """
    if not window_id:
        return
    try:
        if SYSTEM == "Linux":
            x_run(["xdotool", "windowactivate", "--sync", window_id])
        elif SYSTEM == "Windows":
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(window_id)
        elif SYSTEM == "Darwin":
            # macOS: window_id is app name
            script = f'tell application "{window_id.decode()}" to activate'
            subprocess.run(["osascript", "-e", script], stderr=subprocess.DEVNULL)
    except XTimeout:
        raise
    except:
        pass


def is_terminal_window(window_id) -> bool:
    """Check if the window is a terminal.

    On Linux, true if a name of TERMINALS is part of the WM_CLASS instance
    or class ("gnome-terminal" in "gnome-terminal-server"), or if one of
    them is in PASTE_TERMINALS. Only the quoted names count: the whole
    xprop line, "WM_CLASS(STRING) = ...", contains "st", which made every
    window a terminal. "st" itself only counts exactly, through
    PASTE_TERMINALS ("st", "st-256color"), not in "steam" or "postman".
    """
    try:
        if SYSTEM == "Linux":
            names = window_classes(window_id)
            return bool(PASTE_TERMINALS.intersection(names)) or any(
                t in name
                for name in names
                for t in TERMINALS.get("Linux", [])
                if t != "st"
            )

        elif SYSTEM == "Windows":
            import ctypes
            buffer = ctypes.create_unicode_buffer(256)
            ctypes.windll.user32.GetWindowTextW(window_id, buffer, 256)
            title = buffer.value.lower()
            class_buffer = ctypes.create_unicode_buffer(256)
            ctypes.windll.user32.GetClassNameW(window_id, class_buffer, 256)
            class_name = class_buffer.value
            return any(t.lower() in title or t.lower() in class_name.lower()
                      for t in TERMINALS.get("Windows", []))

        elif SYSTEM == "Darwin":
            # window_id is app name on macOS
            app_name = window_id.decode() if isinstance(window_id, bytes) else str(window_id)
            return any(t.lower() in app_name.lower() for t in TERMINALS.get("Darwin", []))
    except XTimeout:
        raise  # Ctrl+V or Ctrl+Shift+V would be a guess
    except:
        pass
    return False


# === Recording ===
def audio_callback(indata, frames, time_info, status):
    """Accumulate audio chunks, and note speech for the auto-stop."""
    audio_chunks.append(indata.copy())
    guard, meter = recording_guard, recording_meter
    if guard is not None and meter is not None and meter.feed(indata):
        guard.heard(autostop_clock())


def start_recording():
    """Start recording from microphone."""
    global stream, audio_chunks, target_window, target_lost, session, recording_guard, recording_meter
    if control_emacs:
        target_window, target_lost = None, False
    else:
        take_target()
    last_dictation.begin()
    audio_chunks = []
    recording_guard = recording_meter = None
    if config.silence_stop_s or config.max_s:
        recording_guard = autostop.AutoStop(
            config.silence_stop_s, config.max_s,
            warn_s=getattr(config, "silence_warn_s", None), now=autostop_clock())
    if config.silence_stop_s:
        recording_meter = autostop.LoudnessMeter(SAMPLE_RATE)
    stream = sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype='float32',
        callback=audio_callback
    )
    stream.start()
    if config.stream:
        session = {
            "nemotron": NemotronSession,
            "openai-realtime": RealtimeSession,
            "mistral-realtime": MistralRealtimeSession,
            "deepgram-realtime": DeepgramRealtimeSession,
            "elevenlabs-realtime": ElevenLabsRealtimeSession,
            "gemini-realtime": GeminiRealtimeSession,
            "speechmatics-realtime": SpeechmaticsRealtimeSession,
            "soniox-realtime": SonioxRealtimeSession,
            "assemblyai-realtime": AssemblyAIRealtimeSession,
            "gladia-realtime": GladiaRealtimeSession,
        }.get(config.stream_engine, StreamingSession)()
    beep_start()
    set_terminal_title("🎤 RECORDING...")
    show_status("🎤 RECORDING", "Press hotkey to stop")


def stop_recording(sound=beep_stop) -> np.ndarray:
    """Stop recording, return audio array; sound is the stop beep to play."""
    global stream, recording_guard, recording_meter
    if stream:
        stream.stop()
        stream.close()
        stream = None
    recording_guard = recording_meter = None
    sound()
    set_terminal_title("⏳ Transcribing...")
    show_status("⏳ TRANSCRIBING", "Processing speech...")

    if not audio_chunks:
        return np.array([], dtype=np.float32)
    return np.concatenate(audio_chunks).flatten()


# === Transcription ===
# Common Whisper hallucinations on silence/noise
# Phrases that indicate Whisper is hallucinating on silence
HALLUCINATION_PHRASES = [
    "thanks for watching", "thank you for watching", "thanks for listening",
    "thank you for listening", "thank you", "thanks", "subscribe",
    "like and subscribe", "see you next time", "see you later",
    "the end", "silence", "no speech", "inaudible", "[music]", "(music)",
    "please subscribe", "don't forget to subscribe", "hit the bell",
    "leave a comment", "see you in the next", "bye bye", "good bye",
    "take care", "have a nice day", "have a good day", "peace out",
    "cheers", "ciao", "adios", "auf wiedersehen", "さようなら",
    "...", "♪", "music playing", "background noise", "applause",
]
# Single words that are hallucinations when they're the ENTIRE output
HALLUCINATION_WORDS = {
    "you", "i", "so", "uh", "um", "hmm", "huh", "ah", "oh", "bye",
    "goodbye", "thanks", "okay", "ok", "yes", "no", "yeah", "yep",
    "nope", "well", "right", "hey", "hi", "hello", "what", "hm",
}


def is_hallucination(text: str) -> bool:
    """Check if text is likely a Whisper hallucination."""
    t = text.lower().strip()
    if len(t) < 3:
        return True
    # Check if entire text is just a hallucination word
    if t in HALLUCINATION_WORDS:
        return True
    # Check for hallucination phrases in short outputs
    if len(t) < 40:
        return any(phrase in t for phrase in HALLUCINATION_PHRASES)
    return False


def has_speech(audio: np.ndarray, threshold: float = 0.01, segment_ms: int = 50) -> bool:
    """Check if audio contains actual speech using segment-based detection.

    Instead of averaging energy over the entire recording (which dilutes
    short phrases surrounded by silence), this checks if ANY segment
    exceeds the threshold. This catches quick phrases much better.
    """
    segment_samples = int(SAMPLE_RATE * segment_ms / 1000)

    # Check each segment for speech
    for i in range(0, len(audio), segment_samples):
        segment = audio[i:i + segment_samples]
        if len(segment) < segment_samples // 2:
            continue  # Skip tiny trailing segments
        energy = np.sqrt(np.mean(segment ** 2))
        if energy > threshold:
            return True

    return False


def is_openai_api(url: str) -> bool:
    """Check if URL looks like an OpenAI-compatible API."""
    return apiprompt.is_openai(url)


def api_endpoint() -> str | None:
    """Where API requests go: the API mode's URL, else transcription.api_url."""
    return config.api or getattr(config, "api_url", None)


def redacted(url: str | None) -> str:
    """The URL without user, password and query, for messages and logs."""
    parts = urllib.parse.urlsplit(url or "")
    # netloc without user and password; the port as written, even if invalid
    host = parts.netloc.rpartition("@")[2]
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def safe_for_key(url: str | None) -> bool:
    """Whether an API key may go to `url`: https or wss, or http or ws on
    this machine."""
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme in ("https", "wss"):
        return True
    return parts.scheme in ("http", "ws") and parts.hostname in ("localhost", "127.0.0.1", "::1")


def uses_api_after_stop() -> bool:
    """Whether the transcription after stop and retry go to the API: in the
    API mode, or with final_engine api while a local engine streams (#91)."""
    return bool(config.api) or config.final_engine == "api"


class CreditExhausted(RuntimeError):
    """A batch API said the credit or quota is used up (#153), not that the
    request failed: `transcribe` goes on with a local engine. Under
    `credit_fallback: error` `detail` is the `❌ CREDIT` status's text (#238)."""

    detail = ""


credit_blocked = None  # under credit_fallback: error, the engine or host refused after it ran out (#238)


def credit_mode() -> str:
    """`transcription.credit_fallback`: local, error or off (#238)."""
    try:
        return credit.mode(getattr(config, "credit_fallback", True))
    except ValueError:  # parse_args checked it; a test may set anything
        return "local"


def credit_fallback_on() -> bool:
    """Whether a used-up cloud credit switches to a local engine (#153)."""
    return credit_mode() == "local"


def credit_profile_name() -> str | None:
    """`transcription.credit_fallback_profile` (#246): the profile a used-up
    credit links. parse_args stored it normalised: None is `none` (no
    switch), not unset; the default only where the attribute is missing."""
    value = getattr(config, "credit_fallback_profile", credit.DEFAULT_PROFILE)
    if value is None:
        return None
    try:
        return credit.profile_setting(value)
    except ValueError:  # parse_args checked it; a test may set anything
        return None


def fallback_start_problem(name: str) -> str | None:
    """Why TalkType would not start with profiles/NAME linked (#246), else
    None; never raises (an unexpected error is a problem too, named by its
    type, never its text). See `_start_problem`."""
    try:
        return _start_problem(name)
    except Exception as e:
        return f"could not be checked ({type(e).__name__})"


def _start_problem(name: str) -> str | None:
    """The check behind `fallback_start_problem`; no side effects. The profile is merged over config.yaml and the
    language override as at start; what the command line gave (the stream
    flag, the engines, --api) stays. Checks the name, the file, the
    providers, the engine names and the installed extras."""
    if not profile_cli.selectable(name):
        return "not a profile name"
    try:
        found = profiles.read(CONFIG_PATH.parent / "profiles" / f"{name}.yaml")
    except profiles.ProfileError as e:
        return str(e)
    if found is None:
        return "no such profile"
    base = {}
    try:
        if CONFIG_PATH.exists():
            loaded = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
            base = loaded if isinstance(loaded, dict) else {}
    except Exception:
        pass
    try:
        resolved = provider_settings.resolve(base, found.data)
        merged = languages.apply(resolved.config, language_override)
    except (provider_settings.ProviderError, languages.LanguageError) as e:
        return str(e)
    trans = merged.get("transcription")
    trans = trans if isinstance(trans, dict) else {}
    stream = bool(cli_values.get("stream", trans.get("streaming", False)))
    stream_engine = cli_values.get("stream_engine", trans.get("stream_engine")) or "whisper"
    final_engine = cli_values.get("final_engine", trans.get("final_engine"))
    for key, value, allowed in (
        ("stream_engine", stream_engine, engines.ENGINES),
        ("final_engine", final_engine, engines.FINAL_ENGINES),
    ):
        if value is not None and value not in allowed:
            return f"transcription.{key} must be one of {', '.join(allowed)}"
    command = trans.get("api_key_command")
    env = trans.get("api_key_env")
    # Only the merged config counts: a key flag of this run is not there at the next start (#251).
    for key, value in (("api_key_env", env), ("api_key_command", command)):
        if value is not None and not (isinstance(value, str) and value.strip()):
            return f"transcription.{key} must be text"
    has_key = command is not None or bool(env and os.environ.get(env, "").strip())
    url = trans.get("api_url")
    if cli_values.get("api"):  # as parse_args: --api, or mode: api's api_url
        return None
    if stream_engine in capabilities.STREAM_URLS:  # as provider_after_args, which checks the host
        url_key = capabilities.STREAM_URLS[stream_engine][0]
        flag_given = url_key in cli_values  # the flag is on the next start's command line too
        own_url = cli_values[url_key] if flag_given else trans.get(url_key)
        if isinstance(own_url, str) and not own_url.strip():
            own_url = None
        if not (flag_given and own_url is None):  # a blank flag is refused by parse_args
            try:
                provider_settings.stream_url(resolved, stream_engine, own_url)
            except provider_settings.ProviderError as e:
                return str(e)
    if (trans.get("mode") == "api" or final_engine == "api") and isinstance(url, str) and url.strip():
        try:
            urllib.parse.urlsplit(url)  # as start-up, which parses only a used endpoint (#251)
        except ValueError:
            return "transcription.api_url is not a valid URL"
    if trans.get("mode") == "api" and isinstance(url, str) and url.strip():
        return None  # API only: resolve_engines checks no local engine
    choice = engines.choose(
        stream, stream_engine, final_engine, installed=lambda extra: engines.installed(extra),
        api_url=url if isinstance(url, str) and url.strip() else None, api_key=has_key,
    )
    if choice.error:
        return choice.error.splitlines()[0]
    return None


def credit_profile_problem() -> str | None:
    """A start-up warning when the profile that selected a cloud account
    names a fallback profile the next start would not accept (#246), else
    None. The fallback then works in this run only."""
    name = credit_profile_name()
    if name is None or not credit_fallback_on() or not any(profile_owns.values()):
        return None
    problem = fallback_start_problem(name)
    if problem is None:
        return None
    return (
        f"transcription.credit_fallback_profile {name!r}: {problem}; a used-up cloud "
        f"credit switches the engine in this run only"
    )


def link_unchanged(directory: Path) -> bool:
    """Whether profile.yaml still links to what TalkType started with: a
    `talktype-profile use --no-restart` since is the user's choice (#246)."""
    try:
        return profile_link is not None and os.readlink(directory / "profile.yaml") == profile_link
    except OSError:
        return False


def switch_credit_profile(kind: str, source: str) -> str | None:
    """After a used-up credit's in-process switch (#246): point profile.yaml
    at the fallback profile, as `talktype-profile use` does, but without
    restarting the service (the local engine already runs; the next start
    reads the new profile). Only if the linked profile selected the account
    that ran out (`kind`: stream or batch), the link is still the one
    TalkType started with, and the next start would accept the fallback
    profile. Returns the profile's name, or None (nothing changed; the log
    says why). `source` is the engine or vendor that ran out; names only,
    never the key."""
    name = credit_profile_name()
    if name is None or not credit_fallback_on():
        return None
    directory = CONFIG_PATH.parent
    why = None
    if not profile_owns.get(kind):
        why = f"the {kind} account was not selected by the profile"
    elif not link_unchanged(directory):
        why = "profile.yaml is not the link TalkType started with"
    else:
        try:
            if profile_cli.active(directory)[0] == name:
                return None
            problem = fallback_start_problem(name)
            if problem is not None:
                why = f"{name!r} would not start: {problem}"
            else:
                profile_cli.use(directory, name)
        except (profile_cli.SwitchError, OSError) as e:
            why = str(e)
    if why is not None:
        log_stream_safely(f"credit: profile not switched: {why}")
        return None
    log_stream_safely(credit.profile_line(source, name))
    return name


def credit_secrets() -> tuple:
    """What the status must never show: the API key, when one is loaded."""
    try:
        return (api_key.get(),) if api_key else ()
    except Exception:
        return ()


def block_credit(detail: str, engine: str | None = None, host: str | None = None):
    """Under `error`: remember the account that ran out, so the dictations
    that would use it are refused at their start until TalkType restarts
    (a profile switch restarts it)."""
    global credit_blocked
    credit_blocked = {"engine": engine, "host": host, "detail": detail}


def _credit_hit(blocked: dict, stream: str | None, endpoint: str | None) -> bool:
    """Whether the stream engine or the batch endpoint is the account that
    ran out (by host, #153's same-vendor rule)."""
    if blocked["engine"]:
        engine = blocked["engine"]
        return stream == engine or bool(endpoint and capabilities.same_vendor(engine, endpoint))
    host = blocked["host"]
    return bool(endpoint and (urllib.parse.urlsplit(endpoint).hostname or "") == host) or bool(
        stream in engines.CLOUD and capabilities.same_vendor(stream, f"https://{host}/")
    )


def batch_is_mandatory() -> bool:
    """Whether a dictation needs the batch API to finish: the API mode, or
    final_engine api beside a stream engine that doesn't make the final text
    itself. Beside Nemotron or a cloud stream the API is only a backup for a
    recording the stream got no words from (#91, #126)."""
    if config.api:
        return True
    if config.final_engine != "api":
        return False
    streaming = getattr(config, "stream", False)
    return not (streaming and (config.stream_engine in engines.CLOUD or config.stream_engine == "nemotron"))


def credit_refusal() -> str | None:
    """Under `credit_fallback: error`, the status detail when this dictation
    would need the account that ran out, else None: its stream engine, or a
    batch pass it can't finish without. An optional backup API is checked
    only when the stop is about to call it (`backup_refusal`). By host
    (#153's same-vendor rule): another vendor's API still has credit."""
    blocked = credit_blocked
    if not blocked or credit_mode() != "error":
        return None
    endpoint = api_endpoint() if batch_is_mandatory() else None
    stream = config.stream_engine if getattr(config, "stream", False) else None
    return blocked["detail"] if _credit_hit(blocked, stream, endpoint) else None


def backup_refusal() -> str | None:
    """Under `credit_fallback: error`, the status detail when the optional
    backup API is the account that ran out: the stop then sends no request."""
    blocked = credit_blocked
    if not blocked or credit_mode() != "error":
        return None
    endpoint = api_endpoint()
    return blocked["detail"] if endpoint and _credit_hit(blocked, None, endpoint) else None


def refuse_credit(error: "CreditExhausted"):
    """A batch API's used-up credit under `error`: block its host and put the
    status detail on the exception (key and URLs scrubbed)."""
    host = urllib.parse.urlsplit(api_endpoint() or "").hostname or "api"
    detail = credit.error_detail(credit.vendor_name(host), credit.reason(str(error), *credit_secrets()))
    error.detail = detail
    block_credit(detail, host=host)


def local_loaded(engine: str) -> bool:
    return (nemotron_engine if engine == "nemotron" else whisper_model) is not None


def load_whisper_late():
    """Load Whisper when a used-up credit needs it and nothing local runs
    (`final_engine: api` loads none at start)."""
    global whisper_model
    from faster_whisper import WhisperModel

    print(f"Loading Whisper model '{config.model}'... (first run downloads ~150MB)")
    whisper_model = WhisperModel(
        config.model, device="auto", compute_type="auto", cpu_threads=config.cpu_threads
    )
    print("Model loaded.")
    load_hotwords()


def switch_to_local(source: str, stream_engine: str | None = None, why: str = "") -> str | None:
    """A used-up credit (#153): the local engine takes over, for the rest of
    the run. Nemotron if its extra is installed, else Whisper, loaded now if
    it is not (a few seconds; `final_engine: api` starts without one). A
    cloud stream engine becomes the local one. An `api` final engine does
    too when the API is the account that ran out: always when `stream_engine`
    is None (the API itself refused), else only if the API's host is that
    stream engine's vendor's; an API of another vendor has its own credit
    and stays. Returns the engine, or None when none could be loaded (then
    nothing changes). `source` is the engine or host that ran out, for the
    status and the log; never the key. `why` is the provider's message, shown
    shortened in the status (scrubbed again here)."""
    global credit_local
    why = credit.reason(why, *credit_secrets())
    first = credit.local_engine(engines.installed("nemotron"))
    for name in dict.fromkeys((first, "whisper")):
        loading = not local_loaded(name)
        log_stream_safely(credit.log_line(source, name, loading))
        try:
            if loading:
                show_status("⚠️ CREDIT", f"Loading {name}...")
                {"nemotron": load_nemotron, "whisper": load_whisper_late}[name]()
        except (ImportError, SystemExit, Exception) as error:
            reason = str(error).splitlines()[0] if str(error) else type(error).__name__
            log_stream_safely(f"credit: local {name} could not be loaded: {reason}")
            continue
        if config.stream and config.stream_engine in engines.CLOUD:
            config.stream_engine = name
        if config.final_engine == "api" and (
            stream_engine is None or capabilities.same_vendor(stream_engine, api_endpoint())
        ):
            config.final_engine = name
        credit_local = name
        profile = switch_credit_profile("stream" if stream_engine else "batch", source)
        show_status("⚠️ CREDIT", credit.status_detail(source, name, why, profile))
        return name
    return None


def dropped(text: str, local: str | None) -> bool:
    """Whether `text` is a made-up answer to drop: the API's (`local` None),
    or local Whisper's; Nemotron's is not checked."""
    if local == "nemotron":
        return False
    return made_up(text, False if local else api_hosted())


def transcribe_api_or_local(
    wav_buffer: io.BytesIO, audio: np.ndarray, kind: str
) -> tuple[str, str | None]:
    """The batch API's text, or, when it says the credit is used up (#153)
    and `credit_fallback` is on, the local engine's for the whole recording
    (the engine switch stays for the rest of the run): `(text, local)`,
    `local` being the engine that answered, None for the API. Without
    fallback (or in API mode, or when no local engine loads) the
    CreditExhausted error goes on."""
    try:
        return transcribe_api(wav_buffer, kind), None
    except CreditExhausted as e:
        host = urllib.parse.urlsplit(api_endpoint() or "").hostname or "api"
        if credit_mode() == "error":
            refuse_credit(e)
        local = (
            switch_to_local(credit.vendor_name(host), why=str(e))
            if credit_fallback_on() and not config.api
            else None
        )
        if local is None:
            raise
        log_stream(f"{e}; this recording goes to local {local}")
        text = transcribe_locally(audio, local)
        record_usage(kind, capabilities.ENTRIES[local], len(audio) / SAMPLE_RATE)
        return text, local


def transcribe_locally(audio: np.ndarray, engine: str) -> str:
    """The whole recording through the local `engine` (Nemotron or Whisper)."""
    if engine == "nemotron":
        return nemotron.transcribe(nemotron_engine, audio, config.language)
    segments, _ = whisper_model.transcribe(
        audio.astype(np.float32), language=whisper_language(), hotwords=hotwords,
        initial_prompt=whisper_prompt(),
    )
    return " ".join(seg.text for seg in segments).strip()


def rescue_credit(live, audio: np.ndarray, text: str) -> bool:
    """The cloud stream ran out of credit (#153): transcribe this recording
    locally and write what the stream had not. `text` is what it wrote.
    False (the stream-failure path goes on, the recording kept for the
    retry key) when no local engine loads or transcribes, when it hears
    nothing (or only what Whisper made up), and when the words the stream
    wrote can't be placed in its transcript: only a transcript that
    continues them is a rescue. The engine switch stays in any case."""
    local = switch_to_local(live.ENGINE, live.ENGINE, getattr(live, "credit_why", ""))
    if local is None:
        return False
    if not (len(audio) >= SAMPLE_RATE * 0.5 and has_speech(audio)):
        return False
    try:
        heard = realtime.clean(transcribe_locally(audio, local))
    except Exception as e:
        log_stream_safely(f"credit: local {local} failed: {type(e).__name__}")
        return False
    record_usage("final", capabilities.ENTRIES[local], len(audio) / SAMPLE_RATE)
    if not heard or dropped(heard, local):
        return False
    try:
        rest = streaming.aligned_rest(live.raw.split(), heard.split())
        if rest is not None:
            written = written_form(" ".join(rest)) if rest else ""
    except Exception as e:  # MemoryError too: the audio must stay for retry
        log_stream_safely(f"credit: aligning with local {local} failed: {type(e).__name__}; recording kept")
        return False
    if rest is None:
        log_stream_safely(f"credit: local {local} does not continue the words written; recording kept")
        return False
    if written:
        live.late = True
        live.write(" " + written)
    full = f"{text} {written}".strip()
    if history:
        history.clear_pending_audio()
        if full:
            history.add(full, raw=f"{live.raw.strip()} {' '.join(rest)}".strip())
    if full:
        report_done(live, full)
    else:
        beep_error()
        set_terminal_title("TalkType")
        show_status("❌ NO SPEECH", autostop.silence_reason(audio, SAMPLE_RATE))
    return True


def transcribe_api(wav_buffer: io.BytesIO, kind: str = "final") -> str:
    """Transcribe using API (supports OpenAI-compatible and custom APIs).

    An answer counts the recording in the usage file as `kind` (final or
    retry), at the API's price.
    """
    wav_buffer.seek(0)
    url = api_endpoint()
    if deepgram.is_deepgram(url):
        return transcribe_deepgram(url, wav_buffer, kind)
    if elevenlabs.is_elevenlabs(url):
        return transcribe_elevenlabs(url, wav_buffer, kind)
    if speechmatics.is_speechmatics(url):
        return transcribe_speechmatics(url, wav_buffer, kind)

    if is_openai_api(url):
        # OpenAI-compatible API format
        files = {"file": ("audio.wav", wav_buffer, "audio/wav")}
        data = apiprompt.form(
            url, config.api_model, config.language, api_vocabulary_terms(), api_prompt()
        )
    else:
        # Custom API format (e.g., local faster-whisper server)
        files = {"file": ("audio.wav", wav_buffer, "audio/wav")}
        data = {"language": config.language}
        if whisper_prompt():  # whisper_server.py's initial_prompt (#192)
            data["prompt"] = whisper_prompt()

    if api_key and not safe_for_key(url):
        raise RuntimeError(
            f"refusing to send the API key over plain http to {redacted(url)}; use https"
        )
    try:
        auth = api_key.auth()
    except apikey.ApiKeyError as e:
        raise RuntimeError(f"API key: {e}") from None
    # requests' messages carry the full URL, which may hold credentials in
    # its query; errors name the URL without them (#92).
    try:
        resp = requests.post(url, files=files, data=data, auth=auth, timeout=240)
    except requests.RequestException as e:
        raise RuntimeError(f"API request to {redacted(url)} failed: {type(e).__name__}") from None
    if api_key and resp.status_code in (401, 403):
        api_key.forget()  # read it again next time, e.g. after the store is unlocked
        raise RuntimeError(f"API refused the key (HTTP {resp.status_code}) from {api_key.describe()}")
    if resp.status_code >= 400:
        raise RuntimeError(f"API at {redacted(url)} answered HTTP {resp.status_code}")
    record_usage(kind, capabilities.for_api(url), wav_seconds(wav_buffer))

    # Handle both JSON {"text": "..."} and plain text responses
    try:
        result = resp.json()
        return result.get("text", "").strip()
    except:
        return resp.text.strip()


def transcribe_deepgram(url: str, wav_buffer: io.BytesIO, kind: str = "final") -> str:
    """Transcribe with Deepgram's pre-recorded endpoint (#135): the WAV as
    the body, the settings in the query, the key as `Authorization: Token`."""
    if not api_key:
        raise RuntimeError("Deepgram needs an API key (transcription.api_key_env or api_key_command)")
    if not safe_for_key(url):
        raise RuntimeError(f"refusing to send the API key over plain http to {redacted(url)}; use https")
    try:
        auth = api_key.auth(scheme="Token")  # as auth, not a header: see ApiKey.auth
    except apikey.ApiKeyError as e:
        raise RuntimeError(f"API key: {e}") from None
    request_url = deepgram.listen_url(
        url, config.api_model, config.language, api_vocabulary_terms(), verbatim()
    )
    headers = {"Content-Type": "audio/wav"}
    try:
        resp = requests.post(request_url, data=wav_buffer.read(), headers=headers, auth=auth, timeout=240)
    except requests.RequestException as e:
        raise RuntimeError(f"API request to {redacted(url)} failed: {type(e).__name__}") from None
    out_of_credit = deepgram.batch_quota(resp.status_code, resp.text)
    if resp.status_code in (401, 403) and not out_of_credit:
        api_key.forget()  # read it again next time
        raise RuntimeError(f"API refused the key (HTTP {resp.status_code}) from {api_key.describe()}")
    if resp.status_code >= 400:
        # Deepgram says which setting it refused (the query may come from api_url).
        reason = deepgram.error_message(resp.text.replace(api_key.get(), "[redacted]"))
        raise (CreditExhausted if out_of_credit else RuntimeError)(
            f"API at {redacted(url)} answered HTTP {resp.status_code}" + (f": {reason}" if reason else "")
        )
    record_usage(kind, capabilities.for_api(url), wav_seconds(wav_buffer))
    try:
        return deepgram.transcript(resp.text)
    except ValueError as e:
        raise RuntimeError(f"API at {redacted(url)}: {e}") from None


def transcribe_elevenlabs(url: str, wav_buffer: io.BytesIO, kind: str = "final") -> str:
    """Transcribe with ElevenLabs' batch Speech to Text API (#134): the WAV
    as `file`, the model, language and keyterms as form fields, the key as
    `xi-api-key`."""
    if not api_key:
        raise RuntimeError("ElevenLabs needs an API key (transcription.api_key_env or api_key_command)")
    if not safe_for_key(url):
        raise RuntimeError(f"refusing to send the API key over plain http to {redacted(url)}; use https")
    try:
        auth = api_key.auth(header="xi-api-key")  # as auth, not a header: see ApiKey.auth
        key = api_key.get()  # for redacting the answer, below
    except apikey.ApiKeyError as e:
        raise RuntimeError(f"API key: {e}") from None
    files = {"file": ("audio.wav", wav_buffer, "audio/wav")}
    data = elevenlabs.form(config.api_model, config.language, api_vocabulary_terms(), verbatim())
    try:
        # No redirects: requests would carry xi-api-key to any host.
        resp = requests.post(url, files=files, data=data, auth=auth, timeout=240, allow_redirects=False)
    except requests.RequestException as e:
        raise RuntimeError(f"API request to {redacted(url)} failed: {type(e).__name__}") from None
    out_of_credit = elevenlabs.batch_quota(resp.status_code, resp.text)
    if resp.status_code in (401, 403) and not out_of_credit:
        api_key.forget()  # read it again next time
        raise RuntimeError(f"API refused the key (HTTP {resp.status_code}) from {api_key.describe()}")
    if resp.status_code >= 300:
        # ElevenLabs says why (quota, a refused setting) in `detail`.
        reason = elevenlabs.error_message(resp.text.replace(key, "[redacted]") if key else resp.text)
        raise (CreditExhausted if out_of_credit else RuntimeError)(
            f"API at {redacted(url)} answered HTTP {resp.status_code}" + (f": {reason}" if reason else "")
        )
    record_usage(kind, capabilities.for_api(url), wav_seconds(wav_buffer))
    try:
        return elevenlabs.transcript(resp.text)
    except ValueError as e:
        raise RuntimeError(f"API at {redacted(url)}: {e}") from None


# The job request waits up to speechmatics.BATCH_WAIT_S for the text.
SPEECHMATICS_BATCH_TIMEOUT_S = speechmatics.BATCH_WAIT_S + 30
SPEECHMATICS_DELETE_TIMEOUT_S = 5


def transcribe_speechmatics(url: str, wav_buffer: io.BytesIO, kind: str = "final") -> str:
    """Transcribe with Speechmatics' batch jobs API (#201): the WAV as
    `data_file` and the settings as `config`, the request waiting for the
    text (`wait`, `format=txt`), the key as Bearer. The job is deleted
    once its text is in: Speechmatics would keep the recording otherwise."""
    if not api_key:
        raise RuntimeError("Speechmatics needs an API key (transcription.api_key_env or api_key_command)")
    if not safe_for_key(url):
        raise RuntimeError(f"refusing to send the API key over plain http to {redacted(url)}; use https")
    try:
        auth = api_key.auth()
        key = api_key.get()  # for redacting the answer, below
    except apikey.ApiKeyError as e:
        raise RuntimeError(f"API key: {e}") from None
    files = {"data_file": ("audio.wav", wav_buffer, "audio/wav")}
    data = {
        "config": speechmatics.job_config(
            config.api_model, config.language, api_vocabulary_terms(), verbatim()
        )
    }
    try:
        # No redirects: the key goes to the host named, nowhere else.
        resp = requests.post(
            speechmatics.batch_url(url), files=files, data=data, auth=auth,
            timeout=SPEECHMATICS_BATCH_TIMEOUT_S, allow_redirects=False,
        )
    except requests.RequestException as e:
        raise RuntimeError(f"API request to {redacted(url)} failed: {type(e).__name__}") from None
    if resp.status_code in (401, 403):
        api_key.forget()  # read it again next time
        raise RuntimeError(f"API refused the key (HTTP {resp.status_code}) from {api_key.describe()}")
    if resp.status_code >= 300:
        reason = speechmatics.error_message(resp.text.replace(key, "[redacted]") if key else resp.text)
        raise RuntimeError(
            f"API at {redacted(url)} answered HTTP {resp.status_code}" + (f": {reason}" if reason else "")
        )
    record_usage(kind, capabilities.for_api(url), wav_seconds(wav_buffer))
    job = speechmatics.job_id(resp.text)
    try:
        _, text = speechmatics.batch_text(resp.text)
    except ValueError as e:
        raise RuntimeError(f"API at {redacted(url)}: {e}") from None
    finally:
        # Also a job not done in time or rejected: it holds the recording.
        if job:
            try:
                requests.delete(
                    speechmatics.job_url(url, job), auth=auth,
                    timeout=SPEECHMATICS_DELETE_TIMEOUT_S, allow_redirects=False,
                )
            except requests.RequestException as e:
                log_stream_safely(f"speechmatics: the job was not deleted: {type(e).__name__}")
    return text


def verbatim() -> bool:
    """text.verbatim (#188): false asks the providers that have a switch
    for it (capabilities' verbatim_switch) to leave fillers out."""
    return getattr(config, "verbatim", True) is not False


def verbatim_line() -> str:
    """The start-up line for text.verbatim false: the switches the engines in
    use send (capabilities' verbatim_switch), or that none has one."""
    sent = []
    if config.stream and config.stream_engine in engines.CLOUD:
        switch = capabilities.ENTRIES[config.stream_engine].verbatim_switch
        if switch:
            sent.append(f"{switch} (stream)")
    if uses_api_after_stop():
        switch = capabilities.for_api(api_endpoint()).verbatim_switch
        if switch:
            sent.append(f"{switch} (API)")
    if not sent:
        return "Verbatim: off, but no engine in use has a switch for it"
    return "Verbatim: off: " + ", ".join(sent)


def api_prompt() -> str | None:
    """text.prompt (#192), for the engines that take a prompt; None if unset."""
    return getattr(config, "prompt", None) or None


def whisper_prompt() -> str | None:
    """text.prompt as local Whisper's initial_prompt: its end, as the API
    gets it (faster-whisper keeps the last 223 tokens of it beside the
    hotwords, engines.WHISPER_HISTORY_TOKENS). Not for streaming passes:
    their words are typed with no hallucination check, and Whisper may
    return the prompt as the text of a pause; made_up() drops an echo
    after the stop."""
    return apiprompt.clipped(api_prompt()) or None


def prompt_line() -> str:
    """The start-up line for text.prompt: which engines in use get it, and
    whether it was cut; counts only, never the text."""
    prompt = api_prompt() or ""
    takes = []
    if (
        config.stream
        and config.stream_engine == "openai-realtime"
        and config.realtime_model != "gpt-realtime-whisper"
        and not apiprompt.is_mistral(config.realtime_url)
    ):
        takes.append("the realtime stream")
    if uses_api_after_stop():
        if capabilities.for_api(api_endpoint()).takes_prompt:
            takes.append("the API")
    # Whisper runs here only without the API mode: as the final pass and
    # retry (final_engine not api), or streaming.
    if not config.api and (
        config.final_engine != "api" or (config.stream and config.stream_engine == "whisper")
    ):
        takes.append("Whisper")
    if not takes:
        return "Prompt: set, but no engine in use takes one"
    kept = len(apiprompt.clipped(prompt))
    cut = f", cut to its last {kept} characters" if kept < len(prompt) else ""
    return f"Prompt: {len(prompt)} characters to {', '.join(takes)}{cut}"


def api_vocabulary_terms() -> list[str]:
    """The terms that go with each API request: none unless text.api_vocabulary."""
    if not getattr(config, "api_vocabulary", False):
        return []
    return list(getattr(config, "vocabulary", []))


def api_vocabulary_line(url: str, terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary: what goes, or why nothing."""
    if deepgram.is_deepgram(url):
        return deepgram_vocabulary_line("API vocabulary", terms)
    if elevenlabs.is_elevenlabs(url):
        return elevenlabs_vocabulary_line("API vocabulary", terms, elevenlabs.batch_keyterms(terms))
    if speechmatics.is_speechmatics(url):
        return speechmatics_vocabulary_line("API vocabulary", terms, getattr(config, "api_model", None))
    if not is_openai_api(url):
        return "API vocabulary: none sent, the custom server takes no hint"
    sent, fit = apiprompt.fields(url, terms, api_prompt())
    if not fit:
        return "API vocabulary: none sent, " + no_terms_reason(url, terms)
    rest = f"; the other {len(terms) - fit} don't fit" if fit < len(terms) else ""
    return f"API vocabulary: {fit} terms as {next(iter(sent))}{rest}"


def no_terms_reason(url: str, terms: list[str]) -> str:
    """Why no term of the vocabulary fits a prompt."""
    if not terms:
        return "text.vocabulary is empty"
    if apiprompt.fields(url, terms)[1]:
        return "text.prompt leaves no room for them"
    return "the first term is too long"


def realtime_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with openai-realtime: what
    RealtimeSession sends as the model's prompt, or why nothing."""
    if config.realtime_model == "gpt-realtime-whisper":
        return "Realtime vocabulary: none sent, gpt-realtime-whisper takes no prompt"
    sent, fit = apiprompt.fields(config.realtime_url, terms, api_prompt())
    if "prompt" not in sent or not fit:  # what RealtimeSession._prompt() sends
        if "context_bias" in sent:  # Mistral's, not a prompt
            return "Realtime vocabulary: none sent, this realtime_url takes no prompt"
        return "Realtime vocabulary: none sent, " + no_terms_reason(config.realtime_url, terms)
    rest = f"; the other {len(terms) - fit} don't fit" if fit < len(terms) else ""
    return f"Realtime vocabulary: {fit} terms as the prompt{rest}"


def mistral_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with mistral-realtime: the
    terms MistralRealtimeSession sends as context_bias."""
    if not terms:
        return "Realtime vocabulary: none sent, text.vocabulary is empty"
    fit = min(len(terms), apiprompt.CONTEXT_BIAS_TERMS)
    rest = f"; the other {len(terms) - fit} don't fit" if fit < len(terms) else ""
    return f"Realtime vocabulary: {fit} terms as context_bias{rest}"


def deepgram_vocabulary_line(label: str, terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with Deepgram: the terms
    sent as keyterm, live or to the pre-recorded endpoint."""
    if not terms:
        return f"{label}: none sent, text.vocabulary is empty"
    if not deepgram.keyterms_that_fit(terms):
        return f"{label}: none sent, the first term is too long"
    fit = len(deepgram.keyterms_that_fit(terms))
    rest = f"; the other {len(terms) - fit} don't fit" if fit < len(terms) else ""
    return f"{label}: {fit} terms as keyterm{rest}"


def elevenlabs_vocabulary_line(label: str, terms: list[str], sent: list[str]) -> str:
    """The start-up line for text.api_vocabulary with ElevenLabs: the terms
    sent as keyterms, live (keyterms_that_fit) or in batch (batch_keyterms)."""
    if not terms:
        return f"{label}: none sent, text.vocabulary is empty"
    if not sent:
        return f"{label}: none sent, no term fits ElevenLabs' limits"
    rest = f"; the other {len(terms) - len(sent)} don't fit" if len(sent) < len(terms) else ""
    return f"{label}: {len(sent)} terms as keyterms{rest}"


def speechmatics_vocabulary_line(label: str, terms: list[str], model: str | None) -> str:
    """The start-up line for text.api_vocabulary with Speechmatics: the terms
    sent as additional_vocab, live or to the batch API."""
    if speechmatics.multilingual(model):
        return f"{label}: none sent, {model} takes no custom dictionary"
    if not terms:
        return f"{label}: none sent, text.vocabulary is empty"
    fit = len(speechmatics.vocab_that_fit(terms))
    if not fit:
        return f"{label}: none sent, no term has at most {speechmatics.VOCAB_WORDS} words"
    rest = f"; the other {len(terms) - fit} don't fit" if fit < len(terms) else ""
    return f"{label}: {fit} terms as additional_vocab{rest}"


def gemini_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with Gemini: the terms
    sent as customVocabulary."""
    if not terms:
        return "Realtime vocabulary: none sent, text.vocabulary is empty"
    sent = len(gemini.vocabulary_that_fit(terms))
    rest = f"; the other {len(terms) - sent} don't fit" if sent < len(terms) else ""
    return f"Realtime vocabulary: {sent} terms as customVocabulary{rest}"


def soniox_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with Soniox: the terms
    sent as context terms."""
    if not terms:
        return "Realtime vocabulary: none sent, text.vocabulary is empty"
    sent = len(soniox.terms_that_fit(terms))
    if not sent:
        return "Realtime vocabulary: none sent, the first term is too long"
    rest = f"; the other {len(terms) - sent} don't fit" if sent < len(terms) else ""
    return f"Realtime vocabulary: {sent} terms as context terms{rest}"


def assemblyai_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with AssemblyAI: the terms
    sent as keyterms_prompt."""
    if not terms:
        return "Realtime vocabulary: none sent, text.vocabulary is empty"
    sent = len(assemblyai.keyterms_that_fit(terms))
    if not sent:
        return "Realtime vocabulary: none sent, every term is over 50 characters"
    rest = f"; the other {len(terms) - sent} don't fit" if sent < len(terms) else ""
    return f"Realtime vocabulary: {sent} terms as keyterms_prompt{rest}"


def gladia_vocabulary_line(terms: list[str]) -> str:
    """The start-up line for text.api_vocabulary with Gladia: the terms
    sent as custom_vocabulary."""
    if not terms:
        return "Realtime vocabulary: none sent, text.vocabulary is empty"
    sent = len(gladia.terms_that_fit(terms))
    if not sent:
        return "Realtime vocabulary: none sent, the terms are too long"
    rest = f"; the other {len(terms) - sent} don't fit" if sent < len(terms) else ""
    return f"Realtime vocabulary: {sent} terms as custom_vocabulary{rest}"


def wav_seconds(wav_buffer: io.BytesIO) -> float:
    """The length of the WAV in `wav_buffer`, 0 if it doesn't read as one."""
    position = wav_buffer.tell()
    try:
        wav_buffer.seek(0)
        with wave.open(wav_buffer) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return 0.0
    finally:
        wav_buffer.seek(position)


def model_of(entry: capabilities.Capability) -> str | None:
    """The model `entry` is asked for, as config sets it."""
    model = getattr(config, entry.model_key, None) if entry.model_key else None
    return model if isinstance(model, str) and model.strip() else entry.default_model


def stream_entry() -> capabilities.Capability:
    """The capabilities entry of the engine that streams."""
    keys = (
        "realtime_model",
        "realtime_url",
        "mistral_realtime_url",
        "deepgram_realtime_url",
        "elevenlabs_realtime_url",
        "gemini_realtime_url",
        "gemini_realtime_model",
        "speechmatics_realtime_url",
        "speechmatics_realtime_model",
        "soniox_realtime_url",
        "soniox_realtime_model",
        "assemblyai_realtime_url",
        "assemblyai_realtime_model",
        "gladia_realtime_url",
        "gladia_realtime_model",
    )
    settings = {key: getattr(config, key, None) for key in keys}
    return capabilities.entry(config.stream_engine, settings)


def record_usage(kind: str, entry: capabilities.Capability, seconds: float):
    """Count `seconds` of audio `entry` transcribed in the usage file (#138).

    Never fails the dictation: a record that can't be written is warned
    about in the stream log, and the dictation goes on.
    """
    if not seconds or seconds <= 0:
        return
    try:
        line = usage.record(
            kind, entry, seconds, model_of(entry), getattr(config, "language", None),
            getattr(config, "cost_per_min", None) or {},
            profile=usage_profile,
        )
        usage.append(line)
    except Exception as e:
        log_stream_safely(f"usage not recorded: {type(e).__name__}: {e}")


def record_dictation(audio: np.ndarray, live) -> None:
    """Count what the dictation's engine heard: a cloud stream the seconds
    it bills (`billed_seconds()`, mostly the seconds sent), a local one (or
    a local final engine) the recording. The API counts its own requests
    in transcribe_api."""
    try:
        if isinstance(live, RealtimeSession):
            record_usage("stream", stream_entry(), live.billed_seconds())
        elif live is not None:
            record_usage("stream", stream_entry(), len(audio) / SAMPLE_RATE)
        elif not uses_api_after_stop() and len(audio) >= SAMPLE_RATE * 0.5 and has_speech(audio):
            # Only what transcribe() passes to the engine: not a short or silent take.
            record_usage("final", capabilities.ENTRIES[config.final_engine], len(audio) / SAMPLE_RATE)
    except Exception as e:
        log_stream_safely(f"usage not recorded: {type(e).__name__}: {e}")


def to_wav(audio: np.ndarray) -> io.BytesIO:
    """The recording as a 16-bit WAV in memory, as pending.wav keeps it."""
    wav_buffer = io.BytesIO()
    wavfile.write(wav_buffer, SAMPLE_RATE, (audio * 32767).astype(np.int16))
    wav_buffer.seek(0)
    return wav_buffer


def whisper_language() -> str | None:
    """config.language as faster-whisper takes it: `en` for `en-GB`, which
    it refuses (#139; the APIs and cloud engines get the code as written)."""
    return languages.whisper_code(config.language)


class Transcript(NamedTuple):
    """transcribe()'s text, and whether a hosted provider answered it
    (not Whisper: local, a Whisper server, or after an API failure)."""

    text: str
    hosted: bool = False


def api_hosted() -> bool:
    """Whether API requests go to a hosted provider and model not running
    Whisper (#155)."""
    return capabilities.hosted_provider(api_endpoint(), getattr(config, "api_model", None))


def made_up(text: str, hosted: bool) -> bool:
    """Whether `text` is likely a "Thank you." Whisper made up: a hosted
    provider's answer is what was said; Whisper's, local or behind an API,
    goes through the hallucination check (#155), and so does text.prompt
    echoed back (#192). The stop, the retry key and the API after a stream
    engine heard no words all use this rule."""
    return not hosted and (is_hallucination(text) or apiprompt.echoes(text, api_prompt()))


def transcribe(audio: np.ndarray, tail_from: int = 0, language: str | None = None) -> Transcript:
    """Transcribe audio to text.

    With Whisper or Parakeet as final engine, only audio from sample
    `tail_from` on is transcribed: streaming has typed everything before it,
    and the cost grows with the audio length. Retry still gets the whole
    recording. Without a configured language, Whisper takes `language`
    (detected while streaming) instead of guessing it from a short tail.
    The caller clears the pending audio once it keeps the text.
    """
    if len(audio) < SAMPLE_RATE * 0.5:  # < 500ms
        return Transcript("")

    # Check if audio has enough energy (not just silence)
    if not has_speech(audio):
        return Transcript("")

    wav_buffer = to_wav(audio)

    # Save pending audio BEFORE transcription (for retry on failure)
    if history:
        history.save_pending_audio(wav_buffer)

    wav_buffer.seek(0)

    # The tail is a slice of a recording that had speech; it may have none.
    # A short one is fine: it can be a last one-word sentence.
    tail = audio[tail_from:]
    if tail_from and not has_speech(tail):
        return Transcript("")

    hosted = False
    engine = "api" if uses_api_after_stop() else config.final_engine
    if engine == "api":
        try:
            text = transcribe_api(wav_buffer)
            hosted = api_hosted()
        except CreditExhausted as e:
            host = urllib.parse.urlsplit(api_endpoint() or "").hostname or "api"
            if credit_mode() == "error":
                refuse_credit(e)
            local = (
                switch_to_local(credit.vendor_name(host), why=str(e))
                if credit_fallback_on() and not config.api
                else None
            )
            if local is None:
                raise
            log_stream(f"{e}; this recording and the rest of the run go to local {local}")
            engine = local
        except Exception as e:
            # final_engine api beside a local engine: the local Whisper
            # finishes instead, so an outage doesn't lose the end (#91).
            if config.api or whisper_model is None:
                raise
            log_stream(f"API failed ({e}); final pass with local Whisper instead")
            engine = "whisper"
            if not getattr(config, "stream", False):  # streaming counted the dictation already
                record_usage("final", capabilities.ENTRIES["whisper"], len(audio) / SAMPLE_RATE)
    if engine == "api":
        pass
    elif engine == "parakeet":
        text = parakeet.transcribe(stream_model, tail)
    elif engine == "nemotron":
        text = nemotron.transcribe(nemotron_engine, audio, config.language)
    else:
        # Use local model
        wav_buffer.seek(0)
        audio_for_whisper = tail.astype(np.float32)
        segments, _ = whisper_model.transcribe(
            audio_for_whisper, language=whisper_language() or language, hotwords=hotwords,
            initial_prompt=whisper_prompt(),
        )
        text = " ".join(seg.text for seg in segments).strip()

    return Transcript(text, hosted)


# === Paste ===
def paste_text(
    text: str,
    restore_clipboard: bool = True,
    debounce: bool = True,
    keep_on_failure: bool = True,
    focus: bool = True,
):
    """Paste text into the target window.

    Streaming pastes several times per recording, so it turns off the
    debounce and restores the clipboard once at the end instead: a delayed
    restore from one paste would otherwise overwrite the next one's text.
    Without focus (a streamed chunk, #181) the window is never activated:
    FocusLeft raises if another window has the focus.
    """
    global _last_paste_time

    # Debounce: prevent pasting twice within PASTE_DEBOUNCE_MS
    now = time.time() * 1000
    if debounce and now - _last_paste_time < PASTE_DEBOUNCE_MS:
        if DEBUG_PASTE:
            print(f"[DEBUG] paste_text BLOCKED by debounce (delta={now - _last_paste_time:.0f}ms)")
        return  # Skip duplicate paste
    previous, _last_paste_time = _last_paste_time, now

    if DEBUG_PASTE:
        import traceback
        print(f"[DEBUG] paste_text called at {now:.0f}ms")
        print(f"[DEBUG] text length: {len(text)}, preview: {text[:50]!r}")
        print(f"[DEBUG] call stack:\n{''.join(traceback.format_stack()[-4:-1])}")

    try:
        paste_now(text, restore_clipboard, keep_on_failure, focus)
    except BaseException:
        # Nothing was pasted: a retry right after must not be dropped as a
        # duplicate, or its caller would take the text as written.
        _last_paste_time = previous
        raise


def emacs_end(attempts: int = 3) -> bool:
    """talktype-end, retried as a session's end() does: an open region
    keeps the REC mark and makes talktype-undo-last refuse. The text is
    written either way; a region left open is said, and closed by the next
    talktype-begin."""
    for attempt in range(attempts):
        if attempt:
            time.sleep(EMACS_END_RETRY_S)
        if emacs_call("talktype-end"):
            return True
    print("[paste] Emacs did not close the dictation region; the next dictation closes it", flush=True)
    show_status("⚠️ EMACS", "Could not close the dictation region")
    return False


def write_text(text: str) -> str:
    """Write a whole text into target_window: the final paste, the
    re-paste and the retry key. Returns the route it took.

    An Emacs (emacs_route(): a frame, or kitty running it) gets the text
    through emacsclient and talktype.el, as one dictation the undo key
    can remove: "emacs". Keys and Ctrl+V are commands there (#151), so
    EmacsNotWritten raises if no server of it is found or Emacs refuses.
    Any other window gets paste_text(): "paste". The log names the
    window's WM_CLASS. XTimeout raises, as in paste_text().
    """
    if control_emacs:
        # Started from Emacs through the control socket (#274): no window.
        print(f"[paste] {len(text)} chars by {route_label('emacs')} into the control socket's Emacs", flush=True)
        return write_into_emacs(text, "emacs")
    check_target()
    if window_is_kitty(target_window) and focus_left(target_window):
        # emacs_route() reads the focused kitty pane: the recording's
        # window gets the focus back first (#92; the non-streamed paste keeps
        # this, a streamed write never activates since #181).
        focus_window(target_window)
    route = emacs_route() or "paste"
    print(f"[paste] {len(text)} chars by {route_label(route)} into {window_label(target_window)}", flush=True)
    if route == "paste":
        paste_text(text)
        return route
    return write_into_emacs(text, route)


def write_into_emacs(text: str, route: str) -> str:
    """text into the Emacs server found (emacs_socket_used) as one dictation;
    EmacsNotWritten if Emacs refuses it."""
    if not emacs_begin():
        raise EmacsNotWritten(
            "Emacs refused talktype-begin (read-only buffer, minibuffer, or talktype.el "
            "not loaded); nothing written, the text is in the history",
            "Emacs refused; the text is in the history",
        )
    try:
        written = emacs_call("talktype-append", text)
    finally:
        emacs_end()
    if not written:
        raise EmacsNotWritten(
            "Emacs did not take the text; the text is in the history",
            "Emacs refused; the text is in the history",
        )
    return route


def paste_now(
    text: str, restore_clipboard: bool, keep_on_failure: bool = True, focus: bool = True
):
    """paste_text without the debounce.

    A paste that X doesn't answer (XTimeout) leaves the text on the
    clipboard for Ctrl+V by hand, unless keep_on_failure is false (a
    streamed chunk, whose text the history keeps): then the clipboard is
    restored as after a paste. Into xterm and urxvt the text is typed
    (types_instead()) and the clipboard never touched; typing that X
    doesn't answer may have typed part of it.
    """
    check_target()
    if types_instead(target_window, text):
        ready_for_keys(focus)
        type_text(text)
        return
    # Save old clipboard: a restore still waiting holds it (#119)
    old_clipboard, pending = take_pending() if restore_clipboard else (None, None)

    # Set new clipboard (XTimeout: X doesn't answer, nothing written over)
    try:
        clipboard_copy(text)
    except BaseException:
        # Nothing written over: the restore taken over still applies.
        if pending is not None:
            schedule_restore(pending[1], MIN_RESTORE_S, pasted=pending[2])
        raise
    time.sleep(0.05)
    try:
        send_paste_keys(focus)
    except FocusLeft:
        if restore_clipboard:  # nothing pasted: the user's text comes back
            restore_later(text, old_clipboard)
        raise
    except XTimeout:
        if not keep_on_failure:
            restore_later(text, old_clipboard)
        raise
    restore_later(text, old_clipboard)


def send_paste_keys(focus: bool = True):
    """Focus target_window and send its paste shortcut (paste_now's keys).

    Without focus (a streamed chunk, #181) the window is not activated;
    FocusLeft raises, before any key, if another window has the focus.
    The keys wait while the user holds a modifier (#194).
    """
    ready_for_keys(focus)  # checked last, just before the keys

    # Determine paste shortcut
    is_terminal = is_terminal_window(target_window) if target_window else False

    if SYSTEM == "Linux":
        key = "ctrl+shift+v" if is_terminal else "ctrl+v"
        if DEBUG_PASTE:
            print(f"[DEBUG] xdotool sending: {key} (is_terminal={is_terminal})")
        # Use --clearmodifiers to prevent interference from held modifier keys
        # Use --delay to ensure clean key release
        x_keys(["xdotool", "key", "--clearmodifiers", "--delay", "50", key])
        if DEBUG_PASTE:
            print(f"[DEBUG] xdotool completed")

    elif SYSTEM == "Windows":
        import pyautogui
        if is_terminal:
            # Windows Terminal and modern terminals use Ctrl+V
            pyautogui.hotkey('ctrl', 'v')
        else:
            pyautogui.hotkey('ctrl', 'v')

    elif SYSTEM == "Darwin":
        import pyautogui
        pyautogui.hotkey('command', 'v', interval=0.05)  # 50ms between keys for cold start reliability


def restore_later(text: str, old_clipboard: str | None):
    """Put old_clipboard back after a delay, if the clipboard still holds text."""
    # Base 1.0s + 10ms per 100 chars, capped at 3.0s: the window reads the
    # clipboard first, longer for a long text.
    delay = min(3.0, MIN_RESTORE_S + len(text) * 0.0001)
    schedule_restore(old_clipboard, delay, pasted=text)


MIN_RESTORE_S = 1.0  # the shortest wait before a paste's restore
RESTORE_TRIES = 3  # a restore X doesn't answer is tried again (#147) ...
RESTORE_RETRY_S = 2.0  # ... after this wait


# The user's clipboard, waiting in a restore thread to be put back (#119):
# (generation, the clipboard from before, the text written over it, or
# None if that is unknown: then it writes in any case). A paste or a
# session's save_clipboard() within the delay takes the saved text over
# instead of reading the clipboard, which still holds the last dictation,
# and the waiting thread then writes nothing: its generation is no longer
# the pending one. Without this, two pastes in a row restored the first
# dictation over the user's clipboard, and a restore landing between a
# streamed chunk's copy and its Ctrl+V pasted the wrong text.
_clipboard_lock = threading.Lock()
_pending_clipboard: tuple[int, str, str | None] | None = None
_clipboard_generation = 0


def xclip_in_use() -> bool:
    """True if the clipboard goes through xclip (bounded by X_TIMEOUT_S, #147).

    Linux with xclip installed, except under Wayland with wl-copy, which
    pyperclip prefers there; otherwise pyperclip picks the tool (xsel,
    wl-copy, pbcopy, the Windows API), unbounded as before.
    """
    if SYSTEM != "Linux" or not shutil.which("xclip"):
        return False
    return not (os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"))


XCLIP_CLIPBOARD = ["xclip", "-selection", "clipboard"]


def clipboard_copy(text: str):
    """pyperclip.copy through x_run, so xclip's timeout is XTimeout (#147)."""
    if xclip_in_use():
        x_run(XCLIP_CLIPBOARD, input=text.encode("utf-8"))
    else:
        pyperclip.copy(text)


def clipboard_paste() -> str:
    """pyperclip.paste through x_output; XTimeout if xclip doesn't answer.

    An empty clipboard is "" (xclip -o exits 1 with no text to give).
    """
    if not xclip_in_use():
        return pyperclip.paste()
    try:
        return x_output(XCLIP_CLIPBOARD + ["-o"]).decode("utf-8", errors="replace")
    except subprocess.CalledProcessError:
        return ""


def take_clipboard() -> str | None:
    """The user's clipboard, to restore after writing over it.

    A restore still waiting is cancelled and its saved text returned, as
    long as the clipboard holds what it waits to replace (or can't be
    read); a clipboard the user changed since is theirs, and returned as
    it is. None if the clipboard can't be read and nothing waits.
    """
    return take_pending()[0]


def take_pending() -> tuple[str | None, tuple | None]:
    """take_clipboard(), and the pending restore it cancelled (or None).

    XTimeout if the clipboard's owner doesn't answer (#147): what it holds
    is unknown, not unreadable, so nothing may be written over it; the
    restore waiting stays.
    """
    global _pending_clipboard
    with _clipboard_lock:
        try:
            current = clipboard_paste()
        except XTimeout:
            raise
        except Exception:  # no clipboard tool: unreadable
            current = None
        pending, _pending_clipboard = _pending_clipboard, None
        if pending is not None and (current is None or pending[2] in (None, current)):
            return pending[1], pending
        return current, pending


def schedule_restore(saved: str | None, delay: float, pasted: str | None = None,
                     tries: int = RESTORE_TRIES):
    """Put saved back on the clipboard after delay, in a thread.

    With pasted, only if the clipboard still holds it: one copied or cut
    since is the user's. Nothing if take_clipboard() took it over first.
    If X doesn't answer (#147), saved stays pending: tried again after
    RESTORE_RETRY_S, at most tries times in all, and then left for the
    next paste or session to take over.
    """
    global _pending_clipboard, _clipboard_generation
    if saved is None:  # an empty one is restored too
        return
    with _clipboard_lock:
        _clipboard_generation += 1
        generation = _clipboard_generation
        _pending_clipboard = (generation, saved, pasted)

    def restore():
        global _pending_clipboard
        time.sleep(delay)
        with _clipboard_lock:
            if _pending_clipboard is None or _pending_clipboard[0] != generation:
                return  # a later paste or session took it over
            _pending_clipboard = None
            retry = False
            try:
                if pasted is None or clipboard_paste() == pasted:
                    clipboard_copy(saved)
            except XTimeout:
                # Keep the user's text: whether a copy cut off took the
                # clipboard, the check before the next try tells.
                _pending_clipboard = (generation, saved, pasted)
                retry = tries > 1
            except Exception:  # no clipboard tool: it stays as it is
                pass
        if retry:
            schedule_restore(saved, RESTORE_RETRY_S, pasted, tries - 1)

    threading.Thread(target=restore, daemon=True, name=CLIPBOARD_RESTORE_THREAD).start()


# Terminals that paste on neither Ctrl+V nor Ctrl+Shift+V by default (#121):
# xterm and urxvt paste with Shift+Insert, from PRIMARY in xterm and from
# CLIPBOARD or PRIMARY in urxvt depending on its version and settings. So
# paste_now() types into them instead, as the streaming route does.
# Compared exactly with the WM_CLASS instance or class (lower case).
TYPE_TERMINALS = frozenset({"xterm", "uxterm", "urxvt", "rxvt", "rxvt-unicode"})


def types_instead(window, text: str) -> bool:
    """True if paste_now() types text into window rather than pasting it.

    Only into TYPE_TERMINALS, only text the locale can encode, and only
    text without control characters:
    typed, a line break is the Return key, which would run the line in a
    shell, a tab completes, Escape or Ctrl+C act on the program (a paste
    arrives bracketed and does none of that). Such text is pasted as
    before and stays in the history for the re-paste key.
    """
    if SYSTEM != "Linux" or not window or any(c < " " or c == "\x7f" for c in text):
        return False
    try:
        os.fsencode(text)  # type_text()'s encoding: "€" has none in Latin-1
    except UnicodeEncodeError:
        return False  # pasted, as before
    return bool(TYPE_TERMINALS.intersection(window_classes(window)))


def type_text(text: str):
    """Type text into the focused window with xdotool, with a timeout
    that grows with its length.

    The text goes to xdotool's stdin (--file -), not its arguments, which
    other local users can read in /proc while it types. Encoded as an
    argument would be (os.fsencode, the locale's encoding): xdotool decodes
    both with the locale's.
    """
    x_keys(["xdotool", "type", "--clearmodifiers", "--delay", "4", "--file", "-"],
          timeout=X_TIMEOUT_S + X_TYPE_S * len(text), input=os.fsencode(text))


# === Streaming ===
# Terminals that paste on Ctrl+Shift+V, compared exactly with the WM_CLASS
# instance or class (lower case): as substrings, "st" would match Steam and
# Postman. Not kitty (its own route), xterm or urxvt (no Ctrl+Shift+V paste).
# wezterm until it gets its own route; its class is org.wezfurlong.wezterm.
PASTE_TERMINALS = frozenset({
    "gnome-terminal", "gnome-terminal-server", "tilix", "terminator",
    "alacritty", "foot", "konsole", "xfce4-terminal", "mate-terminal",
    "lxterminal", "sakura", "terminology", "wezterm", "org.wezfurlong.wezterm",
    "st", "st-256color",
})


def window_classes(window_id) -> tuple[str, ...]:
    """The WM_CLASS instance and class of an X11 window, in lower case."""
    if SYSTEM != "Linux" or not window_id:
        return ()
    try:
        wm_class = x_output(["xprop", "-id", window_id, "WM_CLASS"]).decode()
    except XTimeout:
        raise
    except Exception:
        return ()
    return tuple(name.lower() for name in re.findall(r'"([^"]*)"', wm_class))


def window_class_has(window_id, names) -> bool:
    """True if the window's WM_CLASS (X11) contains one of the names."""
    if SYSTEM != "Linux" or not window_id:
        return False
    try:
        wm_class = x_output(["xprop", "-id", window_id, "WM_CLASS"]).decode().lower()
    except XTimeout:
        raise
    except Exception:
        return False
    return any(name in wm_class for name in names)


def window_is_kitty(window_id) -> bool:
    """True if the window is a kitty terminal."""
    return window_class_has(window_id, ("kitty",))


def window_pid(window_id) -> int | None:
    """The process ID behind a window (_NET_WM_PID), if the window has one.

    XTimeout raises: None means "no PID", which emacs_route() takes as
    the server's own frame.
    """
    if not window_id:
        return None
    try:
        out = x_output(["xprop", "-id", window_id, "_NET_WM_PID"]).decode()
        return int(out.rsplit("=", 1)[1])
    except XTimeout:
        raise
    except Exception:
        return None


def kitty_socket() -> str:
    """kitty's socket, with {kitty_pid} filled in from the focused window.

    kitty appends its PID to a listen_on path unless the path contains
    {kitty_pid}, so the socket name changes with every kitty start;
    `listen_on unix:${XDG_RUNTIME_DIR}/kitty-{kitty_pid}.sock` plus the same
    template here finds the right one, also with several kitty instances.
    """
    template = config.kitty_socket
    if "{kitty_pid}" not in template:
        return template
    return template.replace("{kitty_pid}", str(window_pid(target_window)))


def kitty_reachable() -> bool:
    """True if kitty answers on its remote-control socket."""
    try:
        done = subprocess.run([config.kitten, "@", "--to", kitty_socket(), "ls"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except XTimeout:
        raise  # from window_pid(): the window is unknown, not "no kitty"
    except Exception:
        return False
    return done.returncode == 0


def window_is_emacs(window_id) -> bool:
    """True if the window is a GUI Emacs frame (WM_CLASS "emacs", "Emacs")."""
    if SYSTEM != "Linux" or not window_id:
        return False
    try:
        wm_class = x_output(["xprop", "-id", window_id, "WM_CLASS"]).decode().lower()
    except XTimeout:
        raise
    except Exception:
        return False
    return "emacs" in wm_class


def lisp_string(text: str) -> str:
    """text as an Emacs Lisp string literal, in plain ASCII.

    Inside a Lisp string only \\ and " are special, so the transcript stays
    data whatever it contains. Newlines, control and non-ASCII characters
    become \\n, \\uXXXX or \\UXXXXXXXX escapes: the expression emacsclient
    carries is then ASCII, independent of either side's locale.
    """
    out = []
    for ch in text:
        if ch in '\\"':
            out.append("\\" + ch)
        elif " " <= ch <= "~":
            out.append(ch)
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) <= 0xFFFF:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(f"\\U{ord(ch):08x}")
    return '"' + "".join(out) + '"'


# The socket of the Emacs server the last route choice found (#151):
# config.emacs_socket, EMACS_SOCKET_NAME or one in the socket directory.
# Every emacsclient call after it goes there, talktype.el's for the
# recording and the undo key's. None: config.emacs_socket, or
# emacsclient's own default.
emacs_socket_used: str | None = None
FOUND = object()  # emacsclient()'s socket by default: emacs_socket_used


def emacsclient(
    expr: str, capture: bool = False, timeout: float = 2, socket=FOUND, files=()
) -> subprocess.CompletedProcess | None:
    """Evaluate expr in the Emacs server; None if emacsclient could not run.

    socket is the server's socket (None: emacsclient's default); FOUND,
    the default, is emacs_socket_used, or else config.emacs_socket.
    files are the text files expr reads (emacs_text()); they are removed
    afterwards in case Emacs did not.
    """
    if socket is FOUND:
        socket = emacs_socket_used or getattr(config, "emacs_socket", None)
    cmd = [config.emacsclient]
    if socket:
        cmd += ["-s", socket]
    cmd += ["--eval", expr]
    keep = False
    try:
        pipe = subprocess.PIPE if capture else subprocess.DEVNULL
        return subprocess.run(cmd, stdout=pipe, stderr=pipe, timeout=timeout)
    except subprocess.TimeoutExpired:
        # Emacs may only be busy and run the request later, which then
        # reads the files: the old argv text would have been inserted then
        # too. talktype-read-file deletes them; emacstext.prune() removes
        # the ones Emacs never reads, with the next write.
        keep = True
        return None
    except OSError:
        return None
    finally:
        if not keep:
            emacstext.remove_files(files)


def emacs_text(text: str, files: list) -> str:
    """A Lisp expression for text that keeps it out of emacsclient's
    arguments, which other users can read in /proc/PID/cmdline (#158): the
    text goes into a file only the user can read, as UTF-8, which
    talktype-read-file reads and deletes. The path is added to files, for
    emacsclient() to remove if Emacs does not. Raises OSError."""
    path = emacstext.write(text)
    files.append(path)
    return f"(talktype-read-file {lisp_string(path)})"


def emacs_texts(build, *texts: str):
    """build(*expressions) for texts passed by emacs_text(); returns
    (expr, files), or (None, []) if a file could not be made."""
    files: list = []
    try:
        return build(*(emacs_text(text, files) for text in texts)), files
    except OSError as error:
        emacstext.remove_files(files)
        log_stream(f"no private file to give Emacs the text: {error}")
        return None, []


def emacs_call(function: str, *args: str) -> bool:
    """Call a talktype.el function with string arguments; True if it succeeded.

    talktype-begin is asked in the same call whether the loaded talktype.el
    has talktype-read-file (see emacs_begin()), else EmacsNotWritten."""
    expr, files = emacs_texts(lambda *a: "(" + " ".join([function, *a]) + ")", *args)
    if expr is None:
        return False
    if function == "talktype-begin":
        done = emacsclient(f"(if (fboundp 'talktype-read-file) {expr} 'outdated)", capture=True, files=files)
        outdated_check(done)
    else:
        done = emacsclient(expr, files=files)
    return done is not None and done.returncode == 0


def emacs_tail(text: str, tail: str) -> bool | None:
    """Append settled text and show the new tail, in one emacsclient call.

    One call, so Emacs never redisplays the appended words next to the old
    tail. True if both arrived, None if only the text did (the tail
    failed), False if the text did not. A failing tail is caught in
    Emacs, not signalled: an error over emacsclient can take seconds.
    """
    def build(tail_text, text_expr=None):
        set_tail = f"(ignore-errors (talktype-set-tail {tail_text}))"
        if text_expr is None:
            return set_tail
        return f"(progn (talktype-append {text_expr}) {set_tail})"

    expr, files = emacs_texts(build, *([tail, text] if text else [tail]))
    if expr is None:
        return False
    done = emacsclient(expr, capture=True, files=files)
    if done is None or done.returncode != 0:
        return False
    return True if (done.stdout or b"").strip() == b"t" else None


def emacs_server_pid(socket=FOUND) -> int | None:
    """The process ID of the Emacs server on socket (as emacsclient() takes
    it), None if none answers."""
    done = emacsclient("(emacs-pid)", capture=True, socket=socket)
    if done is None or done.returncode != 0:
        return None
    try:
        return int(done.stdout)
    except (TypeError, ValueError):
        return None


def kitty_focused_window(socket: str | None = None, timeout: float = 2) -> dict:
    """The focused kitty window as `kitten @ ls` describes it, {} if none."""
    try:
        # List argv, no shell: kitten and the socket come from the user's own
        # config, "ls" is constant, and nothing of the transcript is passed.
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit
        done = subprocess.run([config.kitten, "@", "--to", socket or kitty_socket(), "ls"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        os_windows = json.loads(done.stdout)
    except XTimeout:
        raise  # from window_pid(), as in kitty_reachable()
    except Exception:
        return {}
    # kitty marks the active window of every tab is_focused, so only the
    # focused tab of the focused OS window holds the one with the focus.
    for os_window in os_windows if isinstance(os_windows, list) else []:
        if not os_window.get("is_focused"):
            continue
        for tab in os_window.get("tabs", []):
            if not tab.get("is_focused"):
                continue
            for window in tab.get("windows", []):
                if window.get("is_focused"):
                    return window
    return {}


def kitty_foreground_processes() -> list[dict]:
    """The foreground processes of the focused kitty window, from `kitten @ ls`."""
    return kitty_focused_window().get("foreground_processes", [])


def kitty_window(socket: str | None = None, timeout: float = 2) -> tuple:
    """The focused kitty window: X window, kitty socket and kitty's window id.

    The undo key compares it with the window a dictation went to; the id
    is None if kitty doesn't answer.
    """
    socket = socket or kitty_socket()
    try:
        focused = active_window()  # XTimeout raises: no pane pinned or undone blind
    except XTimeout:
        raise
    except Exception:
        focused = None
    return (focused, socket, kitty_focused_window(socket, timeout).get("id"))


def emacsclient_socket(cmdline: list[str], environ=None) -> str:
    """The server socket name an emacsclient command line connects to
    (emacssocket.client_socket): -s, else environ's EMACS_SOCKET_NAME,
    else "server"; "" for a TCP server file."""
    return emacssocket.client_socket(cmdline, environ)


def process_environ(pid) -> dict:
    """A process's environment, from /proc; {} if it can't be read.

    An emacsclient started from a shell with EMACS_SOCKET_NAME has no -s
    on its command line, and goes to that socket all the same.
    """
    try:
        raw = Path(f"/proc/{int(pid)}/environ").read_bytes()
    except (OSError, TypeError, ValueError):
        return {}
    items = raw.decode(errors="replace").split("\0")
    return dict(item.split("=", 1) for item in items if "=" in item)


def process_cwd(pid) -> str | None:
    """A process's working directory, from /proc; None if it can't be read."""
    try:
        return os.readlink(f"/proc/{int(pid)}/cwd")
    except (OSError, TypeError, ValueError):
        return None


def client_socket_file(process: dict) -> str:
    """The socket file an emacsclient process (from `kitten @ ls`) connects
    to, "" for a TCP server file.

    Seen from the client: a relative path from its working directory, a
    name in the socket directories of its own environment, so a socket
    of the same name elsewhere is another server (Devin Review).
    """
    pid = process.get("pid")
    environ = process_environ(pid)
    socket = emacsclient_socket(process.get("cmdline") or [], environ)
    if not socket:
        return ""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    dirs = emacssocket.client_dirs(environ, uid, emacs_socket_dirs())
    return emacssocket.resolve(emacssocket.client_path(socket, process_cwd(pid)), dirs)


def emacs_socket_dirs() -> list[str]:
    """Where Emacs puts its sockets, for this process's user."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return emacssocket.socket_dirs(os.environ, uid)


def emacs_candidates() -> list[str | None]:
    """The sockets to try, in order (emacssocket.candidates): the config's
    emacs_socket alone, else EMACS_SOCKET_NAME and the sockets in
    emacs_socket_dirs()."""
    configured = getattr(config, "emacs_socket", None)
    if configured:
        return [configured]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    found = [s for d in emacs_socket_dirs() for s in emacssocket.sockets_in(d, uid)]
    return emacssocket.candidates(None, os.environ.get("EMACS_SOCKET_NAME"), found, emacs_socket_dirs())


class EmacsNotWritten(Exception):
    """Nothing could go into an Emacs by emacsclient, and keys or Ctrl+V
    would be commands there (#151): nothing is written, and the text
    stays in the history for the re-paste key.

    str() is the log line, detail the status line under the title.
    """

    def __init__(self, message: str, detail: str):
        super().__init__(message)
        self.detail = detail


def emacs_unreached(tried: list[str], window: bool) -> EmacsNotWritten:
    """EmacsNotWritten for no server found, naming the sockets tried and the fix."""
    names = ", ".join(tried)
    what = "the window is an Emacs, and no Emacs server of it answers" if window else "no Emacs server answers"
    return EmacsNotWritten(
        f"{what} (tried {names}); nothing written, the text is in the history. "
        "An Emacs started as --daemon=NAME or --fg-daemon=NAME listens on NAME: "
        "set transcription.emacs_socket: NAME",
        f"tried {names}; set emacs_socket",
    )


def emacs_server(ours) -> tuple[bool, str | None, list[str]]:
    """The first of emacs_candidates() with a server that ours(pid, socket)
    accepts: (found, its socket, the names of the sockets tried)."""
    tried = []
    for socket in emacs_candidates():
        tried.append(emacssocket.name(socket))
        pid = emacs_server_pid(socket)
        if pid is not None and ours(pid, socket):
            return True, socket, tried
    return False, None, tried


def emacs_route() -> str | None:
    """"emacs" if target_window shows an Emacs whose server answers, None
    if it shows no Emacs; emacs_socket_used becomes that server's socket.

    An Emacs is a GUI frame (WM_CLASS emacs) or a kitty window whose
    foreground process is emacs or emacsclient. Its server is the first
    of emacs_candidates() whose process is the frame's (_NET_WM_PID; any
    server for a frame without one), or in kitty the `emacs -nw` itself or
    the one the emacsclient there connects to. A server of another Emacs
    is not this one.

    EmacsNotWritten if none is: keys there would be commands (#151).
    XTimeout raises.
    """
    global emacs_socket_used, emacs_frame
    frame_id = None
    if window_is_emacs(target_window):
        frame = window_pid(target_window)
        frame_id = os.fsdecode(target_window) if isinstance(target_window, bytes) else str(target_window)

        def ours(pid, socket):
            return frame is None or pid == frame
    elif window_is_kitty(target_window):
        processes = kitty_foreground_processes()
        names = [os.path.basename((p.get("cmdline") or [""])[0]) for p in processes]
        if not any(n.startswith("emacs") for n in names):
            return None
        pids = {p.get("pid") for p in processes}
        dirs = emacs_socket_dirs()
        clients = {
            client_socket_file(p)
            for p, n in zip(processes, names)
            if n.startswith("emacsclient")
        } - {""}

        def ours(pid, socket):
            return pid in pids or emacssocket.resolve(socket, dirs) in clients
    else:
        return None
    found, socket, tried = emacs_server(ours)
    if not found:
        # No Emacs found for this window: no default socket is left from
        # an earlier one.
        emacs_socket_used = emacs_frame = None
        raise emacs_unreached(tried, window=True)
    # Kept until the next Emacs is found: the undo key may still need it
    # after a write into another window.
    emacs_socket_used, emacs_frame = socket, frame_id
    return "emacs"


# The X window of the GUI frame the last emacs_route() found (decimal, as
# xdotool gives it), so talktype-begin opens the dictation in that frame
# even if another frame of the same Emacs was selected since. None: the
# server's selected frame (kitty, or a route chosen without a window).
emacs_frame: str | None = None


OUTDATED_TALKTYPE_EL = (
    "the talktype.el loaded in Emacs is older than TalkType (no talktype-read-file): "
    "update talktype.el and reload it (M-x load-file, or restart Emacs); "
    "nothing written, the text is in the history"
)


def outdated_check(done):
    """EmacsNotWritten if the answer to a guarded talktype-begin says the
    loaded talktype.el is too old to read the text files (#158)."""
    if done is not None and done.returncode == 0 and (getattr(done, "stdout", None) or b"").strip() == b"outdated":
        raise EmacsNotWritten(OUTDATED_TALKTYPE_EL, "Update and reload talktype.el; the text is in the history")


def emacs_begin() -> bool:
    """talktype-begin in emacs_frame (when the server has a frame with that
    outer-window-id), else in the server's selected window; True if it
    succeeded. An Emacs whose talktype.el has no talktype-read-file
    (TalkType upgraded, Emacs not) is asked first, in the same call, and
    opens nothing: EmacsNotWritten, since no text would reach it (#158)."""
    if not emacs_frame:
        return emacs_call("talktype-begin")
    begin = (
        "(let (frame) (dolist (f (frame-list)) "
        f"(when (equal (frame-parameter f 'outer-window-id) {lisp_string(emacs_frame)}) "
        "(setq frame f))) "
        "(if frame (progn (with-selected-frame frame (talktype-begin)) 'frame) "
        "(talktype-begin) 'selected))"
    )
    done = emacsclient(f"(if (fboundp 'talktype-read-file) {begin} 'outdated)", capture=True)
    if done is None or done.returncode != 0:
        return False
    outdated_check(done)
    answer = (done.stdout or b"").strip()
    if answer == b"selected":
        # A toolkit or window manager whose X window isn't the frame's
        # outer-window-id: the dictation is where Emacs's focus is.
        log_stream(f"no Emacs frame has the window {emacs_frame}; writing in the selected one")
    return True


def route_label(route: str) -> str:
    """A route as the journal names it; emacs with the socket it went to."""
    if route != "emacs":
        return route
    return f"emacs (socket {emacssocket.name(emacs_socket_used or getattr(config, 'emacs_socket', None))})"


def window_label(window) -> str:
    """The window as the journal names it: by its WM_CLASS (#151)."""
    if not window:
        return "no window"
    try:
        names = window_classes(window)
    except Exception:  # XTimeout too: a log line never stops a write
        return "a window of unknown WM_CLASS"
    return "WM_CLASS " + ", ".join(names) if names else "a window without WM_CLASS"


# Why the last route choice wrote nothing, for report_done(); None: no
# reason beyond the usual one.
route_refused: str | None = None


def choose_route() -> str:
    """Decide once per recording how streamed words reach the window.

    kitty: `kitten @ send-text` writes into the focused kitty window's
        terminal. No clipboard, no synthetic keys, no focus change, and any
        Unicode arrives intact; it needs listen_on in kitty.conf.
    type: xdotool keystrokes. xdotool produces characters missing from the
        keyboard (ü, ß, €) by remapping a spare key, which kitty misses, so
        "type-or-paste" pastes those chunks instead.
    paste: the clipboard and Ctrl+V per chunk, as before. Each chunk means a
        new xclip owning the clipboard (no window activation since #181), and in kitty
        a synchronous clipboard read (up to 2 s, stalling all its windows); on
        a GNOME desktop the terminal stayed blocked until recording stopped.
    terminal-paste: auto's route for the terminals in PASTE_TERMINALS (GNOME
        Terminal, Tilix, Alacritty, Konsole), whose WM_CLASS must match
        exactly, unlike is_terminal_window(): the clipboard and Ctrl+Shift+V,
        one paste per chunk, no window activation. Typed keys pile up in the
        X server behind a TUI that redraws on every key (Claude Code), so the
        text showed only after the recording and input froze. The blocking
        under paste was kitty's synchronous clipboard read, which these
        terminals don't do; tests/test_terminal_paste_e2e.py measures it in
        a VTE terminal. Bracketed paste hands each chunk to the program as
        one block. kitty without remote control keeps type-or-paste, and so do
        xterm and urxvt, which don't paste on Ctrl+Shift+V, and windows not
        on the list. Without a usable clipboard the session types the chunk
        and the rest of the recording.
    emacs: `emacsclient --eval` calls into talktype.el, which edits the
        buffer by position. Keys would be commands there (evil normal state,
        minibuffer, isearch). auto picks it for the server's GUI frames and
        for kitty windows running it; emacs picks it whenever a server answers.
        The server is found without config too (emacs_route()). An Emacs
        whose server isn't found gets "none", never keys (#151).
    """
    global route_refused
    route_refused = None
    try:
        return route_for(config.stream_output)
    except XTimeout as error:
        # The window is unknown: keys could be commands in Emacs, Ctrl+V a
        # literal ^V in a terminal. Nothing is written; the history has it.
        log_stream(f"{error}; writing nothing")
        show_status("⚠️ X11", "No answer from X; the text is in the history")
        return "none"
    except EmacsNotWritten as error:
        log_stream(str(error))
        show_status("⚠️ NO EMACS SERVER", error.detail)
        route_refused = error.detail
        return "none"


def route_for(mode: str) -> str:
    """choose_route() for a stream_output mode. XTimeout raises, and
    EmacsNotWritten where only keys or Ctrl+V into an Emacs were left."""
    global emacs_socket_used, emacs_frame
    if control_emacs:
        # The control socket's start chose the server (#274); no window to ask.
        return "emacs"
    if mode in ("type", "paste"):
        check_target()
        return mode
    if mode == "emacs":
        # Whenever a server answers, the first of emacs_candidates() (the
        # route line logs which). Without one, keys would reach a window
        # that may well be Emacs.
        found, socket, tried = emacs_server(lambda pid, socket: True)
        if not found:
            raise emacs_unreached(tried, window=False)
        emacs_socket_used, emacs_frame = socket, None
        return "emacs"
    check_target()
    # auto, and kitty for a window that is no kitty (it would paste): an
    # Emacs gets emacsclient or nothing, never keys (#151).
    if (mode == "auto" or not window_is_kitty(target_window)) and emacs_route():
        return "emacs"
    if window_is_kitty(target_window) and kitty_reachable():
        return "kitty"
    if mode == "kitty":
        return "paste"
    if SYSTEM == "Linux" and PASTE_TERMINALS.intersection(window_classes(target_window)):
        return "terminal-paste"
    return "type-or-paste"


# Writing or decoding slower than this is logged (journalctl), so a stall
# shows which step held the words back.
SLOW_WRITE_S = 0.5
SLOW_DECODE_S = 0.56  # one Nemotron chunk: slower means falling behind speech

# A number at the end of what was said waits for the next word, which may
# continue it ("two hundred" ... "thirty two"); after this much decoded
# audio without words Nemotron writes it while recording, not only after
# the stop (#93, streaming.Pause). The re-transcribing session needs none:
# the last word of its passes is never settled before the stop
# (streaming.stable_prefix), so a held number is never the end of what it
# heard; Emacs shows it in the tail.
NUMBER_PAUSE_S = 1.0


def log_stream(message: str):
    """One diagnostic line about streaming, for journalctl."""
    print(f"[stream] {message}", flush=True)


stream_clock = time.monotonic  # the cloud sessions' timing line (#189); tests replace it


def log_stream_safely(message: str):
    """log_stream, but a closed stdout is no error."""
    try:
        log_stream(message)
    except Exception:
        pass


def stream_write(
    text: str, route: str, kitty_window: tuple | None = None, tail: str | None = None
) -> bool | None:
    """Put words the streaming session has settled on into the window.

    tail, for the emacs route only, replaces the dictation's unsettled
    tail ("" removes it) in the same call; None leaves the tail alone.
    With a tail, the emacs route returns None if only the text arrived.
    The emacs route returns whether Emacs took them, the kitty route True
    if kitty took them (None if they were pasted instead). kitty_window,
    as kitty_window() returns it, pins the kitty route to that window, so
    every chunk of a dictation lands where the first one did; if kitty
    gave no id for it, the chunk is pasted.
    """
    if route == "none":
        return None
    if route == "emacs":
        # No fallback to keys or Ctrl+V: in Emacs they are commands. The
        # text still reaches the history for the recovery key.
        if tail is not None:
            return emacs_tail(text, tail)
        return emacs_call("talktype-append", text)
    if route == "kitty" and kitty_window is not None and kitty_window[2] is None:
        # No window to pin to: state:focused would follow tab switches.
        log_stream("kitty window unknown; pasting instead")
        route = "paste"
    if route == "kitty":
        socket, match = kitty_socket(), "state:focused"
        if kitty_window is not None:
            socket, match = kitty_window[1], f"id:{kitty_window[2]}"
        try:
            # List argv, no shell, and the text follows "--", so kitten takes
            # it as text and never as options.
            # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit
            done = subprocess.run(
                [config.kitten, "@", "--to", socket, "send-text",
                 "--match", match, "--", text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            if done.returncode == 0:
                return True
            log_stream(f"kitty send-text failed (exit {done.returncode}); pasting instead")
        except subprocess.TimeoutExpired:
            log_stream("kitty send-text timed out after 2 s; pasting instead")
        route = "paste"
    if route == "terminal-paste":
        paste_into_terminal(text)
        return
    if route == "type-or-paste":
        route = "type" if text.isascii() else "paste"
    if route == "type" and SYSTEM == "Linux":
        # Keys go to the focus: never activate the window, stop if it moved
        # (#181), after the user let go of every modifier (#194).
        ready_for_keys(focus=False)
        type_text(text)
    else:
        # In paste mode the session restores the clipboard once at the end;
        # an occasional fallback paste restores it itself. No activation:
        # FocusLeft if the user switched away (#181).
        paste_text(
            text, restore_clipboard=config.stream_output != "paste", debounce=False,
            keep_on_failure=False, focus=False,
        )


class ClipboardUnavailable(Exception):
    """pyperclip could not set the clipboard (no xclip, xsel or wl-copy)."""


class FocusLeft(Exception):
    """A window other than target_window has the focus; keys would go there."""


def focus_moved_detail(reason: str = "") -> str:
    """The status when a dictation stopped because the focus moved (#181):
    the text is in the history, and the re-paste key, if bound, pastes it.
    reason, if given, replaces "Focus moved": a modifier held past the
    #194 cap (FocusLeft's text)."""
    cause = reason or "Focus moved"
    key = getattr(config, "recovery_hotkey", None)
    if key and get_hotkey(key):
        return f"{cause}; the text is in the history, {hotkey_label(key)} pastes the rest"
    return f"{cause}; the text is in the history"


# (whole text, rest): after a dictation stopped because the focus moved
# (#181), the re-paste key pastes only the rest, while that text is still
# the history's last entry.
recovery_rest: tuple[str, str] | None = None


def note_unwritten_rest(live, text: str):
    """Remember the part of `text` the session did not write, if it stopped
    because the focus moved; otherwise forget it (the re-paste key pastes
    the whole text). Not knowing what was written means the whole text."""
    global recovery_rest
    recovery_rest = None
    if live is None or not getattr(live, "focus_moved", False):
        return
    rest = streaming.rest_after(getattr(live, "written", ""), text)
    if rest is not None:
        recovery_rest = (text, rest)


def paste_into_terminal(text: str):
    """Paste one streamed chunk into the focused terminal with Ctrl+Shift+V.

    The text goes as it is: no newline is added, so nothing is submitted.
    The session saves the clipboard before the first chunk and restores it
    after the last, so there is no restore or debounce here. Raises
    ClipboardUnavailable if the clipboard can't be set, XTimeout if xclip
    doesn't answer (the writing stops, as for xdotool), and FocusLeft if
    another window has the focus when the keys would go out.
    """
    try:
        clipboard_copy(text)
    except XTimeout:
        raise  # X doesn't answer: typing would not get through either
    except Exception as error:
        raise ClipboardUnavailable from error
    time.sleep(0.05)  # let xclip take the selection
    ready_for_keys(focus=False)  # checked last, just before the keys (#181, #194)
    x_keys(["xdotool", "key", "--clearmodifiers", "--delay", "50", "ctrl+shift+v"])


CLIPBOARD_ROUTES = ("paste", "terminal-paste")


def save_clipboard(route: str):
    """The clipboard to restore after a recording; only the paste routes touch it.

    A restore still waiting from the last paste is taken over (#119): its
    text is the user's clipboard, and it must not land between a chunk's
    copy and its Ctrl+V.
    """
    if route not in CLIPBOARD_ROUTES:
        return None
    return take_clipboard()


stream_language: str | None = None  # detected by the Whisper passes of the current stream


def build_replacer(config) -> replacements.Replacer:
    """The vocabulary's spellings and the replacements, as one list.

    A replacement listed for the same words wins over the vocabulary.
    """
    return replacements.Replacer({**config.spellings, **config.replacements})


def written_form(text: str) -> str:
    """The engine's text as it is written: numbers as digits, then replacements."""
    return replacer.apply(numbers.apply(text))


def text_stream():
    """written_form() for text that arrives in pieces (feed, preview, flush)."""
    return numerals.Chain(numbers.stream(), replacer.stream())


def transcribe_partial(audio: np.ndarray) -> tuple[list[str], list[float] | None]:
    """Quick transcription used while streaming: words, and their start times
    in seconds if the engine reports them (Parakeet and Whisper do)."""
    if config.stream_engine == "parakeet":
        return parakeet.transcribe_words(stream_model, audio)
    global stream_language
    segments, info = whisper_model.transcribe(
        audio.astype(np.float32), language=whisper_language(), beam_size=1, word_timestamps=True,
        hotwords=hotwords,  # no initial_prompt: a pass is typed unchecked (#192)
    )
    if not config.language:
        stream_language = info.language
    words, starts = [], []
    for segment in segments:
        for word in segment.words or []:
            for token in word.word.split():
                words.append(token)
                starts.append(word.start)
    return words, starts


class StreamingSession:
    """Types the words Whisper has settled on while recording continues.

    Every config.stream_interval seconds the recording so far is transcribed
    again, and the words two consecutive transcripts agree on are pasted.
    When recording stops, the final transcript supplies whatever is missing.

    With word start times (Parakeet), audio up to the start of the sentence
    after the last typed sentence end is dropped from later passes. Parakeet's
    cost grows with the audio length, so without this a pass would take 3 s
    after 18 s of speech; with it, passes stay about as long as a sentence.

    On the emacs route (config.stream_tail), the rest of each pass, the
    words not settled yet, is shown as the dictation's tail and rewritten
    on the next pass; other routes never get it.
    """

    def __init__(self):
        global stream_language
        stream_language = None
        self.typed: list[str] = []  # words already pasted, in order
        self._previous: list[str] = []
        self.window: list[str] = []  # typed words still inside the audio window
        self.offset = 0  # samples before the window, already typed
        self._stop = threading.Event()
        self.clipboard = None  # saved once the route is known
        self.route = None  # chosen on the first write, not in the hotkey callback
        self.late = False  # written after the final pass: require_focus() first
        self.emacs_open = False  # talktype-begin succeeded, talktype-end pending
        self.error_beeped = False  # write() played the error beep already
        self.wrote_any = False  # some text reached the window
        self.written = ""  # the text that reached the window, for the re-paste key
        self.focus_moved = False  # stopped because the user switched away (#181)
        self.kitty_window = None  # the kitty route's window: every chunk goes there
        self._replacing = text_stream()
        # Routes that may turn out to be emacs; with stream_output kitty,
        # type or paste no pass shows a tail or chooses the route early.
        self.tails = getattr(config, "stream_tail", False) and config.stream_output in ("auto", "emacs")
        self.tail = ""  # the tail Emacs shows
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        # The interval runs from the start of one pass to the start of the
        # next, so a slow pass does not add a full interval of waiting.
        next_pass = time.monotonic() + config.stream_interval
        while not self._stop.wait(max(0.0, next_pass - time.monotonic())):
            next_pass = time.monotonic() + config.stream_interval
            chunks = list(audio_chunks)
            if not chunks:
                continue
            audio = np.concatenate(chunks).flatten()[self.offset:]
            if len(audio) < SAMPLE_RATE or not has_speech(audio):
                continue
            try:
                current, starts = transcribe_partial(audio)
            except Exception:
                continue
            stable = streaming.stable_prefix(self._previous, current)
            self._previous = current
            # Whisper invents "Thank you." and the like on near-silence; only
            # the first words need the check, later ones follow real speech.
            hallucinated = not self.typed and is_hallucination(" ".join(stable))
            new = [] if hallucinated else streaming.remainder(self.window, stable)
            if new:
                settled = self._replacing.feed(" " + " ".join(new), word_end=True)
                self.typed.extend(new)
                self.window.extend(new)
                if self.route != "none":  # a stopped write's status stays
                    show_status("📝 TYPING", dictated(" ".join(new)))
            else:
                settled = ""
            self._write_pass(settled, current)
            if hallucinated:
                continue
            cut = streaming.sentence_cut(stable)
            if starts and 0 < cut < len(current):
                self.offset += int(starts[cut] * SAMPLE_RATE)
                self.window = stable[cut:]
                self._previous = current[cut:]

    def _write_pass(self, settled: str, current: list[str]):
        """Write a pass's settled text and, on the emacs route, its tail."""
        tail = None
        if self.tails and self.route in (None, "emacs"):
            words = streaming.tail(self.window, current)
            if not self.typed and is_hallucination(" ".join(words)):
                words = []
            text = self._replacing.preview(" " + " ".join(words) if words else "")
            if text != self.tail:
                tail = text
        if settled or tail is not None:
            self.write(settled, tail=tail)

    def stop(self):
        """Stop re-transcribing, after the pass in progress."""
        self._stop.set()
        self._thread.join()

    def type_words(self, words: list[str]):
        """Write words as the engine heard them, with the replacements applied.

        A word that may begin a listed phrase waits for the next words or
        for flush().
        """
        if words:
            self._put(self._replacing.feed(" " + " ".join(words), word_end=True))

    def flush(self):
        """Write the words type_words held back; call once the text is complete."""
        self._put(self._replacing.flush())

    def _put(self, text: str):
        if text:
            self.write(text)

    def write(self, text: str, tail: str | None = None, route: str | None = None):
        """Deliver words by the route chosen on the first write of this recording.

        route, if given, is that choice, made by the caller just before.

        tail replaces the unsettled words Emacs shows after them (None
        leaves them); other routes ignore it. Once re-transcribing has
        stopped, the first write removes the tail along with it.

        An X call without an answer (XTimeout) ends the writing like the
        focus leaving the terminal: a chunk may be half typed, and the
        window is not known. The history keeps the text.
        """
        try:
            StreamingSession._write(self, text, tail, route)
        except FocusLeft as error:
            # The user switched away: never take the focus back (#181).
            log_stream("focus moved to another window; stopped writing")
            self.route = "none"
            self.focus_moved = True
            show_status("⚠️ FOCUS", focus_moved_detail(str(error)))
        except XTimeout as error:
            log_stream(f"{error}; stopped writing")
            self.route = "none"
            show_status("⚠️ X11", "No answer from X; the text is in the history")

    def _write(self, text: str, tail: str | None, route: str | None):
        # After the final pass: back to the recording's window, once, and
        # only if something is written (#92).
        late = bool(text) and getattr(self, "late", False)
        after_route = False
        if late:
            self.late = False
            if self.route is not None:
                require_focus(self)
            elif config.stream_output == "auto" and window_is_kitty(target_window):
                # Before choosing: auto tells Emacs from a shell in kitty by
                # kitty's focused pane.
                require_focus(self, pinning=True)
            else:
                # The route doesn't depend on the focus; Emacs and "none"
                # need none, the others get it before writing or pinning.
                after_route = True
        if self.route is None:
            started = time.monotonic()
            self.route = route or choose_route()
            if after_route:
                require_focus(self, pinning=True)
            self.clipboard = save_clipboard(self.route)
            note = ""
            if self.route == "emacs":
                try:
                    self.emacs_open = emacs_begin()
                except EmacsNotWritten as error:
                    self.emacs_open = False
                    log_stream(str(error))
                    show_status("⚠️ EMACS", error.detail)
                if not self.emacs_open:
                    # Emacs refused (read-only buffer, minibuffer, isearch) or
                    # talktype.el is not loaded; typing keys there would run
                    # commands, so this recording writes nothing.
                    self.route = "none"
                    note = " (Emacs refused talktype-begin)"
                    beep_error()
                    self.error_beeped = True
            elif self.route == "kitty":
                self.kitty_window = kitty_window()
                if self.kitty_window[2] is None:
                    # Nothing to pin to; paste into this terminal for the
                    # whole recording, the clipboard restored once at the end.
                    self.route = "terminal-paste"
                    self.clipboard = save_clipboard(self.route)
                    note = " (no kitty window id)"
            took = time.monotonic() - started
            log_stream(f"route {route_label(self.route)}{note} for {window_label(target_window)}, chosen in {took:.2f} s")
        if self.route != "emacs":
            tail = None
        elif tail is None and getattr(self, "tail", "") and self._stop.is_set():
            tail = ""
        if not text and tail is None:
            return
        started = time.monotonic()
        try:
            if tail is None:
                written = stream_write(text, self.route, getattr(self, "kitty_window", None))
            else:
                written = stream_write(text, self.route, tail=tail)
        except ClipboardUnavailable:
            # Keystrokes as before, for this chunk and the rest of the recording.
            log_stream("clipboard unavailable; typing instead")
            self.route = "type"
            written = stream_write(text, self.route, getattr(self, "kitty_window", None))
        except FocusLeft as error:
            # Like Emacs stopping: nothing more is written for this recording,
            # and the window is never activated again (#181).
            log_stream("focus moved to another window; stopped writing")
            self.route = "none"
            self.focus_moved = True
            show_status("⚠️ FOCUS", focus_moved_detail(str(error)))
            return
        took = time.monotonic() - started
        if took > SLOW_WRITE_S:
            chars = len(text) + len(tail or "")
            log_stream(f"slow write: {took:.2f} s for {chars} chars by {self.route}")
        if tail is not None and written is True:
            self.tail = tail  # else the next pass sends it again
        if not text:
            return
        if written is False:
            # Emacs stopped taking words (server gone, buffer killed or made
            # read-only). Later words would leave a gap, so none follow.
            self.route = "none"
            show_status("⚠️ EMACS", "Stopped writing; the text is in the history")
            beep_error()
            self.error_beeped = True
        elif self.route != "none":
            self.wrote_any = True
            if getattr(self, "_times", None) is not None:  # only the cloud sessions time it (#189)
                self._mark("first written")
            self.written = getattr(self, "written", "") + text
            route = self.route
            if route == "kitty" and written is not True:
                route = "paste"  # kitty didn't answer; stream_write pasted
            last_dictation.wrote(route, text, getattr(self, "kitty_window", None))

    def end(self, attempts: int = 3):
        """Close the Emacs dictation region, if this recording opened one.

        A server that stays away keeps the region open; the next
        talktype-begin closes it.
        """
        if not self.emacs_open:
            return
        for attempt in range(attempts):
            if attempt:
                time.sleep(EMACS_END_RETRY_S)
            if emacs_call("talktype-end"):
                self.emacs_open = False
                return
        show_status("⚠️ EMACS", "Could not close the dictation region")

    def restore_clipboard(self):
        """Put back the clipboard from before the recording.

        After CLIPBOARD_RESTORE_S, so the last paste reads the clipboard
        first; a paste or recording within that time takes it over. It
        writes in any case, as before #119: the session doesn't know which
        chunk is on the clipboard (a fallback paste restores its own), and
        reading the clipboard here would be one more X call per recording.
        """
        schedule_restore(self.clipboard, CLIPBOARD_RESTORE_S)


class NemotronSession:
    """Types Nemotron's words as each chunk (560 ms) is decoded.

    The model keeps its state from chunk to chunk, so every chunk is decoded
    once and its words are final: no re-transcription and no agreement step.
    Pasting (about 0.4 s with focus and xdotool) runs in a thread of its own,
    so decoding keeps pace with speech while earlier words are being pasted.
    """

    def __init__(self):
        # Created in _run: setting up the stream decodes a lead-in chunk of
        # silence (~0.5 s), and __init__ runs in the hotkey callback, where it
        # would delay the start beep and block the keyboard listener.
        self._stream = None
        self.raw = ""  # everything decoded in this recording
        self.text = ""  # the same with the replacements, as written
        self._replacing = text_stream()
        self._pause = streaming.Pause(NUMBER_PAUSE_S)  # decoded audio without words
        self._fed = 0  # entries of audio_chunks already fed to the model
        # Loud audio without words, and the delays to the first sound and
        # word (#124): seconds and levels in the log, no audio, no text.
        self._watch = autostop.DecodeWatch(now=stream_clock())
        self._stop = threading.Event()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self.clipboard = None  # saved once the route is known
        self.route = None  # chosen on the first write, not in the hotkey callback
        self.late = False  # written after the final pass: require_focus() first
        self.emacs_open = False  # talktype-begin succeeded, talktype-end pending
        self.error_beeped = False  # write() played the error beep already
        self.wrote_any = False  # some text reached the window
        self.written = ""  # the text that reached the window, for the re-paste key
        self.focus_moved = False  # stopped because the user switched away (#181)
        self.kitty_window = None  # the kitty route's window: every chunk goes there
        self._paster = threading.Thread(target=self._paste_loop, daemon=True)
        self._paster.start()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        # Audio keeps collecting in audio_chunks meanwhile; nothing is lost.
        self._stream = nemotron.Stream(nemotron_engine, config.language)
        while not self._stop.wait(0.05):
            self._feed_new()

    def _feed_new(self):
        chunks = audio_chunks[self._fed:]
        self._fed += len(chunks)
        if chunks:
            audio = np.concatenate(chunks).flatten()
            arrived = stream_clock()  # before decoding, which may take a while
            started = time.monotonic()
            buffered = getattr(self._stream, "buffered", 0)
            text = self._stream.feed(audio)
            for line in self._watch.feed(audio, bool(text.strip()), arrived):
                log_stream_safely(line)
            took = time.monotonic() - started
            seconds = len(audio) / SAMPLE_RATE
            if took > max(SLOW_DECODE_S, seconds):
                # Decoding slower than real time: the words fall behind speech.
                log_stream(f"slow decode: {took:.2f} s for {seconds:.2f} s of audio")
            # Measured in decoded audio, not wall-clock time: a slow decode
            # neither makes a pause nor hides one, and audio the model still
            # buffers (it decodes whole chunks) may hold the next words.
            decoded = len(audio) + buffered - getattr(self._stream, "buffered", 0)
            quiet = self._pause.heard(decoded / SAMPLE_RATE, words=bool(text.strip()))
            self._emit(text)
            if quiet and self._replacing.holds_number:
                # A pause after a number: it is likely complete (#93).
                self._put(self._replacing.release())

    def _emit(self, text: str):
        if not text:
            return
        if not self.raw:
            text = " " + text.lstrip()  # space to separate from previous
        self.raw += text
        # A chunk can end inside a word or phrase; its end waits for the next.
        self._put(self._replacing.feed(text))

    def _put(self, text: str):
        if text:
            self.text += text
            self._queue.put(text)

    def _paste_loop(self):
        done = False
        while not done:
            parts = [self._queue.get()]
            # Paste everything that queued up while the last paste ran.
            while not self._queue.empty():
                parts.append(self._queue.get())
            if None in parts:
                done = True
                parts = parts[:parts.index(None)]
            if parts:
                text = "".join(parts)
                self.write(text)
                # A failed stream's status stays, and so does a stopped write's.
                if not getattr(self, "failure", None) and self.route != "none":
                    show_status("📝 TYPING", dictated(text.strip()))

    def finish(self) -> str:
        """Recording stopped: decode and paste the rest; return all text."""
        started = time.monotonic()
        self._stop.set()
        self._thread.join()
        self._feed_new()
        rest = self._stream.flush()
        for line in self._watch.finish(stream_clock(), bool(rest.strip())):
            log_stream_safely(line)
        self._emit(rest)
        self._put(self._replacing.flush())
        self._queue.put(None)
        self._paster.join()
        took = time.monotonic() - started
        if took > SLOW_WRITE_S:
            # The words after the release: last chunk, flush and their writes.
            log_stream(f"slow finish: {took:.2f} s after the release")
        return self.text.strip()

    # Same clipboard handling as the re-transcribing session.
    restore_clipboard = StreamingSession.restore_clipboard
    write = StreamingSession.write
    end = StreamingSession.end


# After the stop, sending the rest and the last turn's transcript may take
# this long; then what arrived is written and the recording is kept for
# the retry key.
REALTIME_FINISH_S = 15.0
REALTIME_SEND_S = 0.05  # how often new audio goes out


class RealtimeSession:
    """Types what OpenAI's Realtime API transcribes while you speak (#126).

    The recording goes out as it comes in (24 kHz PCM16 over a WebSocket,
    from the session's own thread); the server cuts it into turns at
    pauses and sends each turn's words, which are written as they arrive,
    in the order spoken (realtime.Transcript). After the stop, the last
    turn is committed and its words awaited. If the connection fails, the
    session stops sending, keeps what it wrote, and transcribe_and_paste
    keeps the recording for the retry key.
    """

    ENGINE = "openai-realtime"
    RATE = realtime.RATE  # the API's sample rate
    # Where the session waits for the server's answer before sending audio:
    # None, "ready" (_ready, before the setup) or "setup" (_setup).
    SETUP_ANSWER: str | None = None

    def __init__(self):
        # Where the time goes (#189): seconds after the record key per step.
        self._t0 = stream_clock()
        self._times: dict[str, float] = {}
        self._backlog = 0.0  # audio recorded while connecting, sent at once
        self.raw = ""  # everything transcribed in this recording
        self.text = ""  # the same with the replacements, as written
        self.failure: str | None = None  # why the stream stopped, if it did
        self.quota = False  # the stream failed because the credit is used up (#153)
        self.credit_why = ""  # the provider's message for the status, key scrubbed (#238)
        self.credit_detail = ""  # the `❌ CREDIT` status detail under credit_fallback: error
        self._replacing = text_stream()
        self._transcript = self._new_transcript()
        self._resampler = realtime.Resampler(SAMPLE_RATE, self.RATE)
        self._fed = 0  # entries of audio_chunks already sent
        self.seconds_sent = 0.0  # audio sent, for the usage file (#138)
        self._conn = None
        self._closing = False  # finish() closes the socket: no failure then
        self._ended = False  # finish() wrote the last words: the receiver stops
        self._changed = threading.Condition()  # the transcript or failure changed
        self._stop = threading.Event()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self.clipboard = None  # saved once the route is known
        self.route = None  # chosen on the first write, not in the hotkey callback
        self.late = False  # written after the final pass: require_focus() first
        self.emacs_open = False  # talktype-begin succeeded, talktype-end pending
        self.error_beeped = False  # write() or a failure played the error beep already
        self.wrote_any = False  # some text reached the window
        self.kitty_window = None  # the kitty route's window: every chunk goes there
        self._receiver = None
        self._paster = threading.Thread(target=self._paste_loop, daemon=True)
        self._paster.start()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        # Reading the key (a command may wait for a passphrase) and
        # connecting take a while; audio keeps collecting in audio_chunks.
        url = self._url()
        try:
            if not api_key:
                raise realtime.RealtimeError("no API key (transcription.api_key_env or api_key_command)")
            if not safe_for_key(url):
                raise realtime.RealtimeError(f"refusing to send the API key to {redacted(url)}; use wss")
            try:
                key = api_key.get()
            except apikey.ApiKeyError as e:
                raise realtime.RealtimeError(f"API key: {e}") from None
            self._mark("key")
            if self._closing:  # finish() gave up while the key was read
                return
            conn = self._connect(url, key)
            self._mark("connected")
            with self._changed:
                if self._closing:  # finish() gave up waiting for the key or the connection
                    conn.close()
                    return
                self._conn = conn
            self._ready(conn)
            if self.SETUP_ANSWER == "ready":
                self._mark("setup answered")
            setup = self._setup()
            if self.SETUP_ANSWER == "setup":
                self._mark("setup answered")
            if setup is not None:
                conn.send(setup)
            self._receiver = threading.Thread(target=self._receive, daemon=True)
            self._receiver.start()
            while not self._stop.wait(REALTIME_SEND_S) and self.failure is None:
                self._send_new()
            if self.failure is None:
                # Stopped: the rest of the recording, then the last commit,
                # unless the stream failed meanwhile.
                self._send_new()
                with self._changed:
                    if self.failure is not None:
                        return
                    self._transcript.committing()
                conn.send(self._last())
                self._last_sent()
        except realtime.RealtimeError as e:
            if e.refused:
                api_key.forget()  # read it again next time
            self.quota = self.quota or e.quota
            self._fail(str(e))
        except Exception as e:  # a bug must not leave finish() waiting
            self._fail(f"unexpected {type(e).__name__}")

    # What differs between the APIs; MistralRealtimeSession overrides it.
    def _url(self) -> str:
        return config.realtime_url

    def _new_transcript(self):
        return realtime.Transcript()

    def billed_seconds(self) -> float:
        """The seconds the usage file counts: the audio sent, unless an
        engine's server reports what it bills (AssemblyAI's session time)."""
        return self.seconds_sent

    def _connect(self, url: str, key: str):
        return realtime.connect(url, key)

    def _setup(self) -> dict | None:
        """The first event: the session's set-up (None: nothing to send)."""
        return realtime.session_update(config.realtime_model, config.language, self._prompt())

    def _appends(self, pcm: bytes) -> list[dict | bytes]:
        """The messages that send the audio (PCM16 at RATE)."""
        return [realtime.append(pcm)]

    def _last(self) -> dict:
        """The event after the last audio, whose answer finish() waits for."""
        return realtime.commit()

    def _last_sent(self):
        """The last event has been sent (in the sending thread)."""

    def _ready(self, conn):
        """Wait, if the API wants it, until the session may be set up."""

    def _closed_complete(self) -> bool:
        """The server closed the connection cleanly: whether everything
        arrived (under self._changed)."""
        return self._transcript.done()

    def _sent(self, seconds: float):
        """`seconds` more audio went out (in the sending thread)."""

    def _heard(self, text: str):
        """A piece of text arrived (under self._changed)."""

    def _prompt(self) -> str | None:
        """The vocabulary as the model's prompt, with text.api_vocabulary, then
        text.prompt (#192); realtime.session_update drops it for
        gpt-realtime-whisper."""
        return apiprompt.fields(
            config.realtime_url, api_vocabulary_terms(), api_prompt()
        )[0].get("prompt")

    def _send_new(self):
        chunks = audio_chunks[self._fed:]
        self._fed += len(chunks)
        if chunks:
            audio = self._resampler.feed(np.concatenate(chunks).flatten())
            if len(audio):
                events = self._appends(realtime.pcm16(audio))
                for event in events:
                    if self.failure is not None:  # the rest of a backlog stays here
                        return
                    self._conn.send(event)
                    # Counted per message: what went out before a failure
                    # was heard, and is billed (#138).
                    if isinstance(event, bytes):  # PCM16: the message's own length
                        self.seconds_sent += len(event) / 2 / self.RATE
                    else:
                        self.seconds_sent += len(audio) / self.RATE / len(events)
                if "first audio sent" not in self._times:
                    self._backlog = len(audio) / self.RATE
                    self._mark("first audio sent")
                self._sent(len(audio) / self.RATE)

    def _receive(self):
        while True:
            try:
                event = self._conn.recv()
            except realtime.RealtimeError as e:
                # A close after everything arrived loses nothing.
                with self._changed:
                    if not (self._closing or self._transcript.done()):
                        self._fail(str(e))
                return
            if event is None:
                with self._changed:
                    if not (self._closing or self._closed_complete()):
                        self._fail("the server closed the connection")
                return
            try:
                self._handle(event)
            except Exception as e:  # malformed event: fail now, not after the deadline
                self._fail(f"unexpected {type(e).__name__} in a server event")
                return

    def _handle(self, event: dict):
        with self._changed:
            if self._ended:  # finish() wrote the rest already
                return
            for text, turn_ends in self._transcript.feed(event):
                if text.strip():
                    self._mark("first text")
                    self._times["last text"] = stream_clock() - self._t0
                self._heard(text)
                self._emit(text)
                if turn_ends and self._replacing.holds_number:
                    # A turn ends at a pause in speech: a number before
                    # it is likely complete (#93). In the order spoken,
                    # so a later turn completing first releases nothing.
                    self._put(self._replacing.release())
            if getattr(self._transcript, "interim", ""):
                self._mark("first text")  # an interim result counts too
            if self._transcript.error:
                self._fail(self._transcript.error)
            self._changed.notify_all()

    def _mark(self, step: str):
        """When `step` first happened, for the timing line (#189)."""
        self._times.setdefault(step, stream_clock() - self._t0)

    def _timing_line(self) -> str:
        """Where the time went, in ms after the record key (#189): steps
        and amounts only, never text, the key or the URL."""
        times = self._times

        def ms(step: str) -> str:
            return f"{1000 * times[step]:.0f} ms" if step in times else "–"

        sent = ms("first audio sent")
        if "first audio sent" in times:
            sent += f" (backlog {self._backlog:.1f} s)"
        parts = [
            f"key {ms('key')}",
            f"connected {ms('connected')}",
            f"setup answered {ms('setup answered')}",
            f"first audio sent {sent}",
            f"first text {ms('first text')}",
            f"first written {ms('first written')}",
            f"stop {ms('stop')}",
            f"last text {ms('last text')}",
            f"answered {ms('answered')}",
        ]
        line = f"timing {self.ENGINE}: " + ", ".join(parts)
        if "connected" not in times:
            line += ", failed before connecting" if self.failure is not None else ", stopped before connecting"
        elif self.failure is not None:
            line += ", failed"
        return line

    def _fail(self, reason: str):
        """Stop streaming: the words written stay, the rest goes to the retry key."""
        with self._changed:
            if self.failure is not None:
                return
            self.failure = reason
            self._changed.notify_all()
        log_stream_safely(f"{self.ENGINE} failed: {reason}")  # the beep must still come
        self.quota = self.quota or bool(getattr(self._transcript, "quota", False))
        if self.quota:
            # The provider's own words, scrubbed of the key (also this
            # session's own, of any form) before they reach a status (#238).
            self.credit_why = credit.reason(reason, getattr(self, "_secret", ""), *credit_secrets())
        mode = credit_mode()
        if self.quota and mode == "local":
            # A used-up credit is no error (#153): a local engine takes over
            # after the stop, so no error beep; the status says so.
            local = credit.local_engine(engines.installed("nemotron"))
            show_status("⚠️ CREDIT", credit.status_detail(self.ENGINE, local, self.credit_why))
            return
        if self.quota and mode == "error":
            # A clear error (#238): no switch, the recording kept, and the
            # next dictation with this engine refused at its start.
            self.credit_detail = credit.error_detail(self.ENGINE, self.credit_why)
            block_credit(self.credit_detail, engine=self.ENGINE)
            beep_error()
            self.error_beeped = True
            show_status("❌ CREDIT", self.credit_detail)
            return
        beep_error()
        self.error_beeped = True
        detail = "Kept for the retry key" if self._stop.is_set() else "Recording goes on, for the retry key"
        show_status("⚠️ STREAM FAILED", detail)

    def finish(self) -> str:
        """Recording stopped: send the rest, wait for its words; return all text.

        Everything after the stop, the sending included, shares one deadline:
        a stalled network ends in a failure, not in a TalkType that stays busy.
        The timing line (#189) is logged however it ends, an exception too.
        """
        self._mark("stop")
        try:
            return self._finish()
        finally:
            log_stream_safely(self._timing_line())  # never fails the dictation

    def _finish(self) -> str:
        started = time.monotonic()
        deadline = started + REALTIME_FINISH_S
        self._stop.set()
        # Words from now on go to the recording's window, also if the focus
        # moved since the stop (#92).
        self.late = True
        self._thread.join(REALTIME_FINISH_S)  # it sends the rest and the last commit
        if self._thread.is_alive():
            self._fail(f"sending did not finish within {REALTIME_FINISH_S:g} s after the stop")
        elif self.failure is None and self._conn is not None:
            transcript = self._transcript
            with self._changed:
                self._changed.wait_for(
                    lambda: self.failure is not None or transcript.done(),
                    deadline - time.monotonic(),
                )
            if self.failure is None and not transcript.done():
                self._fail(f"no transcript within {REALTIME_FINISH_S:g} s after the stop")
            elif self.failure is None:
                self._mark("answered")
        with self._changed:
            self._closing = True
            conn = self._conn
        if conn is not None:
            # After a failure the network may be stalled: no closing handshake.
            conn.abort() if self.failure else conn.close()
        if self._receiver is not None:
            self._receiver.join(5)
        with self._changed:
            self._ended = True  # a receiver still running writes nothing more
            # After a failure or a timeout: the words known of open turns.
            self._emit(self._transcript.flush())
            self._put(self._replacing.flush())
        self._queue.put(None)
        self._paster.join()
        took = time.monotonic() - started
        if took > SLOW_WRITE_S:
            log_stream(f"slow finish: {took:.2f} s after the release")
        return self.text.strip()

    _emit = NemotronSession._emit
    _put = NemotronSession._put
    _paste_loop = NemotronSession._paste_loop
    restore_clipboard = StreamingSession.restore_clipboard
    write = StreamingSession.write
    end = StreamingSession.end


MISTRAL_SESSION_S = 10.0  # from the connection to session.created


class MistralRealtimeSession(RealtimeSession):
    """Types what Mistral's Voxtral Realtime transcribes while you speak (#132).

    RealtimeSession (threads, key, failures, the deadline after the stop)
    with Mistral's protocol: 16 kHz PCM16 as recorded, text deltas word by
    word that are never corrected, and input_audio.end at the stop,
    answered by transcription.done. There are no turns, so a held number
    is released after NUMBER_PAUSE_S of audio sent without words, as
    Nemotron does (#93): the words lag the audio sent by about the
    streaming delay either way, so that much audio sent since the last
    words is that much the model heard none in.
    """

    ENGINE = "mistral-realtime"
    SETUP_ANSWER = "ready"  # session.created
    RATE = mistral_realtime.RATE

    def __init__(self):
        self._pause = streaming.Pause(NUMBER_PAUSE_S)  # audio sent without words
        self._sent_at = 0.0  # when audio last went out, or the session was set up
        super().__init__()

    def _url(self) -> str:
        return mistral_realtime.url(config.mistral_realtime_url, config.mistral_realtime_model)

    def _new_transcript(self):
        return mistral_realtime.Transcript()

    def _ready(self, conn):
        """Wait for session.created: Mistral wants nothing sent before it.

        A server that doesn't send it within MISTRAL_SESSION_S fails the
        stream, while the recording goes on, as a lost connection does.
        """
        deadline = time.monotonic() + MISTRAL_SESSION_S  # for all events together
        while True:
            if time.monotonic() >= deadline:  # also with events still buffered
                raise realtime.RealtimeError(
                    f"no session from the server within {MISTRAL_SESSION_S:g} s"
                )
            try:
                event = conn.recv(timeout=max(0.0, deadline - time.monotonic()))
            except realtime.RealtimeError as e:
                if not e.timeout:
                    raise  # the connection, not the wait
                raise realtime.RealtimeError(
                    f"no session from the server within {MISTRAL_SESSION_S:g} s"
                ) from None
            if event is None:
                raise realtime.RealtimeError("the server closed the connection")
            if event.get("type") == "session.created":
                return
            self._handle(event)  # an error, say; text is written as usual
            if self.failure is not None:
                raise realtime.RealtimeError(self.failure)

    def _setup(self) -> dict:
        self._sent_at = time.monotonic()
        return mistral_realtime.session_update(
            config.mistral_realtime_delay_ms, config.language, self._prompt()
        )

    def _appends(self, pcm: bytes) -> list[dict]:
        return mistral_realtime.append(pcm)

    def _last(self) -> dict:
        return mistral_realtime.end()

    def _prompt(self) -> list[str]:
        """The vocabulary as context_bias, with text.api_vocabulary."""
        return api_vocabulary_terms()[: apiprompt.CONTEXT_BIAS_TERMS]

    def _heard(self, text: str):
        if text.strip():
            self._pause.heard(0.0, words=True)
            self._sent_at = time.monotonic()  # the pause starts now

    def _sent(self, seconds: float):
        # Audio recorded while connecting goes out at once, faster than the
        # model hears it: it counts only as long as sending took, and only
        # since the last words (_heard, under the same lock).
        with self._changed:
            now = time.monotonic()
            seconds, self._sent_at = min(seconds, now - self._sent_at), now
            if self._ended or not self._pause.heard(seconds, words=False):
                return
            if self._replacing.holds_number:
                # A pause after a number: it is likely complete (#93).
                self._put(self._replacing.release())


class _Update:
    """What one Deepgram message changes on screen, as it goes through the
    paste queue: the text to write and the Emacs tail (None: unchanged).
    One item, so the paste thread never writes the text without the tail
    that replaces the interim result it settles."""

    def __init__(self, text: str, tail: str | None, decide: bool = False):
        self.text, self.tail = text, tail
        self.decide = decide  # the paste thread decides the route first (type_interim)


class DeepgramRealtimeSession(RealtimeSession):
    """Types what Deepgram transcribes while you speak (#135).

    RealtimeSession (threads, key, failures, the deadline after the stop)
    with Deepgram's protocol: the settings in the URL's query, the key as
    `Authorization: Token`, 16 kHz PCM16 as binary messages, and
    CloseStream at the stop, answered by Metadata. Only final results are
    typed, so nothing typed is revised; UtteranceEnd (a second without
    words, as NUMBER_PAUSE_S) ends a turn and releases a held number. On
    the emacs route (config.stream_tail) the latest interim result shows as
    the dictation's tail, as StreamingSession shows its unsettled words.

    With `transcription.type_interim` (#186; Gemini's since #175) other
    routes get the interim words two results agree on, typed ahead of their
    final: the route for that is decided once, by the paste thread, at the
    first interim result (`_decide_typing`, `_typing_decision`).
    """

    ENGINE = "deepgram-realtime"
    _typing_asked = False  # the route for typing interim words was asked for
    RATE = deepgram.RATE

    def __init__(self):
        # As StreamingSession: only routes that may turn out to be emacs.
        self.tails = getattr(config, "stream_tail", False) and config.stream_output in ("auto", "emacs")
        self.tail = ""  # the tail Emacs shows (write() keeps it)
        self._queued_tail = ""  # the last tail queued for the paste thread
        self._pending: list[str] | None = None  # _handle collects its text here
        self._hint = None  # the route the paste thread chose before the first write
        super().__init__()

    def _url(self) -> str:
        return deepgram.stream_url(
            config.deepgram_realtime_url,
            config.deepgram_realtime_model,
            config.language,
            self._prompt(),
            verbatim(),
        )

    def _connect(self, url: str, key: str):
        return realtime.connect(url, key, scheme="Token")

    def _new_transcript(self):
        return deepgram.Transcript(log=log_stream)

    def _setup(self) -> None:
        return None  # the URL carries the settings

    def _appends(self, pcm: bytes) -> list[bytes]:
        return deepgram.media(pcm)

    def _last(self) -> dict:
        return deepgram.close_stream()

    def _prompt(self) -> list[str]:
        """The vocabulary as keyterm, with text.api_vocabulary."""
        return deepgram.keyterms_that_fit(api_vocabulary_terms())

    def _put(self, text: str):
        if text:
            self.text += text
            if self._pending is not None:  # in _handle: queued with its tail
                self._pending.append(text)
            else:
                self._queue.put(text)

    def _handle(self, event: dict):
        # Under the lock (reentrant) as a whole: the text and the tail it
        # brings are queued as one item.
        with self._changed:
            self._decide_typing(event)
            self._pending = []
            try:
                super()._handle(event)
            finally:
                text, self._pending = "".join(self._pending), None
                tail = self._next_tail()
                if text or tail is not None:
                    self._queue.put(_Update(text, tail))

    def _decide(self) -> str:
        """The route, decided once: the session's if a write chose it, else
        one `choose_route()` call, kept for the first write. Only the paste
        thread calls it, never under the lock."""
        if self.route is not None:
            return self.route
        if self._hint is None:
            self._hint = choose_route()
        return self._hint

    def _typing_option(self) -> bool:
        """`transcription.type_interim` (#186)."""
        return getattr(config, "type_interim", None) is True

    def _is_interim(self, event: dict) -> bool:
        """Whether the event is an interim result (Deepgram: not is_final)."""
        return event.get("type") == "Results" and not event.get("is_final")

    def _decide_typing(self, event: dict):
        """With `type_interim`, the first interim result decides whether
        interim words are typed: not in Emacs (it keeps the tail) and not
        where nothing is written. Under the lock only a route a write
        already chose is read; otherwise the paste thread decides
        (`_typing_decision`, `_decide()`: outside the lock, off the receiver
        thread) and interim words are typed from then on. The route decided
        is the one the first write takes (`write`), as for a tail-only
        update, which pins no kitty window before the focus check."""
        if self._typing_asked or not self._typing_option() or not self._is_interim(event):
            return
        self._typing_asked = True
        if self.route is not None:
            self._hint = self.route
            self._transcript.type_interim = self.route not in ("emacs", "none")
        else:
            self._queue.put(_Update("", None, decide=True))

    def _typing_decision(self):
        """The paste thread was asked to decide the route (`_decide_typing`)."""
        route = self._decide()  # the paste thread, no lock held
        with self._changed:
            self._transcript.type_interim = route not in ("emacs", "none")
            if self._ended or self.failure is not None:
                return
            # The words heard while deciding, typed now, not at the next
            # interim (#179); queued for this thread's next round.
            for text, _ in self._transcript.catch_up():
                self._heard(text)
                self._emit(text)
            self._changed.notify_all()

    def write(self, text: str, tail: str | None = None, route: str | None = None):
        if route is None and self.route is None and (self._typing_asked or self._hint == "emacs"):
            # The one decision, never a second choose_route(). Without typing
            # a tail-only update's non-Emacs hint is not taken: that route is
            # chosen at the first write, after the focus check (#92, #181).
            route = self._hint
        super().write(text, tail=tail, route=route)

    @property
    def uncertain_end(self) -> bool:
        """A final contradicted typed interim words, or (ElevenLabs, Gemini)
        a wait ended the stream: transcribe_and_paste keeps the recording
        for the retry key."""
        return self._transcript.uncertain

    def _next_tail(self) -> str | None:
        """The tail to show now, None if it is unchanged or not shown."""
        if not self.tails or self._ended or self.failure is not None:
            return None
        if self.route not in (None, "emacs"):
            return None
        interim = self._transcript.interim
        # Held words (a number, a phrase) first, then the interim result.
        shown = self._replacing.preview(" " + interim if interim else "")
        if shown == self._queued_tail:
            return None
        self._queued_tail = shown
        return shown

    def _fail(self, reason: str):
        super()._fail(reason)
        with self._changed:
            # No more results: an interim result on screen will not be settled.
            if self.tails and self._queued_tail and not self._ended:
                self._queued_tail = ""
                self._queue.put(_Update("", ""))

    def _paste_loop(self):
        """NemotronSession's, with tails: what queued up goes in one write,
        with the last tail queued. Text after it (finish()'s last words)
        leaves the tail to write(), which removes it after the stop."""
        done = False
        while not done:
            parts = [self._queue.get()]
            while not self._queue.empty():
                parts.append(self._queue.get())
            if None in parts:
                done = True
                parts = parts[:parts.index(None)]
            text, tail, after = "", None, False
            if any(isinstance(part, _Update) and part.decide for part in parts):
                self._typing_decision()
            for part in parts:
                if isinstance(part, _Update):
                    text += part.text
                    if part.tail is not None:
                        tail, after = part.tail, False
                    elif part.text:
                        after = True
                else:
                    text += part
                    after = True
            if after and self._ended:
                tail = None
            route = None
            if not text and tail is not None and self.route is None:
                # Only Emacs shows a tail. Another route waits for text, so
                # a kitty window is pinned (and a clipboard saved) only then,
                # after the focus check a write after the stop does (#92, #181). The
                # route asked here is the one write() takes: the focus may
                # move between two calls.
                route = self._decide()
                if route == "none":
                    # Kept for the recording, as a text-first write keeps it:
                    # X may answer by the next result, but the window it
                    # couldn't name then is no safer to write to (#117).
                    self.route = "none"
                if route != "emacs":
                    self.tails = False
                    route = tail = None
            if text or tail is not None:
                self.write(text, tail=tail, route=route)
                # A failed stream's status stays, and so does a stopped write's.
                if text and not self.failure and self.route != "none":
                    show_status("📝 TYPING", dictated(text.strip()))


# After the stop, a committed transcript may answer a VAD commit that
# crossed the last one: what came after it follows within this time.
ELEVENLABS_FINAL_GRACE_S = 0.5


class ElevenLabsRealtimeSession(DeepgramRealtimeSession):
    """Types what ElevenLabs Scribe Realtime transcribes while you speak (#134).

    DeepgramRealtimeSession (the interim text as the Emacs tail) with
    ElevenLabs' protocol: the settings in the URL's query, the key as
    `xi-api-key`, 16 kHz PCM16 base64 in JSON, the server's VAD committing
    a segment after a second without speech, and a last commit at the
    stop, answered by a committed transcript. Committed transcripts are
    typed, each ending a turn (a held number is released); the latest
    partial one is the tail. A non-empty committed transcript after the
    stop may be a crossed VAD commit's, so finish() waits
    ELEVENLABS_FINAL_GRACE_S for more (elevenlabs.Transcript).
    """

    ENGINE = "elevenlabs-realtime"
    RATE = elevenlabs.RATE

    def _url(self) -> str:
        return elevenlabs.stream_url(
            config.elevenlabs_realtime_url,
            config.elevenlabs_realtime_model,
            config.language,
            self._prompt(),
            verbatim(),
        )

    def _connect(self, url: str, key: str):
        return realtime.connect(url, key, header="xi-api-key")

    def _new_transcript(self):
        return elevenlabs.Transcript(grace=ELEVENLABS_FINAL_GRACE_S, now=time.monotonic, log=log_stream)

    def _is_interim(self, event: dict) -> bool:
        return event.get("message_type") == "partial_transcript"

    def _appends(self, pcm: bytes) -> list[dict]:
        return elevenlabs.chunks(pcm)

    def _last(self) -> dict:
        return elevenlabs.commit()

    def _prompt(self) -> list[str]:
        """The vocabulary as keyterms, with text.api_vocabulary."""
        return elevenlabs.keyterms_that_fit(api_vocabulary_terms())

    def _handle(self, event: dict):
        with self._changed:
            super()._handle(event)
            transcript = self._transcript
            if transcript.refused:
                api_key.forget()  # auth_error: read the key again next time
            if transcript.final_commit == "settling" and event.get("message_type") == "committed_transcript":
                # finish() waits on the condition: wake it once the grace is over.
                timer = threading.Timer(transcript.grace, self._wake)
                timer.daemon = True
                timer.start()

    def _wake(self):
        with self._changed:
            self._changed.notify_all()

    def _closed_complete(self) -> bool:
        # Closed cleanly while the last words settle: nothing more can come.
        if self._transcript.final_commit == "settling":
            self._transcript.final_commit = "answered"
            self._changed.notify_all()
        return self._transcript.done()


class SonioxRealtimeSession(DeepgramRealtimeSession):
    """Types what Soniox transcribes while you speak (#200).

    DeepgramRealtimeSession (the provisional tokens as the Emacs tail,
    typed ahead with type_interim) with Soniox's protocol: the key with the
    connection as `Authorization: Bearer` (never in a message), a start
    request first (model, raw 16 kHz PCM16, language hint, the vocabulary
    as context terms), the audio as binary frames, and an empty text frame
    at the stop, answered by the remaining final tokens and `finished`.
    Final tokens are typed as whole words; an endpoint (`<end>`) ends a
    turn and releases a held number (soniox.Transcript).
    """

    ENGINE = "soniox-realtime"
    RATE = soniox.RATE

    def _url(self) -> str:
        return config.soniox_realtime_url

    _secret = ""

    def _connect(self, url: str, key: str):
        self._secret = key  # cut from every failure text, whatever its form
        problem = soniox.stream_key_problem(key)
        if problem:  # the balance-only key: no connection, read it again next time
            raise realtime.RealtimeError(problem, refused=True)
        return realtime.connect(url, key)

    def _fail(self, reason: str):
        # A server error may echo the key; one shorter than a key-like run
        # would pass soniox._reason: it never reaches the log or the status.
        super()._fail(soniox.scrub(reason, self._secret))

    def _new_transcript(self):
        return soniox.Transcript(log=log_stream)

    def _setup(self) -> dict:
        return soniox.start(config.soniox_realtime_model, config.language, self._prompt())

    def _is_interim(self, event: dict) -> bool:
        return soniox.is_interim(event)

    def _appends(self, pcm: bytes) -> list[bytes]:
        return soniox.chunks(pcm)

    def _last(self) -> str:
        return soniox.end()

    def _prompt(self) -> list[str]:
        """The vocabulary as context terms, with text.api_vocabulary."""
        return soniox.terms_that_fit(api_vocabulary_terms())

    def _handle(self, event: dict):
        with self._changed:
            super()._handle(event)
            if self._transcript.refused:
                api_key.forget()  # 401: read the key again next time


GLADIA_INIT_S = 10.0  # the init request's timeout


class GladiaRealtimeSession(DeepgramRealtimeSession):
    """Types what Gladia transcribes while you speak (#216).

    DeepgramRealtimeSession (the partial utterance as the Emacs tail, typed
    ahead with type_interim) with Gladia's protocol: an HTTP request first
    (`POST /v2/live`, the key as `x-gladia-key`, the settings and the
    vocabulary in the body) that answers with a WebSocket URL carrying a
    temporary token; the audio as binary frames over it; `stop_recording`
    at the stop, answered by the last finals, `post_final_transcript` and a
    clean close. Final utterances are typed, each ending a turn
    (gladia.Transcript). The key goes only in the init request's header;
    the token in the WebSocket URL is cut from every text like the key.
    """

    ENGINE = "gladia-realtime"
    RATE = gladia.RATE

    def _url(self) -> str:
        return config.gladia_realtime_url

    _secret: str | tuple = ""  # the key, then the WebSocket URL's token

    def _init(self, url: str, key: str) -> str:
        """POST the init request; the WebSocket URL of its answer."""
        body = gladia.init_body(config.gladia_realtime_model, config.language, self._prompt())
        # requests' timeout bounds connect and each read, not the whole
        # request: a server dripping bytes could hold the start. The post
        # runs in a thread the start waits for at most GLADIA_INIT_S; the
        # body is read in pieces against the same deadline, and a worker
        # the start gave up on closes its response and ends, so no request
        # outlives a failed start by more than one read.
        outcome: dict = {}
        deadline = time.monotonic() + GLADIA_INIT_S
        gave_up = threading.Event()

        def post():
            response = None
            try:
                response = requests.post(
                    url,
                    json=body,
                    headers=gladia.headers(key),
                    timeout=GLADIA_INIT_S,
                    allow_redirects=False,
                    proxies=gladia.proxies(url),
                    stream=True,
                )
                chunks = []
                for chunk in response.iter_content(chunk_size=4096):
                    if gave_up.is_set() or time.monotonic() > deadline:
                        return
                    chunks.append(chunk)
                outcome["status"] = response.status_code
                outcome["text"] = b"".join(chunks).decode(response.encoding or "utf-8", "replace")
            except BaseException as e:  # handed to the waiting thread
                outcome["error"] = e
            finally:
                if response is not None:
                    response.close()

        worker = threading.Thread(target=post, name="gladia-init", daemon=True)
        worker.start()
        worker.join(GLADIA_INIT_S)
        if worker.is_alive() or ("status" not in outcome and "error" not in outcome):
            gave_up.set()
            raise realtime.RealtimeError(f"no answer from {redacted(url)} within {GLADIA_INIT_S:g} s")
        error = outcome.get("error")
        if isinstance(error, requests.RequestException):
            raise realtime.RealtimeError(f"could not reach {redacted(url)}: {type(error).__name__}") from None
        if error is not None:
            raise error
        status = outcome["status"]
        text = outcome["text"]
        if status >= 300:
            why = gladia.error_message(text)
            raise realtime.RealtimeError(
                f"{redacted(url)} answered HTTP {status}" + (f": {why}" if why else ""),
                refused=status in gladia.REFUSED,
                quota=credit.payment_required(status),
            )
        try:
            return gladia.websocket_url(json.loads(text))
        except ValueError as e:
            raise realtime.RealtimeError(f"{redacted(url)}: {e}") from None

    def _connect(self, url: str, key: str):
        self._secret = key  # cut from every failure text, whatever its form
        self._transcript.secret = key
        ws_url = self._init(url, key)
        self._secret = (key, *gladia.token_values(ws_url))
        self._transcript.secret = self._secret
        if self._closing:  # finish() gave up while the init request ran
            raise realtime.RealtimeError("stopped before connecting")
        return realtime.connect(ws_url, key, in_url=True)

    def _fail(self, reason: str):
        # A server error may echo the key or the token: never in the log,
        # the status line or the failure text.
        super()._fail(gladia.scrub(reason, self._secret))

    def _new_transcript(self):
        return gladia.Transcript(log=log_stream_safely)

    def _setup(self) -> None:
        return None  # everything went with the init request

    def _is_interim(self, event: dict) -> bool:
        data = event.get("data")
        return event.get("type") == "transcript" and isinstance(data, dict) and data.get("is_final") is not True

    def _appends(self, pcm: bytes) -> list[bytes]:
        return gladia.chunks(pcm)

    def _last(self) -> dict:
        return gladia.end()

    def _closed_complete(self) -> bool:
        # A clean close after stop_recording: post-processing is done.
        self._transcript.close()
        self._changed.notify_all()
        return self._transcript.done()

    def _prompt(self) -> list[str]:
        """The vocabulary as custom_vocabulary, with text.api_vocabulary."""
        return gladia.terms_that_fit(api_vocabulary_terms())

    def _handle(self, event: dict):
        with self._changed:
            super()._handle(event)
            if self._transcript.refused:
                api_key.forget()  # 401/403: read the key again next time


class AssemblyAIRealtimeSession(DeepgramRealtimeSession):
    """Types what AssemblyAI transcribes while you speak (#215).

    DeepgramRealtimeSession (the open turn's partial text as the Emacs
    tail, typed ahead with type_interim) with AssemblyAI's protocol: the
    settings in the URL's query, the key as the `Authorization` header
    alone (no scheme), 16 kHz PCM16 as binary messages of 100 ms, and a
    `Terminate` message at the stop, which finalizes the open turn and is
    answered by `Termination`. A turn's final text is typed whole and ends
    the turn, which releases a held number (assemblyai.Transcript).
    """

    ENGINE = "assemblyai-realtime"
    RATE = assemblyai.RATE
    _secret = ""

    def _url(self) -> str:
        return assemblyai.stream_url(
            config.assemblyai_realtime_url,
            config.assemblyai_realtime_model,
            config.language,
            self._prompt(),
        )

    def _connect(self, url: str, key: str):
        self._secret = key  # cut from every failure text, whatever its form
        return realtime.connect(url, key, header="Authorization")

    def _fail(self, reason: str):
        # A close reason may echo the key; "Unauthorized Connection" (close
        # code 1008, no HTTP status) means the key: read it again next time.
        if assemblyai.refused_text(reason):
            api_key.forget()
        super()._fail(assemblyai.scrub(reason, self._secret))

    def _new_transcript(self):
        return assemblyai.Transcript(log=log_stream)

    def billed_seconds(self) -> float:
        """AssemblyAI bills the session's duration, which its Termination
        reports; without one (a failure, a timeout) the audio sent."""
        billed = self._transcript.session_duration_seconds
        return billed if billed is not None else self.seconds_sent

    def _setup(self) -> None:
        return None  # the URL carries the settings

    def _is_interim(self, event: dict) -> bool:
        return assemblyai.is_interim(event)

    def _appends(self, pcm: bytes) -> list[bytes]:
        return assemblyai.chunks(pcm)

    def _last(self) -> dict:
        return assemblyai.terminate()

    def _prompt(self) -> list[str]:
        """The vocabulary as keyterms, with text.api_vocabulary."""
        return assemblyai.keyterms_that_fit(api_vocabulary_terms())

    def _handle(self, event: dict):
        with self._changed:
            super()._handle(event)
            if self._transcript.refused:
                api_key.forget()  # the key was refused: read it again next time


GEMINI_SETUP_S = 10.0  # from the setup message to setupComplete
# After the end of the stream, a final piece may be followed by its turn's
# end; this long we wait for it, and this long for any answer at all when
# nothing is left to say (the docs leave it open what the server sends then).
GEMINI_FINAL_GRACE_S = 0.5
GEMINI_QUIET_GRACE_S = 2.0
# After a complete last turn (#177) the stream's end waits only this long for
# words no interim announced; nothing then answers it, not uncertain.
GEMINI_DONE_QUIET_S = 0.6


class GeminiRealtimeSession(ElevenLabsRealtimeSession):
    """Types what Google's Gemini Transcribe Live transcribes while you speak (#171).

    ElevenLabsRealtimeSession (the interim text as the Emacs tail, the
    grace after the stop) with Gemini's protocol: a setup message first
    (model, languages, vocabulary), 16 kHz PCM16 base64 in JSON, and
    audioStreamEnd at the stop. Final pieces are typed and never revised;
    a turn's end releases a held number. An end by a wait, not by a turn's
    end, is `uncertain_end`: the recording is kept for the retry key.

    The API key is in the URL's query. `_url()` is the URL without it,
    the only one that is ever logged; the one with the key is made inside
    `_connect` and handed to the connection, whose errors never name the
    query (realtime.connect). No other place builds it.
    """

    ENGINE = "gemini-realtime"
    SETUP_ANSWER = "setup"  # setupComplete
    RATE = gemini.RATE


    def _url(self) -> str:
        return gemini.stream_url(config.gemini_realtime_url)

    def _typing_option(self) -> bool:
        """`transcription.type_interim`, else its alias `gemini_type_interim`
        (#175): the general option wins when set (#186)."""
        general = getattr(config, "type_interim", None)
        if general is not None:
            return general is True
        return getattr(config, "gemini_type_interim", False) is True

    def _is_interim(self, event: dict) -> bool:
        content = event.get("serverContent")
        return isinstance(content, dict) and "interimInputTranscription" in content

    _secret = ""

    def _connect(self, url: str, key: str):
        self._secret = key  # cut from every failure text, whatever its form
        self._transcript.secret = key
        return realtime.connect(gemini.connect_url(url, key), key, in_url=True)

    def _fail(self, reason: str):
        # Whatever its source, the key never reaches the log, the status
        # line or the failure text.
        self._transcript.failed = True  # flush() adds nothing after a failure
        super()._fail(gemini.scrub(reason, self._secret))

    def _new_transcript(self):
        return gemini.Transcript(
            grace=GEMINI_FINAL_GRACE_S,
            quiet=GEMINI_QUIET_GRACE_S,
            done_quiet=GEMINI_DONE_QUIET_S,
            now=time.monotonic,
            log=log_stream_safely,
        )

    def _setup(self) -> None:
        """Send the setup and wait for setupComplete (audio waits for it);
        returns None: it is sent here, before the receiver thread starts."""
        self._conn.send(
            gemini.setup(
                config.gemini_realtime_model,
                config.language,
                self._prompt(),
                getattr(config, "gemini_silence_ms", None),
            )
        )
        deadline = time.monotonic() + GEMINI_SETUP_S  # for all events together
        message = f"no setupComplete from the server within {GEMINI_SETUP_S:g} s"
        while True:
            if time.monotonic() >= deadline:
                raise realtime.RealtimeError(message)
            try:
                event = self._conn.recv(timeout=max(0.0, deadline - time.monotonic()))
            except realtime.RealtimeError as e:
                if not e.timeout:
                    raise
                raise realtime.RealtimeError(message) from None
            if event is None:
                raise realtime.RealtimeError("the server closed the connection")
            if "setupComplete" in event:
                return None
            self._handle(event)  # an error, say
            if self.failure is not None:
                raise realtime.RealtimeError(self.failure)

    def _appends(self, pcm: bytes) -> list[dict]:
        return gemini.chunks(pcm)

    def _last(self) -> dict:
        return gemini.end()

    def _last_sent(self):
        # Nothing may come back after the end when nothing is left to say:
        # the quiet wait counts from the moment the end was really sent (the
        # send may have blocked); wake finish() once it is over.
        with self._changed:
            self._transcript.end_sent()
        for delay in (GEMINI_DONE_QUIET_S, GEMINI_QUIET_GRACE_S):
            timer = threading.Timer(delay, self._wake)
            timer.daemon = True
            timer.start()

    def _closed_complete(self) -> bool:
        # A clean close while the last words settle, without a turn end:
        # nothing more can come, but it is a guess, so the recording is kept.
        if self._transcript.close_settling():
            self._changed.notify_all()
        return self._transcript.done()

    def _prompt(self) -> list[str]:
        """The vocabulary as customVocabulary, with text.api_vocabulary."""
        return gemini.vocabulary_that_fit(api_vocabulary_terms())

    def _handle(self, event: dict):
        with self._changed:
            DeepgramRealtimeSession._handle(self, event)
            transcript = self._transcript
            if transcript.refused:
                api_key.forget()  # the key was refused: read it again next time
            content = event.get("serverContent")
            if (
                transcript.final_commit == "sent"
                and isinstance(content, dict)
                and transcript.heard_at
                and "interimInputTranscription" in content
            ):
                # Silence counts from this interim text: wake finish() then.
                timer = threading.Timer(transcript.quiet, self._wake)
                timer.daemon = True
                timer.start()
            if (
                transcript.final_commit == "settling"
                and isinstance(content, dict)
                and "inputTranscription" in content
            ):
                timer = threading.Timer(transcript.grace, self._wake)
                timer.daemon = True
                timer.start()


SPEECHMATICS_SETUP_S = 10.0  # from StartRecognition to RecognitionStarted
# EndOfTranscript sometimes never comes (1 in 7 live runs): after EndOfStream
# and a final, the stream ends this long after the last final, or after one
# reaching the end of the audio sent (speechmatics.Transcript.done).
SPEECHMATICS_FINAL_GRACE_S = 1.5
SPEECHMATICS_COVERED_GRACE_S = 0.3


class SpeechmaticsRealtimeSession(DeepgramRealtimeSession):
    """Types what Speechmatics transcribes while you speak (#201).

    DeepgramRealtimeSession (the partial transcript as the Emacs tail, or
    with `type_interim` its agreed words typed ahead) with Speechmatics'
    protocol: the key as Bearer, StartRecognition first (model, language,
    vocabulary, max_delay), answered by RecognitionStarted before any
    audio goes out; 16 kHz PCM16 as binary messages, counted, and
    EndOfStream with the last count at the stop, answered by
    EndOfTranscript. Final transcripts are typed and never revised;
    EndOfUtterance (a second of silence) releases a held number.
    """

    ENGINE = "speechmatics-realtime"
    SETUP_ANSWER = "setup"  # RecognitionStarted
    RATE = speechmatics.RATE

    def __init__(self):
        self._seq = 0  # audio messages made, the server's seq_no of the last
        super().__init__()

    def _url(self) -> str:
        return config.speechmatics_realtime_url

    _secret = ""

    def _connect(self, url: str, key: str):
        self._secret = key  # cut from every failure text, whatever its form
        return realtime.connect(url, key)  # Authorization: Bearer

    def _fail(self, reason: str):
        # A server error may quote the request; the key never reaches the
        # log, the status line or the failure text.
        if self._secret:
            reason = reason.replace(self._secret, "[redacted]")
        super()._fail(reason)

    def _new_transcript(self):
        return speechmatics.Transcript(
            grace=SPEECHMATICS_FINAL_GRACE_S,
            covered_grace=SPEECHMATICS_COVERED_GRACE_S,
            now=time.monotonic,
            log=log_stream_safely,
        )

    def _last_sent(self):
        # Without EndOfTranscript the graces end the wait: they count from
        # now or from the last final; wake finish() when they are over.
        with self._changed:
            self._transcript.end_sent(self.seconds_sent)
        self._wake_after()

    def _wake_after(self):
        for delay in (SPEECHMATICS_COVERED_GRACE_S, SPEECHMATICS_FINAL_GRACE_S):
            timer = threading.Timer(delay, self._wake)
            timer.daemon = True
            timer.start()

    def _wake(self):
        with self._changed:
            self._changed.notify_all()

    def _is_interim(self, event: dict) -> bool:
        return event.get("message") == "AddPartialTranscript"

    def _prompt(self) -> list[str]:
        """The vocabulary as additional_vocab, with text.api_vocabulary."""
        return speechmatics.vocab_that_fit(api_vocabulary_terms())

    def _setup(self) -> None:
        """Send StartRecognition and wait for RecognitionStarted (audio
        waits for it); returns None: it is sent here, before the receiver
        thread starts."""
        self._conn.send(
            speechmatics.start_recognition(
                speechmatics.effective_model(config.speechmatics_realtime_model, config.language),
                config.language,
                self._prompt(),
                verbatim(),
                getattr(config, "speechmatics_max_delay", speechmatics.DEFAULT_MAX_DELAY),
            )
        )
        deadline = time.monotonic() + SPEECHMATICS_SETUP_S
        message = f"no RecognitionStarted from the server within {SPEECHMATICS_SETUP_S:g} s"
        while True:
            if time.monotonic() >= deadline:
                raise realtime.RealtimeError(message)
            try:
                event = self._conn.recv(timeout=max(0.0, deadline - time.monotonic()))
            except realtime.RealtimeError as e:
                if not e.timeout:
                    raise
                raise realtime.RealtimeError(message) from None
            if event is None:
                raise realtime.RealtimeError("the server closed the connection")
            if event.get("message") == "RecognitionStarted":
                return None
            self._handle(event)  # Info, or an Error
            if self.failure is not None:
                raise realtime.RealtimeError(self.failure)

    def _appends(self, pcm: bytes) -> list[bytes]:
        messages = speechmatics.chunks(pcm)
        self._seq += len(messages)
        return messages

    def _last(self) -> dict:
        return speechmatics.end_of_stream(self._seq)

    def _handle(self, event: dict):
        with self._changed:
            super()._handle(event)
            if self._transcript.refused:
                api_key.forget()  # not_authorised: read the key again next time
            if self._transcript.final_commit == "sent" and event.get("message") == "AddTranscript":
                self._wake_after()  # the graces count from this final


# === Main Logic ===
def report_done(live, text: str):
    """Tell the user the dictation is in, or that it went to the history only.

    A session whose route ended as "none" (no Emacs server, Emacs refused or
    stopped taking words, the focus moved) wrote nothing or not
    everything: the error beep plays once, unless write() played it already,
    and neither the success beep nor DONE follows.
    """
    if live is not None and getattr(live, "route", None) == "none":
        if not getattr(live, "error_beeped", False):
            beep_error()
            live.error_beeped = True
        set_terminal_title("TalkType ⚠️")
        if getattr(live, "wrote_any", False):
            show_status("⚠️ PARTLY WRITTEN", "The rest is in the history")
        else:
            # Why, if the route choice knew: the Emacs fix stays on screen.
            show_status("⚠️ NOT WRITTEN", route_refused or "The text is in the history")
        return
    beep_success()
    set_terminal_title("TalkType ✅")
    show_status("✅ DONE", dictated(text))


def report_unpasted(error: Exception | None = None):
    """Tell the user a paste was skipped: X didn't answer (XTimeout), or
    the window is an Emacs nothing could be written to (EmacsNotWritten)."""
    beep_error()
    set_terminal_title("TalkType ⚠️")
    if isinstance(error, EmacsNotWritten):
        show_status("⚠️ NOT WRITTEN", error.detail)
    elif isinstance(error, FocusLeft):  # a modifier held past the cap (#194)
        show_status("⚠️ FOCUS", focus_moved_detail(str(error)))
    else:
        show_status("⚠️ NOT WRITTEN", "No answer from X; the text is in the history")


def transcribe_and_paste(
    audio: np.ndarray, live: StreamingSession | NemotronSession | RealtimeSession | None = None
):
    """Background thread: transcribe and paste.

    With a streaming session, part of the text is already on screen; only the
    words after it are pasted.
    """
    global state, control_emacs
    try:
        if isinstance(live, (NemotronSession, RealtimeSession)):
            # Kept for the retry key until Nemotron has transcribed it, as
            # transcribe() does for the other engines, if it is long and loud
            # enough to hold words. An earlier one goes first: retry must
            # never paste a dictation from before.
            loud = (
                len(audio) >= SAMPLE_RATE * autostop.MIN_SPEECH_S
                and autostop.peak_level(audio, SAMPLE_RATE) > autostop.SPEECH_RMS
            )
            kept = bool(history) and loud
            if history:
                history.clear_pending_audio()
            if kept:
                history.save_pending_audio(to_wav(audio))
            # Everything decoded is final; only the last chunk is missing.
            text = live.finish()
            failure = getattr(live, "failure", None)
            if failure and getattr(live, "quota", False) and credit_fallback_on():
                # Out of credit (#153): not the retry key (the same account
                # would refuse it), not the API: a local engine, from now on too.
                if rescue_credit(live, audio, text):
                    return
            out_of_credit = bool(failure) and getattr(live, "quota", False) and credit_mode() == "error"
            refused = None
            if not text and loud and config.final_engine == "api" and not live.wrote_any and not out_of_credit:
                refused = backup_refusal()
            if refused:
                # The backup API's account ran out earlier (#238): no request;
                # the recording stays for the retry key.
                if history and not kept and len(audio):
                    history.save_pending_audio(to_wav(audio))
                beep_error()
                set_terminal_title("TalkType ❌")
                show_status("❌ CREDIT", refused)
                return
            if not text and loud and config.final_engine == "api" and not live.wrote_any and not out_of_credit:
                # Sound, but Nemotron heard no words: the API gets a go (#91).
                # So does a recording the Realtime stream failed on before
                # it wrote anything (#126).
                if failure:
                    log_stream(f"{live.ENGINE} wrote nothing; asking the API")
                elif isinstance(live, RealtimeSession):
                    log_stream(f"{live.ENGINE} heard no words; asking the API")
                else:
                    log_stream("nemotron heard no words; asking the API")
                # No line breaks into a terminal route, as for the stream.
                # A used-up credit goes to the local engine (#153).
                heard, answered = transcribe_api_or_local(to_wav(audio), audio, "final")
                heard = realtime.clean(heard)
                # The recording was loud, but a Whisper server still makes
                # up a "Thank you."; a dropped one stays for the retry key.
                if heard and not dropped(heard, answered):
                    raw, written = heard, written_form(heard)
                    # Through the session's route (Emacs, kitty, terminal),
                    # which also records it for the undo key.
                    live.late = True
                    live.write(" " + written)
                    if history:
                        history.add(written, raw=raw)
                        if getattr(live, "wrote_any", False):
                            history.clear_pending_audio()
                    report_done(live, written)
                    return
            if failure:
                # The stream stopped (#126): its words stay, and the whole
                # recording stays for the retry key.
                if text and history:
                    history.add(text, raw=live.raw.strip())
                if history and not kept and len(audio):
                    # Kept also when short or quiet: the stream failed, so
                    # nobody knows yet whether it held words.
                    history.save_pending_audio(to_wav(audio))
                    kept = True
                if not live.error_beeped:
                    beep_error()
                set_terminal_title("TalkType ❌")
                key = getattr(config, "retry_hotkey", None)
                if kept and key:
                    detail = f"{key} retries all of it" if text else f"{key} retries it"
                else:
                    detail = failure
                if getattr(live, "quota", False) and credit_mode() == "error":
                    # The account ran out (#238): its own status, the recording
                    # kept for the retry key.
                    show_status("❌ CREDIT", getattr(live, "credit_detail", "") or credit.error_detail(live.ENGINE))
                    return
                show_status("❌ STREAM FAILED", detail[:50])
                return
            if text:
                if history:
                    history.add(text, raw=live.raw.strip())
                    if getattr(live, "uncertain_end", False):
                        # A transcript the VAD committed may have crossed
                        # the last commit, and its answer never came. Kept
                        # also when quiet: ElevenLabs heard words in it.
                        if not kept and len(audio):
                            history.save_pending_audio(to_wav(audio))
                        log_stream(f"{live.ENGINE}: ended by the wait after the last words; recording kept for the retry key")
                    else:
                        history.clear_pending_audio()
                report_done(live, text)
            else:
                beep_error()
                set_terminal_title("TalkType")
                reason = autostop.silence_reason(audio, SAMPLE_RATE)
                key = getattr(config, "retry_hotkey", None)
                if kept and key:
                    # Sound but no words: the retry key gives Whisper a go.
                    # Minimal mode keeps 36 characters, so the key goes first.
                    if getattr(config, "minimal", False):
                        reason = f"{key} retries it: {reason}"
                    else:
                        reason += f"; {key} retries it"
                show_status("❌ NO SPEECH", reason)
            return
        if live:
            live.stop()
        on_screen = live.typed if live else []
        unpasted = False
        start, typed = streaming.final_pass(
            "api" if config.api else config.final_engine,
            live.offset if live else 0,
            on_screen,
            live.window if live else [],
        )
        started = time.monotonic()
        text, hosted = transcribe(audio, tail_from=start, language=stream_language if start else None)
        if live:
            took = time.monotonic() - started
            log_stream(f"final pass: {took:.1f} s for {(len(audio) - start) / SAMPLE_RATE:.1f} s of audio")
        # A quiet tail gets "Thank you."; a tail continuing the typed words
        # ("How thank you.") is real speech.
        if text and made_up(text, hosted) and not streaming.shares_words(typed, text.split()):
            text = ""
        if on_screen or text:
            rest = streaming.final_remainder(typed, text.split())
            if live:
                live.late = True  # the first write checks the focus (require_focus, #181)
                live.type_words(rest)
                live.flush()
            elif rest:
                # Space to separate from previous
                pasted = " " + written_form(" ".join(rest))
                try:
                    route = write_text(pasted)
                except XTimeout as error:
                    # Not pasted, or not where it belongs: the history
                    # below keeps it for the re-paste key.
                    print(f"[paste] {error}; not pasted", flush=True)
                    unpasted = True
                except EmacsNotWritten as error:
                    print(f"[paste] {error}", flush=True)
                    unpasted = error
                except FocusLeft as error:  # a modifier held past the cap (#194)
                    print(f"[paste] {error}; not pasted", flush=True)
                    unpasted = error
                else:
                    last_dictation.wrote(route, pasted)
            if live:
                text = " ".join(on_screen + rest)  # what the window shows, for F11
            raw, text = text, written_form(text)
            # Save to history for recovery
            if history:
                # Done, also when the final pass added nothing to the streamed
                # words: retrying the pending audio would type them again.
                history.clear_pending_audio()
                history.add(text, raw=raw)
            note_unwritten_rest(live, text)
            if unpasted:
                report_unpasted(unpasted if isinstance(unpasted, Exception) else None)
            else:
                report_done(live, text)
        else:
            beep_error()
            set_terminal_title("TalkType")
            show_status("❌ NO SPEECH", autostop.silence_reason(audio, SAMPLE_RATE))
            # Clear pending audio - no point retrying silence. An empty
            # answer from the API to a loud recording stays for retry (#91).
            # Only a recording transcribe() saved (from 0.5 s) is retryable.
            loud = (
                len(audio) >= SAMPLE_RATE * autostop.MIN_SPEECH_S
                and autostop.peak_level(audio, SAMPLE_RATE) > autostop.SPEECH_RMS
            )
            if history and not (uses_api_after_stop() and loud):
                history.clear_pending_audio()
    except Exception as e:
        beep_error()
        set_terminal_title("TalkType ❌")
        if isinstance(e, CreditExhausted) and e.detail:  # credit_fallback: error (#238)
            show_status("❌ CREDIT", e.detail)
            # The recording stays for the retry key, also when words were
            # typed already (as the stream failure path keeps it).
            return
        show_status("❌ FAILED", str(e)[:50])
        # Keep pending audio for retry, unless part of the text reached the
        # window already: retry would write that part a second time.
        if history and getattr(live, "wrote_any", False):
            history.clear_pending_audio()
    finally:
        record_dictation(audio, live)
        if isinstance(live, StreamingSession):
            live.flush()  # words still held back for a phrase
        if live:
            try:
                live.end()
            finally:  # it took over any restore still waiting (#119)
                live.restore_clipboard()
        with state_lock:
            state = State.IDLE
            control_emacs = False
        # Reset to ready after a moment
        time.sleep(READY_PAUSE_S)
        set_terminal_title("TalkType - Ready")
        show_status("● READY", record_prompt(config))


def get_hotkey(key_name: str | None):
    """Convert a key name to the key the listener reports for it.

    pynput key names (f1-f20, pause, scroll_lock, menu, ...) come first. On
    Linux any X key name works too, such as XF86Tools: media keys that
    programs rarely bind. Keys a terminal does not forward, such as pause or
    menu, avoid clashing with programs that bind function keys (byobu, mc,
    htop). None, an empty name, "none" or "null" leave the action unbound.
    """
    name = (key_name or "").strip()
    if name.lower() in ("", "none", "null"):
        return None
    key = getattr(keyboard.Key, name.lower(), None)
    if isinstance(key, keyboard.Key):
        return key
    keysym = x_keysym(name) if SYSTEM == "Linux" else 0
    if keysym:
        # The X listener reports keysyms pynput has a Key for (XF86AudioPlay)
        # as that Key, and every other key as KeyCode(vk=keysym).
        special = {k.value.vk: k for k in keyboard.Key}
        return special.get(keysym, keyboard.KeyCode.from_vk(keysym))
    print(f"Unknown hotkey {key_name!r}. Use a key name such as f9, pause, scroll_lock or menu"
          + (", or an X key name such as XF86Tools" if SYSTEM == "Linux" else "")
          + "; `talktype --which-key` prints the name of the key you press.")
    sys.exit(1)


def which_key() -> str | None:
    """Wait for one key press and return its name for hotkeys.record."""
    pressed = []

    def on_press(key):
        # None: a keycode without a keysym. XF86WakeUp: the Fn key, pressed
        # before the key it modifies (ThinkPads); the name wanted is that key's.
        if key is None or key == keyboard.KeyCode.from_vk(FN_KEYSYM):
            return None
        pressed.append(key)
        return False

    with keyboard.Listener(on_press=on_press) as listener:
        listener.join()
    return hotkey_name(pressed[0]) if pressed else None


def run_which_key() -> int:
    """talktype --which-key: print the name of the next key pressed."""
    print("Press the key you want to use...", file=sys.stderr)
    name = which_key()
    if name is None:
        print("TalkType can't use that key; try another one.", file=sys.stderr)
        return 1
    print(name)
    return 0


def record_prompt(config) -> str:
    """How to record, in the words of the record mode."""
    key = hotkey_label(config.hotkey)
    return {"toggle": f"Press {key} to record",
            "hold": f"Hold {key} to talk",
            "auto": f"Tap {key} to record, or hold it to talk"}[getattr(config, "record_mode", "toggle")]


def ready_message(config) -> str:
    """The start-up line, naming only the actions that have a key."""
    mode = getattr(config, "record_mode", "toggle")
    first = record_prompt(config)
    others = [f"{hotkey_label(k)} to {what}"
              for k, what in ((config.recovery_hotkey, "recover"), (config.retry_hotkey, "retry"),
                              (getattr(config, "undo_hotkey", None), "undo"))
              if get_hotkey(k)]
    if not others:
        return f"Ready! {first}."
    return f"Ready! {first}, {'' if mode == 'toggle' else 'press '}{', '.join(others)}."


def watch_recording(guard: autostop.AutoStop, ended: threading.Event, stop, held, wait=None):
    """Warn and auto-stop one recording; returns once it has ended.

    Runs in its own thread: stopping the PortAudio stream from its callback
    would deadlock. stop(verdict) stops the recording if it is still on;
    held() tells whether the record key is held to talk. wait() pauses between
    checks and returns True once the recording has ended. An error in one
    check doesn't end the watchdog; the next check tries again.
    """
    if wait is None:
        next_poll = None

        def wait():
            # Also wake for a warning due before the next regular poll (#260).
            # The poll deadline stays put when only the warning woke us.
            nonlocal next_poll
            now = autostop_clock()
            if next_poll is None or now >= next_poll - 1e-9:
                next_poll = now + AUTOSTOP_CHECK_S
            timeout = next_poll - now
            try:
                due = guard.next_warning_in(now, held())
            except Exception:
                due = None
            return ended.wait(timeout if due is None else min(timeout, due))
    while not wait():
        try:
            verdict = guard.check(autostop_clock(), held())
            if verdict == "warn":
                log_stream_safely(f"warn: silence {guard.warn_s:g} s")
                beep_warn()
            elif verdict:
                stop(verdict)
                return
        except Exception as e:
            log_stream_safely(f"auto-stop check failed: {e!r}")


def start_watchdog(guard: autostop.AutoStop, ended: threading.Event, stop, held) -> threading.Thread:
    """Run watch_recording for one recording in a daemon thread."""
    thread = threading.Thread(target=watch_recording, args=(guard, ended, stop, held), daemon=True)
    thread.start()
    return thread


hotkey_clock = time.monotonic  # times the record key and the recording start; tests replace it


def create_hotkey_handler(hotkey, record_key: RecordKey):
    """Create the record key's press and release handlers.

    record_key decides from the mode (toggle, hold, auto) whether a press or
    a release starts or stops recording. While recording, a watchdog thread
    stops it by itself after a silence or at the maximum length.
    """
    ended = None  # set once the current recording has stopped

    def start(emacs=False):
        """Start recording and its watchdog; state_lock held. emacs: the
        control socket's start for Emacs (#274), which looks at no window."""
        global state, control_emacs
        nonlocal ended
        state = State.RECORDING
        control_emacs = emacs
        start_recording()
        ended = this = threading.Event()
        guard = recording_guard
        if guard is not None:
            start_watchdog(guard, this, lambda verdict: auto_stop(this, guard, verdict),
                           lambda: record_key.talking)

    def stop(sound=beep_stop):
        """Stop recording and transcribe in the background; state_lock held."""
        global state, session
        if ended is not None:
            ended.set()
        state = State.TRANSCRIBING
        audio = stop_recording(sound)
        live, session = session, None
        threading.Thread(
            target=transcribe_and_paste,
            args=(audio, live),
            daemon=True
        ).start()

    def auto_stop(this: threading.Event, guard: autostop.AutoStop, verdict: str) -> bool:
        """The watchdog's stop: the same as a key press, with its own beep.

        Under state_lock, and only if this recording is still on, so a key
        press racing it stops only once.
        """
        with state_lock:
            if this.is_set() or state != State.RECORDING:
                return False
            log_stream_safely(f"auto-stop: {guard.describe(verdict)}")
            stop(beep_auto_stop)
            return True

    def on_press(key):
        global _last_hotkey_time
        if key != hotkey:
            return

        # Debounce: ignore rapid key repeats
        now = time.time() * 1000
        if now - _last_hotkey_time < HOTKEY_DEBOUNCE_MS:
            return
        _last_hotkey_time = now

        with state_lock:
            if state == State.TRANSCRIBING:
                return
            if state == State.IDLE:
                refused = credit_refusal()
                if refused:
                    # credit_fallback: error (#238): no recording, no request to
                    # the account that ran out; the record key's own state stays.
                    beep_error()
                    show_status("❌ CREDIT", refused)
                    return
            action = record_key.press(hotkey_clock(), state == State.RECORDING)
            if action == "start":
                start()
                record_key.started(hotkey_clock())
            elif action == "stop":
                stop()

    def on_release(key):
        if key != hotkey:
            return
        with state_lock:
            if record_key.release(hotkey_clock(), state == State.RECORDING) == "stop":
                stop()

    global recording_actions
    recording_actions = (start, stop)
    return on_press, on_release


def create_recovery_handler(recovery_key):
    """Create the recovery hotkey handler (re-paste last transcription)."""
    def on_press(key):
        if key != recovery_key:
            return

        with state_lock:
            if state != State.IDLE:
                return  # Only recover when idle

        if not history:
            beep_error()
            return

        last_text = history.get_last()
        if not last_text:
            beep_error()
            show_status("❌ NO HISTORY", "Nothing to recover")
            return
        rest_only = recovery_rest is not None and recovery_rest[0] == last_text
        if rest_only:
            # The dictation stopped part way when the focus moved (#181):
            # what reached the window is not pasted a second time.
            last_text = recovery_rest[1]
            if not last_text:
                beep_error()
                show_status("❌ NOTHING LEFT", "The whole dictation was written")
                return

        # Store the current window so we know where to paste back
        take_target()

        # Re-paste the last transcription
        last_dictation.begin()
        try:
            route = write_text(" " + last_text)
        except XTimeout as error:
            print(f"[paste] {error}; not pasted", flush=True)
            report_unpasted()
            return
        except EmacsNotWritten as error:
            print(f"[paste] {error}", flush=True)
            report_unpasted(error)
            return
        except FocusLeft as error:  # a modifier held past the cap (#194)
            print(f"[paste] {error}; not pasted", flush=True)
            report_unpasted(error)
            return
        last_dictation.wrote(route, " " + last_text)
        beep_success()
        set_terminal_title("TalkType ↩️")
        show_status("↩️ RECOVERED", ("The rest: " if rest_only else "") + dictated(last_text))

    return on_press


def create_retry_handler(retry_key):
    """Create the retry hotkey handler (re-transcribe from saved audio).

    The retry runs in a thread of its own, with TalkType busy meanwhile: an
    API request takes seconds, the key listener must not wait for it, and a
    second press or a new recording must not overlap it (#91). on_press
    returns the thread, or None when nothing starts.
    """

    def retry():
        global state
        try:
            if not history:
                beep_error()
                return

            pending = history.get_pending_audio()
            if not pending:
                beep_error()
                show_status("❌ NO PENDING", "Nothing to retry")
                return

            # Store the current window so we know where to paste back
            take_target()

            # Re-transcribe from saved WAV
            set_terminal_title("TalkType 🔄")
            show_status("🔄 RETRYING", "Re-transcribing...")

            try:
                wav_buffer = io.BytesIO(pending)
                api = uses_api_after_stop()
                # Skip the WAV header (44 bytes), convert to float32
                audio = np.frombuffer(pending[44:], dtype=np.int16).astype(np.float32) / 32767
                local = None  # the local engine that answered, None for the API
                if api:
                    # No line breaks into a terminal, as for the stream (#126).
                    # A used-up credit goes to the local engine (#153).
                    text, local = transcribe_api_or_local(wav_buffer, audio, "retry")
                    text = realtime.clean(text)
                    api = local is None
                else:
                    # After a used-up credit the engine that took over
                    # (Nemotron may be the only one loaded); else Whisper.
                    local = credit_local or "whisper"
                    if local == "nemotron" and nemotron_engine is None:
                        local = "whisper"
                    text = transcribe_locally(audio, local)
                    record_usage("retry", capabilities.ENTRIES[local], len(audio) / SAMPLE_RATE)

                if text and not dropped(text, local):
                    raw, text = text, written_form(text)
                    last_dictation.begin()
                    try:
                        route = write_text(" " + text)
                    except (XTimeout, EmacsNotWritten, FocusLeft) as error:
                        # The text goes to the history for the re-paste key;
                        # the recording stays for another retry, in case the
                        # history can't keep it on disk.
                        unwritten = "" if isinstance(error, EmacsNotWritten) else "; not pasted"
                        print(f"[paste] {error}{unwritten}", flush=True)
                        if history and history.get_last() != text:  # once per text
                            history.add(text, raw=raw)
                        report_unpasted(error)
                        return
                    last_dictation.wrote(route, " " + text)
                    if history:
                        history.add(text, raw=raw)
                        history.clear_pending_audio()
                    beep_success()
                    set_terminal_title("TalkType ✅")
                    show_status("✅ RETRIED", dictated(text))
                else:
                    beep_error()
                    show_status("❌ NO SPEECH", "" if api else autostop.silence_reason(audio, SAMPLE_RATE))
                    # The API's empty answer may be a passing failure: keep the
                    # recording for another try (#92). Local Whisper would only
                    # give the same answer again.
                    if history and not api:
                        history.clear_pending_audio()
            except Exception as e:
                beep_error()
                set_terminal_title("TalkType ❌")
                if isinstance(e, CreditExhausted) and e.detail:  # credit_fallback: error (#238)
                    show_status("❌ CREDIT", e.detail)
                else:
                    show_status("❌ RETRY FAILED", str(e)[:30])
                # Keep pending audio for another retry attempt
        finally:
            with state_lock:
                state = State.IDLE

    def on_press(key):
        global state
        if key != retry_key:
            return None
        with state_lock:
            if state != State.IDLE:
                return None  # Only retry when idle
            state = State.TRANSCRIBING
        thread = threading.Thread(target=retry, daemon=True)
        thread.start()
        return thread

    return on_press


def log_undo(message: str):
    """One line about the undo key, for journalctl."""
    print(f"[undo] {message}", flush=True)


def emacs_undo_last(text: str) -> tuple[str, str] | None:
    """Run talktype-undo-last in the Emacs server; None if it removed the
    dictation, else ("refused", why) as talktype.el says it, or ("failed",
    why) if emacsclient didn't get an answer. With text, talktype-undo-last
    refuses unless the dictation it remembers wrote just that, so it never
    removes one that didn't come from this recording.

    A refusal comes back as the value of the call, not as an error: an
    error over emacsclient takes 2 s to arrive with Emacs 31, longer than
    UNDO_TIMEOUT_S, and state_lock is held meanwhile."""
    expr, files = emacs_texts(
        lambda text_expr: (
            "(condition-case err"
            f" (progn (talktype-undo-last {text_expr}) nil)"
            " (user-error (error-message-string err)))"
        ),
        text,
    )
    if expr is None:
        return "failed", "no private file to give Emacs the text"
    done = emacsclient(expr, capture=True, timeout=UNDO_TIMEOUT_S, files=files)
    if done is None:
        return "failed", "emacsclient could not run or timed out"
    if done.returncode != 0:
        error = (done.stderr or b"").decode(errors="replace").strip().removeprefix("*ERROR*:").strip()
        return "failed", error or f"emacsclient failed (exit {done.returncode})"
    value = (done.stdout or b"").decode(errors="replace").strip()
    if value == "nil":
        return None
    # The reason as Emacs prints a string: in quotes, with \ and " escaped.
    if value.startswith('"') and value.endswith('"'):
        value = re.sub(r'\\(.)', r'\1', value[1:-1])
    return "refused", value.removeprefix("TalkType:").strip()


def kitty_delete(window, count: int) -> tuple[str, str] | None:
    """Send count DELs into the kitty window; None if kitty took them, else
    ("failed", why)."""
    _, socket, window_id = window
    try:
        # List argv, no shell; the text is only DEL characters.
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit
        done = subprocess.run(
            [config.kitten, "@", "--to", socket, "send-text",
             "--match", f"id:{window_id}", "--", "\x7f" * count],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=UNDO_TIMEOUT_S,
            check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return "failed", f"kitty send-text failed ({error})"
    if done.returncode != 0:
        return "failed", f"kitty send-text failed (exit {done.returncode})"
    return None


def undo_last():
    """The undo key: remove the last dictation where it went, if that is safe.

    All of it holds state_lock, so a recording can't start halfway: the
    record key waits for the undo (at most a few UNDO_TIMEOUT_S) instead.
    """
    with state_lock:
        try:
            _undo_last()
        except XTimeout as error:
            # The focused window is unknown: nothing removed, nothing retried.
            log_undo(f"failed, not retried: {error}")
            beep_error()
            show_status("❌ NOT UNDONE", "No answer from X")


def _undo_last():
    busy = state != State.IDLE
    decision = last_dictation.undo(
        busy, lambda window: kitty_window(window[1], UNDO_TIMEOUT_S)
    )
    if decision.action == "busy":
        log_undo(f"ignored: {decision.reason}")
        return
    if decision.action in ("nothing", "unsupported"):
        log_undo(decision.reason)
        beep_error()
        return
    if decision.action == "refuse":
        log_undo(f"refused: {decision.reason}")
        beep_error()
        show_status("❌ NOT UNDONE", decision.reason[:50])
        return
    if decision.action == "emacs":
        error = emacs_undo_last(decision.text)
        done = "emacs: removed"
    else:
        error = kitty_delete(decision.window, decision.chars)
        done = f"kitty: removed {decision.chars} chars"
    if error:
        # Forgotten either way: a failed call may have removed some of it.
        kind, reason = error
        log_undo(f"refused: {reason}" if kind == "refused" else f"failed, not retried: {reason}")
        beep_error()
        show_status("❌ NOT UNDONE", reason[:50])
        return
    log_undo(done)
    beep_success()
    set_terminal_title("TalkType ↩️")
    show_status("↩️ UNDONE", "Removed the last dictation")


def create_undo_handler(undo_key):
    """Create the undo hotkey handler; the undo runs in a thread of its own,
    so emacsclient and kitten never hold up the key listener."""
    def on_press(key):
        if undo_key is None or key != undo_key:
            return
        threading.Thread(target=undo_last, daemon=True).start()

    return on_press


def create_key_counter(own_keys):
    """Count the key presses that are not TalkType's own, for the undo key."""
    ignored = {k for k in own_keys if k is not None} | {keyboard.KeyCode.from_vk(FN_KEYSYM)}

    def on_press(key):
        if key not in ignored:
            last_dictation.key_pressed()

    return on_press


class _WindowsLock:
    def __init__(self, handle):
        self._handle = handle

    def close(self):
        import ctypes
        if self._handle:
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None


LOCK_FILE = Path.home() / ".cache" / "talktype" / "talktype.lock"


def runtime_lock_file() -> Path | None:
    """Where the lock goes when LOCK_FILE can't be opened (#120):
    talktype.lock in $XDG_RUNTIME_DIR, the user's own tmpfs. None
    without one, or with a relative one (the XDG spec requires an absolute
    path; a relative one would lock per working directory)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_absolute():
        return None
    return Path(runtime) / "talktype.lock"


def open_lock_file(lock_file: Path):
    """lock_file opened for the lock, its directory made first."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    # Not 'w': that would empty the running instance's PID before the
    # lock is even tried, and the refusal could no longer name it.
    return open(lock_file, 'a+', errors='replace')


def acquire_instance_lock(lock_file=None, fallback=None):
    """Ensure only one instance of TalkType runs at a time.

    lock_file defaults to LOCK_FILE, and then fallback to
    runtime_lock_file(): a lock file that can't be opened (the cache
    directory is a file, or read-only) is replaced by fallback, with a
    warning, so TalkType still starts (#120); without one, or if that
    fails too, it exits with a one-line message. On Windows a named mutex
    decides and the file only holds the PID, so another path does not make
    another lock, and a file that can't be written doesn't stop the start.
    """
    if lock_file is None:
        lock_file = LOCK_FILE
        fallback = runtime_lock_file() if fallback is None else fallback
    lock_file = Path(lock_file)

    if SYSTEM == "Windows":
        try:
            lock_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass  # the mutex is the lock; the PID is only shown
        import ctypes
        handle = ctypes.windll.kernel32.CreateMutexW(None, True, "TalkTypeSingleInstance")
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            try:
                with open(lock_file, 'r') as f:
                    pid = f.read().strip()
                print(f"TalkType is already running (PID {pid})")
            except Exception:
                print("TalkType is already running")
            ctypes.windll.kernel32.CloseHandle(handle)
            sys.exit(1)
        try:
            with open(lock_file, 'w') as f:
                f.write(str(os.getpid()))
        except Exception:
            pass
        return _WindowsLock(handle)
    else:
        import fcntl
        try:
            lock_fd = open_lock_file(lock_file)
        except OSError as e:
            if fallback is None or Path(fallback) == lock_file:
                print(f"Cannot open the lock file {lock_file}: {e.strerror}")
                sys.exit(1)
            # Every instance falls back alike, so they still exclude each
            # other as long as the cache stays unusable; one started while
            # it worked holds LOCK_FILE, which a later one doesn't see.
            print(f"⚠️  Cannot open the lock file {lock_file}: {e.strerror};"
                  f" locking {fallback} instead")
            lock_file = Path(fallback)
            try:
                lock_fd = open_lock_file(lock_file)
            except OSError as e:
                print(f"Cannot open the lock file {lock_file}: {e.strerror}")
                sys.exit(1)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_fd.seek(0)
            pid = lock_fd.read().strip()
            lock_fd.close()
            if pid.isascii() and pid.isdigit():
                print(f"TalkType is already running (PID {pid})")
            else:
                print("TalkType is already running")
            sys.exit(1)
        # Ours now: replace what a crashed instance or anything else left.
        lock_fd.seek(0)
        lock_fd.truncate()
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()
        return lock_fd


def create_listener_handlers(hotkey, recovery_key, retry_key, undo_key):
    """The key listener's on_press and on_release, for all hotkeys."""
    record_handler, record_release = create_hotkey_handler(
        hotkey, RecordKey(config.record_mode, config.hold_ms / 1000)
    )
    recovery_handler = create_recovery_handler(recovery_key)
    retry_handler = create_retry_handler(retry_key)
    undo_handler = create_undo_handler(undo_key)
    count_key = create_key_counter((hotkey, recovery_key, retry_key, undo_key))

    # Holding a hotkey makes X repeat its press; without the gate a held F9
    # would start and stop recording over and over.
    gate = PressGate()

    def on_press(key):
        count_key(key)
        if not gate.press(key):
            return
        record_handler(key)
        recovery_handler(key)
        retry_handler(key)
        undo_handler(key)

    def on_release(key):
        gate.release(key)
        record_release(key)

    return on_press, on_release


# === The control socket (#274) ===
RECORD_KEY_UNAVAILABLE = (
    "record key unavailable; use talktype-dictate in Emacs or talktype-ctl"
)
STATE_NAMES = {State.IDLE: "idle", State.RECORDING: "recording", State.TRANSCRIBING: "transcribing"}


def control_emacs_server(name: str | None) -> str | None:
    """The Emacs server a control start asks for, as emacsclient's -s takes
    it. name is compared with the servers TalkType finds itself
    (emacs_candidates(), the config's emacs_socket alone if set), never run
    or opened; None takes the first that answers. ValueError, with a reason
    for the echo area, if there is none."""
    if name is None:
        found, socket, tried = emacs_server(lambda pid, socket: True)
        if not found:
            raise ValueError("no Emacs server found (tried " + ", ".join(tried) + ")")
        return socket
    dirs = emacs_socket_dirs()
    wanted = emacssocket.resolve(name, dirs)
    for candidate in emacs_candidates():
        if emacssocket.resolve(candidate, dirs) == wanted:
            if emacs_server_pid(candidate) is None:
                raise ValueError(f"the Emacs server {emacssocket.name(candidate)} does not answer")
            return candidate
    raise ValueError(
        "not an Emacs server TalkType knows; set emacs_socket in config.yaml"
    )


def control_command(request: dict) -> dict:
    """Answer one control request (control.Server's handler, on its own
    thread): start, stop, toggle or status, with the record key's rules.

    A start with emacs fixes the route to that Emacs server; nothing asks
    X for a window. Refused while a recording or its transcription runs.
    """
    global state, emacs_socket_used, emacs_frame, control_emacs
    cmd = request["cmd"]
    if cmd == "status":
        return {"ok": True, "state": STATE_NAMES.get(state, "idle")}
    if recording_actions is None:
        return {"ok": False, "error": "not ready yet"}
    if cmd == "toggle":
        cmd = "stop" if state == State.RECORDING else "start"
    if cmd == "stop":
        with state_lock:
            if state != State.RECORDING:
                return {"ok": False, "error": f"not recording ({STATE_NAMES.get(state)})"}
            recording_actions[1]()
        return {"ok": True, "state": "transcribing"}
    # start. The server is looked up before the lock: emacsclient may take
    # its time, and the key must not wait for it.
    emacs = bool(request.get("emacs"))
    server = None
    if emacs:
        try:
            server = control_emacs_server(request.get("emacs_socket"))
        except ValueError as error:
            return {"ok": False, "error": str(error)}
    with state_lock:
        if state != State.IDLE:
            return {"ok": False, "error": f"busy ({STATE_NAMES.get(state)})"}
        refused = credit_refusal()
        if refused:
            beep_error()
            show_status("❌ CREDIT", refused)
            return {"ok": False, "error": f"credit: {refused}"}
        if emacs:
            emacs_socket_used, emacs_frame = server, None
        try:
            recording_actions[0](emacs)
        except Exception as error:
            # The microphone or the engine failed: the key would leave the
            # same state; here the caller is told and the next start works.
            state = State.IDLE
            control_emacs = False
            return {"ok": False, "error": f"cannot start recording: {type(error).__name__}"}
    return {"ok": True, "state": "recording", "route": "emacs" if emacs else "auto"}


def start_control_server():
    """Listen on the control socket; None, with a line saying why, if it
    can't (no runtime directory, another TalkType's socket)."""
    path = control.socket_path()
    if path is None:
        print("Control socket: off (no $XDG_RUNTIME_DIR)")
        return None
    try:
        server = control.Server(path, control_command)
    except control.ControlError as error:
        print(f"Control socket: off ({error})")
        return None
    atexit.register(server.close)
    return server


def run_key_listener(on_press, on_release) -> str | None:
    """Listen for the keys until the listener ends. None when it did, else
    why the record key can't be grabbed (no X, a listener that failed)."""
    if keyboard is None:
        return KEYBOARD_ERROR
    try:
        with keyboard.Listener(on_press=on_press, on_release=on_release) as listener:
            listener.join()
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return None


def wait_for_control():
    """Without a record key the control socket is all there is: wait for it
    (Ctrl+C ends, as with the listener)."""
    while True:
        time.sleep(3600)


def resolve_engines(failed: dict[str, str] | None = None) -> str | None:
    """Run on installed engines, falling back from ones whose extra is missing.

    Sets config.stream_engine and config.final_engine and returns the warning
    about a fallback; exits when not even faster-whisper is installed.
    Called again with the engines that failed to load, it decides from the
    configured engines once more.
    """
    if config.api:
        if config.final_engine is None:
            config.final_engine = "whisper"
        return None
    if not hasattr(config, "configured_engines"):
        config.configured_engines = (config.stream_engine, config.final_engine)
    stream_engine, final_engine = config.configured_engines
    # The variable can be checked now; the command runs on first use (a
    # password store may still be locked at start), so it counts as a key.
    env = getattr(config, "api_key_env", None)
    command = getattr(config, "api_key_command", None)
    has_key = bool(isinstance(command, str) and command.strip()) or bool(
        env and os.environ.get(env, "").strip()
    )
    choice = engines.choose(
        config.stream, stream_engine, final_engine, failed=failed, api_url=api_endpoint(),
        api_key=has_key,
    )
    if choice.error:
        sys.exit(choice.error)
    config.stream_engine, config.final_engine = choice.stream_engine, choice.final_engine
    return choice.warning


def engines_in_use() -> capabilities.Setup | None:
    """The engines the started config writes with, as capabilities sees
    them (for the language line); None if they can't be told."""
    try:
        api = getattr(config, "api", None)
        if api:
            entry = capabilities.for_api(api)
            return capabilities.Setup(None, entry, entry, config.language)
        stream = None
        if config.stream:
            stream = capabilities.entry(config.stream_engine, {}, api_endpoint())
        final = None
        if not (config.stream and config.stream_engine in engines.NATIVE):
            final = capabilities.entry(
                config.final_engine or "whisper", {}, api_endpoint()
            )
        return capabilities.Setup(
            stream,
            final,
            # As capabilities_for: the API retries with final_engine api.
            capabilities.for_api(api_endpoint())
            if config.final_engine == "api"
            else capabilities.ENTRIES["whisper"],
            config.language,
        )
    except (AttributeError, KeyError):
        return None


def language_line() -> str:
    """`Language: de (...)`: the language in use, whether talktype-profile
    set it, and what it does with these engines (#139)."""
    language = getattr(config, "language", None) or None
    # --language given on the command line wins over language.yaml.
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--language", "-l")
    flag = early.parse_known_args(sys.argv[1:])[0].language is not None
    overridden = language_override is not None and not flag
    return languages.line(
        engines_in_use(), language, overridden, bool(getattr(config, "numbers", True))
    )


def print_banner(engine_warning: str | None = None):
    """The start-up lines; an engine fallback is warned about with the error beep."""
    print("TalkType - Voice Typing for Your Terminal")
    print("=" * 45)
    print(f"System: {SYSTEM}")
    if active_profile:
        print(f"Profile: {active_profile}")
    if problem := credit_profile_problem():
        print(f"Warning: {problem}")
    print(language_line())
    if config.final_engine == "api" and not config.api:
        url = api_endpoint()
        # transcribe_api sends a model only to OpenAI-compatible endpoints.
        model = f"{getattr(config, 'api_model', None) or 'whisper-1'} " if is_openai_api(url) else ""
        if deepgram.is_deepgram(url):
            model = f"{getattr(config, 'api_model', None) or deepgram.DEFAULT_MODEL} "
        if elevenlabs.is_elevenlabs(url):
            model = f"{getattr(config, 'api_model', None) or elevenlabs.BATCH_MODEL} "
        if speechmatics.is_speechmatics(url):
            model = f"{getattr(config, 'api_model', None) or speechmatics.DEFAULT_MODEL} "
        where = f"API {model}({redacted(url)})"
        if config.stream and config.stream_engine == "nemotron":
            # Nemotron's finish stays the final pass; the API doesn't correct it.
            print(f"Retry and recordings Nemotron heard no words in: {where}")
        elif config.stream and config.stream_engine in engines.CLOUD:
            print(f"Retry and recordings the stream wrote nothing for: {where}")
        else:
            print(f"Final pass and retry: {where}")
    if not verbatim():
        print(verbatim_line())
    if api_prompt():
        print(prompt_line())
    if getattr(config, "api_vocabulary", False):
        realtime_streams = config.stream and config.stream_engine in engines.CLOUD
        if realtime_streams and config.stream_engine == "mistral-realtime":
            print(mistral_vocabulary_line(api_vocabulary_terms()))
        elif realtime_streams and config.stream_engine == "deepgram-realtime":
            print(deepgram_vocabulary_line("Realtime vocabulary", api_vocabulary_terms()))
        elif realtime_streams and config.stream_engine == "elevenlabs-realtime":
            terms = api_vocabulary_terms()
            print(elevenlabs_vocabulary_line("Realtime vocabulary", terms, elevenlabs.keyterms_that_fit(terms)))
        elif realtime_streams and config.stream_engine == "gemini-realtime":
            print(gemini_vocabulary_line(api_vocabulary_terms()))
        elif realtime_streams and config.stream_engine == "speechmatics-realtime":
            print(
                speechmatics_vocabulary_line(
                    "Realtime vocabulary",
                    api_vocabulary_terms(),
                    speechmatics.effective_model(config.speechmatics_realtime_model, config.language),
                )
            )
        elif realtime_streams and config.stream_engine == "soniox-realtime":
            print(soniox_vocabulary_line(api_vocabulary_terms()))
        elif realtime_streams and config.stream_engine == "assemblyai-realtime":
            print(assemblyai_vocabulary_line(api_vocabulary_terms()))
        elif realtime_streams and config.stream_engine == "gladia-realtime":
            print(gladia_vocabulary_line(api_vocabulary_terms()))
        elif realtime_streams:
            print(realtime_vocabulary_line(api_vocabulary_terms()))
        if uses_api_after_stop():
            print(api_vocabulary_line(api_endpoint(), api_vocabulary_terms()))
        elif not realtime_streams:
            print("API vocabulary: on, but no API is in use (mode api or final_engine api)")
    if config.stream and config.stream_engine == "nemotron":
        print("Streaming: types while you speak (nemotron, each chunk decoded once)")
    elif config.stream and config.stream_engine == "openai-realtime":
        print(
            f"Streaming: types while you speak (openai-realtime, {config.realtime_model} "
            f"at {redacted(config.realtime_url)})"
        )
    elif config.stream and config.stream_engine == "mistral-realtime":
        print(
            f"Streaming: types while you speak (mistral-realtime, {config.mistral_realtime_model} "
            f"at {redacted(config.mistral_realtime_url)}, delay {config.mistral_realtime_delay_ms} ms)"
        )
    elif config.stream and config.stream_engine == "deepgram-realtime":
        print(
            f"Streaming: types while you speak (deepgram-realtime, {config.deepgram_realtime_model} "
            f"at {redacted(config.deepgram_realtime_url)})"
        )
    elif config.stream and config.stream_engine == "elevenlabs-realtime":
        print(
            f"Streaming: types while you speak (elevenlabs-realtime, {config.elevenlabs_realtime_model} "
            f"at {redacted(config.elevenlabs_realtime_url)})"
        )
    elif config.stream and config.stream_engine == "gemini-realtime":
        # The URL without its query: the key is sent there.
        print(
            f"Streaming: types while you speak (gemini-realtime, {config.gemini_realtime_model} "
            f"at {redacted(config.gemini_realtime_url)})"
        )
        if gemini.too_long(config.max_s):
            print(
                f"⚠️  gemini-realtime sessions last at most {gemini.SESSION_LIMIT_S // 60} minutes: "
                f"set recording.max_s to at most {gemini.SESSION_LIMIT_S - gemini.SESSION_MARGIN_S} (now "
                f"{'0, no limit' if not config.max_s else f'{config.max_s:g}'})"
            )
    elif config.stream and config.stream_engine == "speechmatics-realtime":
        running = speechmatics.effective_model(config.speechmatics_realtime_model, config.language)
        model = running
        if running != config.speechmatics_realtime_model:
            model += f" (not {config.speechmatics_realtime_model}: no language set)"
        delay = (
            "multilingual, no max_delay"
            if speechmatics.multilingual(running)
            else f"max_delay {config.speechmatics_max_delay:g} s"
        )
        print(
            f"Streaming: types while you speak (speechmatics-realtime, {model} "
            f"at {redacted(config.speechmatics_realtime_url)}, {delay})"
        )
    elif config.stream and config.stream_engine == "soniox-realtime":
        print(
            f"Streaming: types while you speak (soniox-realtime, {config.soniox_realtime_model} "
            f"at {redacted(config.soniox_realtime_url)})"
        )
    elif config.stream and config.stream_engine == "assemblyai-realtime":
        print(
            f"Streaming: types while you speak (assemblyai-realtime, {config.assemblyai_realtime_model} "
            f"at {redacted(config.assemblyai_realtime_url)})"
        )
    elif config.stream and config.stream_engine == "gladia-realtime":
        print(
            f"Streaming: types while you speak (gladia-realtime, {config.gladia_realtime_model} "
            f"at {redacted(config.gladia_realtime_url)})"
        )
    elif config.stream:
        print(f"Streaming: types while you speak, every {config.stream_interval:g} s ({config.stream_engine})")
    warn_engines(engine_warning)


def warn_engines(warning: str | None):
    """Print the lines of an engine warning not printed yet; beep only once."""
    lines = [line for line in (warning or "").splitlines() if line not in engine_notes_shown]
    if not lines:
        return
    first = not engine_notes_shown
    engine_notes_shown.update(lines)
    print("Warning: " + "\n".join(lines), flush=True)
    if first:
        beep_error()


def main():
    global config, history, replacer, numbers, api_key

    # Also before the lock: talktype.cli runs it without this module, this is
    # for `python -m talktype.app` and an old entry point (#263).
    from talktype import cli
    if cli.wants_file(sys.argv[1:]):
        sys.exit(cli.main())

    # Before the instance lock, so it also works while TalkType is running.
    if "--which-key" in sys.argv[1:] and parse_args().which_key:
        sys.exit(run_which_key())

    # Ensure single instance
    lock_fd = acquire_instance_lock()
    atexit.register(lambda: lock_fd.close())

    wants_help = any(arg in ("-h", "--help") for arg in sys.argv[1:])
    # Check for first run or --setup flag. The wizard needs a terminal, so it
    # is skipped for --help and when started without one (e.g. by systemd).
    first_run = not CONFIG_PATH.exists() and sys.stdin.isatty() and not wants_help
    if "--setup" in sys.argv or first_run:
        try:
            from talktype.setup_wizard import run_wizard
            result = run_wizard()
            # run_wizard returns (config, should_run)
            if isinstance(result, tuple):
                _, should_run = result
                if not should_run:
                    sys.exit(0)
        except ImportError:
            print("Setup wizard not available. Using defaults.")
        except KeyboardInterrupt:
            print("\nSetup cancelled.")
            sys.exit(0)

    config = parse_args()
    if config.stream and config.api:
        print("Streaming needs the local model; ignoring --stream with --api.")
        config.stream = False
    engine_warning = resolve_engines()
    history = TranscriptionHistory(max_entries=config.history_limit)
    replacer = build_replacer(config)
    numbers = numerals.Numerals(config.language, config.numbers)
    api_key = apikey.ApiKey(config.api_key_env, config.api_key_command)

    print_banner(engine_warning)
    # A low provider balance is warned about once the network answers (#138).
    usage.warn_at_start(getattr(config, "usage", {}), lambda line: print(f"Warning: {line}", flush=True))
    check_dependencies()
    load_whisper_model()

    if keyboard is None:
        # No X display to grab keys on (Wayland, #274): the record key is
        # off, Emacs and talktype-ctl start dictations through the socket.
        print(f"Warning: {RECORD_KEY_UNAVAILABLE} ({KEYBOARD_ERROR})")
        combined_handler = combined_release = None
        create_hotkey_handler(None, RecordKey(config.record_mode, config.hold_ms / 1000))
    else:
        hotkey = get_hotkey(config.hotkey)
        recovery_key = get_hotkey(config.recovery_hotkey)
        retry_key = get_hotkey(config.retry_hotkey)
        undo_key = get_hotkey(config.undo_hotkey)
        combined_handler, combined_release = create_listener_handlers(
            hotkey, recovery_key, retry_key, undo_key
        )
    control_server = start_control_server()
    if keyboard is None and control_server is None:
        sys.exit("No record key and no control socket: nothing can start a dictation.")
    set_terminal_title("TalkType - Ready")

    if config.minimal:
        show_status("● READY", record_prompt(config))
    else:
        if keyboard is None:
            print("\nReady: start a dictation with talktype-dictate in Emacs or talktype-ctl toggle.")
        else:
            print(f"\n{ready_message(config)}")
        print("Press Ctrl+C to exit.\n")

    # Use signal handler for clean Ctrl+C exit
    import signal
    def signal_handler(sig, frame):
        print("\nBye!")
        sys.exit(0)
    signal.signal(signal.SIGINT, signal_handler)

    problem = run_key_listener(combined_handler, combined_release)
    if problem is not None:
        if control_server is None:
            sys.exit(f"Record key failed: {problem}")
        if keyboard is not None:
            print(f"Warning: {RECORD_KEY_UNAVAILABLE} ({problem})", flush=True)
        wait_for_control()


if __name__ == "__main__":
    main()
