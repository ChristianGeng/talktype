"""The app releases modifiers left down on the XTEST keyboard (#151).

In #151 Alt stayed down on "Virtual core XTEST keyboard", the device
xdotool types with, and every key the user pressed became Alt+key. On
fakes of xinput, xmodmap and xdotool; and, where Xvfb, xinput and xdotool
are installed, on an X server of the test's own, never the desktop's.
"""

import os
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

from talktype import modifiers

XMODMAP_PM = """xmodmap:  up to 4 keys per modifier, (keycodes in parentheses):

shift       Shift_L (0x32),  Shift_R (0x3e)
lock        Caps_Lock (0x42)
control     Control_L (0x25),  Control_R (0x69)
mod1        Alt_L (0x40),  Alt_R (0x6c),  Meta_L (0xcd)
mod2        Num_Lock (0x4d)
mod3
mod4        Super_L (0x85),  Super_R (0x86),  Super_L (0xce),  Hyper_L (0xcf)
mod5        ISO_Level3_Shift (0x5c),  Mode_switch (0xcb)
"""

QUERY_STATE = """1 class :
KeyClass
\tkey[0]=up
\tkey[37]=up
\tkey[38]=down
\tkey[64]=down
\tkey[65]=up
"""


if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402


LISTING = """\u23a1 Virtual core pointer                    \tid=2\t[master pointer  (3)]
\u23a3 Virtual core keyboard                   \tid=3\t[master keyboard (2)]
    \u21b3 Virtual core XTEST keyboard             \tid=5\t[slave  keyboard (3)]
    \u21b3 AT Translated Set 2 keyboard            \tid=13\t[slave  keyboard (3)]
"""


class X:
    """Fake xinput, xmodmap and xdotool, with the timeout of every call."""

    def __init__(self):
        self.state = QUERY_STATE
        self.xmodmap = XMODMAP_PM
        self.listing = LISTING
        self.physical = {}  # device id → keys down there, as query-state shows them
        self.calls = []
        self.hang = ()

    def check_output(self, cmd, **kw):
        self.calls.append((cmd, kw.get("timeout")))
        if cmd[0] in self.hang:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        if cmd[:2] == ["xinput", "--list"]:
            return self.listing.encode()
        if cmd[0] == "xinput" and cmd[2] == modifiers.XTEST_KEYBOARD:
            return self.state.encode()
        if cmd[0] == "xinput":
            return self.physical.get(cmd[2], "1 class :\nKeyClass\n").encode()
        if cmd[0] == "xmodmap":
            return self.xmodmap.encode()
        raise AssertionError(cmd)

    def run(self, cmd, **kw):
        self.calls.append((cmd, kw.get("timeout")))
        if cmd[1] in self.hang:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return SimpleNamespace(returncode=0)

    def keyups(self):
        return [cmd for cmd, _ in self.calls if cmd[:2] == ["xdotool", "keyup"]]


@pytest.fixture
def x(monkeypatch):
    fake = X()
    monkeypatch.setattr(t, "SYSTEM", "Linux")
    monkeypatch.setattr(t, "XINPUT", "xinput")
    monkeypatch.setattr(t, "XMODMAP", "xmodmap")
    monkeypatch.setattr(t, "_modifier_keys", None)
    monkeypatch.setattr(t.subprocess, "check_output", fake.check_output)
    monkeypatch.setattr(t.subprocess, "run", fake.run)
    return fake


def test_a_stuck_alt_is_released_and_logged(x, capsys):
    t.release_stuck_modifiers()
    assert x.keyups() == [["xdotool", "keyup", "64"]]  # not "a" (38): no modifier
    assert "[keys] released stuck modifier Alt_L (keycode 64)" in capsys.readouterr().out


def test_the_xtest_keyboard_is_read_first(x):
    t.release_stuck_modifiers()
    queried = [cmd for cmd, _ in x.calls if cmd[0] == "xinput"]
    assert queried == [
        ["xinput", "--query-state", "Virtual core XTEST keyboard"],
        ["xinput", "--list", "--short"],
        ["xinput", "--query-state", "13"],  # the physical keyboard, not XTEST (5)
    ]


def test_a_modifier_the_user_holds_stays_down(x, capsys):
    """Claude review: --clearmodifiers presses a held Alt back on XTEST;
    while the finger is still on it, the other keyboard has it down too."""
    x.physical = {"13": "1 class :\nKeyClass\n\tkey[64]=down\n"}
    t.release_stuck_modifiers()
    assert x.keyups() == []
    assert "released" not in capsys.readouterr().out


def test_only_the_modifiers_the_user_lets_go_are_released(x):
    x.state = QUERY_STATE + "\tkey[37]=down\n"  # Alt_L and Control_L on XTEST
    x.physical = {"13": "1 class :\nKeyClass\n\tkey[37]=down\n"}  # Ctrl held
    t.release_stuck_modifiers()
    assert x.keyups() == [["xdotool", "keyup", "64"]]


