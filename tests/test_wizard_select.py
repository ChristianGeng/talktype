"""The wizard's menus work with the installed beaupy, 3.x or 4.x (#74).

Each test runs setup_wizard.select_option in a child process on a
pseudo-terminal and types keys into it, so the real beaupy draws the menu
and reads the keys. CI runs this file with beaupy 4 and again with
``--with 'beaupy<4'``; TALKTYPE_EXPECT_BEAUPY (the major version) makes
sure each run got the beaupy it meant to test.
"""

import os
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "setup_wizard imports pynput, which needs an X display",
        allow_module_level=True,
    )

pty = pytest.importorskip("pty")  # Unix only

ROOT = Path(__file__).resolve().parent.parent

DOWN = b"\x1b[B"
ENTER = b"\r"
CTRL_C = b"\x03"
ESC = b"\x1b"

CHILD = """
import sys
import setup_wizard as sw
try:
    choice = sw.select_option("Pick one:", ["alpha", "beta", "gamma"], int(sys.argv[1]))
    print(f"RESULT={choice}", flush=True)
except KeyboardInterrupt:
    print("RESULT=interrupt", flush=True)
"""


def read_until(fd, needle, timeout):
    """Read from fd until needle shows up or timeout passes."""
    out = b""
    deadline = time.monotonic() + timeout
    while needle not in out and time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # the child closed the terminal
                break
            if not chunk:
                break
            out += chunk
    return out


def pick(keys, cursor_index=0):
    """Type keys into select_option; return what it printed after RESULT=."""
    primary, secondary = pty.openpty()
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(cursor_index)],
        stdin=secondary,
        stdout=secondary,
        stderr=secondary,
        cwd=ROOT,
        close_fds=True,
        # The pseudo-terminal understands cursor moves whatever TERM the
        # tests run with; with TERM=dumb rich would not draw the menu.
        env={**os.environ, "TERM": "xterm-256color"},
    )
    os.close(secondary)
    try:
        # The last option is drawn once the menu reads keys.
        out = read_until(primary, b"gamma", 30)
        assert b"gamma" in out, out.decode(errors="replace")
        time.sleep(0.3)
        # One write: yakh switches the terminal to raw mode for each read,
        # which flushes input that arrived between reads (TCSAFLUSH). Keys
        # read together are split up and handed out one by one.
        os.write(primary, b"".join(keys))
        out += read_until(primary, b"RESULT=", 10)
        out += read_until(primary, b"\n", 2)
        child.wait(10)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        os.close(primary)
    text = out.decode(errors="replace")
    assert child.returncode == 0, text
    assert "RESULT=" in text, text
    return text.split("RESULT=", 1)[1].split()[0]


def test_enter_returns_the_index_under_the_cursor():
    assert pick([DOWN, ENTER]) == "1"


def test_cursor_index_preselects_an_option():
    assert pick([ENTER], cursor_index=2) == "2"


def test_ctrl_c_raises_keyboard_interrupt():
    assert pick([CTRL_C]) == "interrupt"


def test_escape_raises_keyboard_interrupt():
    assert pick([ESC]) == "interrupt"


def test_runs_the_expected_beaupy():
    expected = os.environ.get("TALKTYPE_EXPECT_BEAUPY")
    if not expected:
        pytest.skip("TALKTYPE_EXPECT_BEAUPY not set")
    version = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.metadata as m; print(m.version('beaupy'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert version.split(".")[0] == expected, version
