"""The engine modules import without the desktop app (#100).

Another app should be able to use TalkType's streaming pieces without an X
display and without pynput or sounddevice. The package's __init__.py stays
empty for that, and these modules must not import the app. Each import runs
in a fresh interpreter without DISPLAY, since this test process may have
loaded the app already.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

DESKTOP = ("pynput", "sounddevice", "Xlib", "pyautogui", "talktype.app")

ENGINE = (
    "talktype",
    "talktype.streaming",
    "talktype.nemotron",
    "talktype.parakeet",
    "talktype.engines",
    "talktype.numerals",
    "talktype.replacements",
    "talktype.realtime",
    "talktype.mistral_realtime",
    "talktype.deepgram",
    "talktype.elevenlabs",
    "talktype.capabilities",
    # The README table generator (#140).
    "talktype.comparison",
    # talktype-profile runs beside a running TalkType (#125).
    "talktype.profile_cli",
    # talktype-usage too (#138).
    "talktype.balance",
    "talktype.usage",
    # talktype-profile language (#139).
    "talktype.language",
    # usage.load_config resolves providers for them too (#130).
    "talktype.providers",
    # Shell completion reads the `talktype` options without the app (#267).
    "talktype.cli",
    "talktype.completion",
    # talktype --file runs without the app (#263).
    "talktype.transcribe_file",
)


@pytest.mark.parametrize("module", ENGINE)
def test_importing_does_not_load_the_desktop_app(module):
    env = {
        k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")
    }
    code = (
        f"import sys, {module}\n"
        f"desktop = {DESKTOP!r}\n"
        "print(sorted(d for d in desktop for m in sys.modules"
        " if m == d or m.startswith(d + '.')))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