def test_a_keyboard_that_cannot_be_read_holds_nothing(x, monkeypatch):
    x.physical = {"13": None}
    real = x.check_output

    def check_output(cmd, **kw):
        if cmd[-1] == "13":
            raise subprocess.CalledProcessError(1, cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(t.subprocess, "check_output", check_output)
    t.release_stuck_modifiers()
    assert x.keyups() == [["xdotool", "keyup", "64"]]


def test_nothing_down_releases_nothing(x):
    x.state = "1 class :\nKeyClass\n\tkey[64]=up\n"
    t.release_stuck_modifiers()
    assert x.keyups() == []
    assert [cmd[0] for cmd, _ in x.calls] == ["xinput"]  # xmodmap not needed


def test_every_call_has_the_x_timeout(x):
    t.release_stuck_modifiers()
    assert {timeout for _, timeout in x.calls} == {t.X_TIMEOUT_S}


def test_without_xinput_nothing_is_checked(x, monkeypatch):
    monkeypatch.setattr(t, "XINPUT", None)
    t.release_stuck_modifiers()
    assert x.calls == []


def test_without_xmodmap_the_fallback_keys_count(x, monkeypatch):
    monkeypatch.setattr(t, "XMODMAP", None)
    t.release_stuck_modifiers()
    assert x.keyups() == [["xdotool", "keyup", "64"]]


def test_xmodmap_is_read_once(x):
    t.release_stuck_modifiers()
    t.release_stuck_modifiers()
    assert [cmd[0] for cmd, _ in x.calls].count("xmodmap") == 1


@pytest.mark.parametrize("hung", ["xinput", "xmodmap", "keyup"])
def test_x_not_answering_is_logged_not_raised(x, capsys, hung):
    x.hang = (hung,)
    t.release_stuck_modifiers()  # no exception: the keys went out already
    assert "stuck modifiers not checked" in capsys.readouterr().out


def test_without_an_xtest_device_nothing_happens(x, monkeypatch):
    def fail(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(t.subprocess, "check_output", fail)
    t.release_stuck_modifiers()
    assert x.keyups() == []


@pytest.mark.parametrize(
    "send",
    [
        lambda: t.type_text("hallo"),
        lambda: t.send_paste_keys(),
        lambda: t.paste_into_terminal("hallo"),
    ],
    ids=["type", "paste", "terminal-paste"],
)
def test_every_xdotool_type_and_key_is_followed_by_the_check(x, monkeypatch, send):
    monkeypatch.setattr(t, "target_window", None)
    monkeypatch.setattr(t, "is_terminal_window", lambda w: False)
    monkeypatch.setattr(t, "focus_left", lambda w: False)
    monkeypatch.setattr(t.pyperclip, "copy", lambda text: None)
    monkeypatch.setattr(t, "time", SimpleNamespace(sleep=lambda s: None))
    send()
    names = [cmd[0] if cmd[0] != "xdotool" else cmd[1] for cmd, _ in x.calls]
    # Before the paste keys, the #194 wait asks xinput what the user holds.
    names = names[next(i for i, n in enumerate(names) if n in ("type", "key")):]
    assert names[0] in ("type", "key")
    assert names[1:3] == ["xinput", "xmodmap"]
    assert names[-1] == "keyup"


def test_the_check_follows_an_xdotool_that_timed_out(x, monkeypatch):
    """subprocess.run kills the xdotool that timed out, maybe with Alt down."""
    x.hang = ("type",)
    with pytest.raises(t.XTimeout):
        t.type_text("hallo")
    assert x.keyups() == [["xdotool", "keyup", "64"]]


# === on an X server of the test's own ===


@pytest.fixture
def own_display(monkeypatch):
    """Xvfb on a display of its own, so no key reaches the desktop."""
    if not (shutil.which("Xvfb") and shutil.which("xinput") and shutil.which("xdotool")):
        pytest.skip("needs Xvfb, xinput and xdotool")
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-nolisten", "tcp"],
        pass_fds=(write,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    os.close(write)
    try:
        with os.fdopen(read) as pipe:
            display = ":" + pipe.readline().strip()
        monkeypatch.setenv("DISPLAY", display)
        yield display
    finally:
        server.terminate()
        server.wait(timeout=10)


def xtest_down():
    out = subprocess.check_output(
        ["xinput", "--query-state", modifiers.XTEST_KEYBOARD], timeout=5
    ).decode()
    return modifiers.keys_down(out)


def test_an_alt_held_on_xtest_is_released(own_display, monkeypatch, capsys):
    monkeypatch.setattr(t, "XINPUT", "xinput")
    monkeypatch.setattr(t, "XMODMAP", "xmodmap" if shutil.which("xmodmap") else None)
    monkeypatch.setattr(t, "_modifier_keys", None)
    # An XTEST client that holds Alt_L, as in #151; X releases its keys when it exits.
    holder = subprocess.Popen(["xdotool", "keydown", "Alt_L", "sleep", "10"])
    try:
        for _ in range(50):
            if 64 in xtest_down():
                break
            time.sleep(0.05)
        else:
            pytest.fail("xdotool did not hold Alt_L")
        t.release_stuck_modifiers()
        assert 64 not in xtest_down()
        assert "released stuck modifier Alt_L (keycode 64)" in capsys.readouterr().out
    finally:
        holder.kill()
        holder.wait()
