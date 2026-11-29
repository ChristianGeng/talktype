"""The X11 window helpers, fed recorded xprop and xdotool output.

subprocess.check_output and subprocess.run are fakes, so no window on the
desktop running the tests is read or focused. The outputs below were
recorded with xprop and xdotool against xterm, xclock and a GUI Emacs on an
xvfb-run display (no window manager, so no _NET_ACTIVE_WINDOW); the ones of
the other terminals are their known WM_CLASS values in xprop's format.
"""

import argparse
import os
import subprocess
from types import SimpleNamespace

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype as t  # noqa: E402

XTERM = b'WM_CLASS(STRING) = "xterm", "XTerm"\n'
XCLOCK = b'WM_CLASS(STRING) = "xclock", "XClock"\n'
EMACS = b'WM_CLASS(STRING) = "emacs", "Emacs"\n'
FIREFOX = b'WM_CLASS(STRING) = "Navigator", "firefox"\n'
KITTY = b'WM_CLASS(STRING) = "kitty", "kitty"\n'
GNOME_TERMINAL = b'WM_CLASS(STRING) = "gnome-terminal-server", "Gnome-terminal"\n'
URXVT = b'WM_CLASS(STRING) = "urxvt", "URxvt"\n'
NO_CLASS = b"WM_CLASS:  not found.\n"  # exit status 0
PID = b"_NET_WM_PID(CARDINAL) = 1980726\n"
NO_PID = b"_NET_WM_PID:  not found.\n"  # exit status 0
ACTIVE = b"2097164\n"  # xdotool getactivewindow
# xdotool getactivewindow, exit status 1, without an EWMH window manager or
# when _NET_ACTIVE_WINDOW is 0 (no window has the focus):
NO_EWMH = (
    "Your windowmanager claims not to support _NET_ACTIVE_WINDOW, so the "
    "attempt to query the active window aborted.\n"
    "xdo_get_active_window reported an error\n"
)
NO_FOCUS = (
    "XGetWindowProperty[_NET_ACTIVE_WINDOW] failed (code=1)\n"
    "xdo_get_active_window reported an error\n"
)
# xprop -id 0xdeadbeef WM_CLASS: exit status 1, the property name already on
# stdout, the X error on stderr.
BAD_WINDOW = subprocess.CalledProcessError(1, "xprop", output=b"WM_CLASS")
WINDOW = b"2097164"


def missing(cmd, **kw):
    raise FileNotFoundError(2, "No such file or directory", cmd[0])


def hanging(cmd, **kw):
    raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))


def failing(cmd, **kw):
    raise BAD_WINDOW


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(t, "SYSTEM", "Linux")


@pytest.fixture
def calls(monkeypatch, linux):
    """Every check_output and run call, as (argv, keyword arguments)."""
    log = []
    monkeypatch.setattr(
        t.subprocess, "check_output", lambda cmd, **kw: log.append((cmd, kw))
    )
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: log.append((cmd, kw)))
    return log


def xprop(monkeypatch, output):
    """check_output answers every call with output (or raises it)."""

    def check_output(cmd, **kw):
        if isinstance(output, BaseException):
            raise output
        if callable(output):
            return output(cmd, **kw)
        return output

    monkeypatch.setattr(t.subprocess, "check_output", check_output)


# === get_active_window ===


def test_active_window_is_the_id_without_the_newline(monkeypatch, calls):
    xprop(monkeypatch, ACTIVE)
    assert t.get_active_window() == WINDOW


@pytest.mark.parametrize("stderr", [NO_EWMH, NO_FOCUS])
def test_no_active_window_when_xdotool_fails(monkeypatch, linux, stderr):
    # check_output raises on exit status 1; xdotool printed nothing on stdout
    xprop(
        monkeypatch, subprocess.CalledProcessError(1, "xdotool", b"", stderr.encode())
    )
    assert t.get_active_window() is None


@pytest.mark.parametrize("fake", [missing, hanging], ids=["missing", "timeout"])
def test_no_active_window_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.get_active_window() is None


def test_focus_left_is_false_while_the_focus_is_unknown(monkeypatch, linux):
    xprop(monkeypatch, missing)
    assert not t.focus_left(WINDOW)


# === focus_window ===


def test_focus_window_activates_and_waits(calls):
    t.focus_window(WINDOW)
    assert [cmd for cmd, _ in calls] == [
        ["xdotool", "windowactivate", "--sync", WINDOW]
    ]


@pytest.mark.parametrize("window", [None, b""])
def test_focus_window_without_a_window_runs_nothing(calls, window):
    t.focus_window(window)
    assert calls == []


@pytest.mark.parametrize("fake", [missing, hanging], ids=["missing", "timeout"])
def test_focus_window_survives_xdotool_failing(monkeypatch, linux, fake):
    monkeypatch.setattr(t.subprocess, "run", fake)
    t.focus_window(WINDOW)  # no exception


# === is_terminal_window: substrings of the WM_CLASS names ===


@pytest.mark.parametrize(
    "output, terminal",
    [
        (XTERM, True),
        (URXVT, True),
        (KITTY, True),
        (GNOME_TERMINAL, True),  # "gnome-terminal" in "gnome-terminal-server"
        (b'WM_CLASS(STRING) = "st-256color", "st-256color"\n', True),
        (FIREFOX, False),  # "st" is in "WM_CLASS(STRING)", not in a name
        (XCLOCK, False),
        (EMACS, False),
        (NO_CLASS, False),
    ],
)
def test_terminal_by_wm_class(monkeypatch, linux, output, terminal):
    xprop(monkeypatch, output)
    assert t.is_terminal_window(WINDOW) is terminal


@pytest.mark.parametrize(
    "fake", [failing, missing, hanging], ids=["bad-window", "missing", "timeout"]
)
def test_no_terminal_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.is_terminal_window(WINDOW) is False


# === window_classes and PASTE_TERMINALS: exact names ===


@pytest.mark.parametrize(
    "output, classes",
    [
        (XTERM, ("xterm", "xterm")),
        (GNOME_TERMINAL, ("gnome-terminal-server", "gnome-terminal")),
        (FIREFOX, ("navigator", "firefox")),
        (NO_CLASS, ()),
    ],
)
def test_window_classes_are_the_quoted_names_in_lower_case(
    monkeypatch, linux, output, classes
):
    xprop(monkeypatch, output)
    assert t.window_classes(WINDOW) == classes


@pytest.mark.parametrize(
    "fake", [failing, missing, hanging], ids=["bad-window", "missing", "timeout"]
)
def test_no_window_classes_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.window_classes(WINDOW) == ()


@pytest.mark.parametrize(
    "output, terminal, paste_terminal",
    [
        (GNOME_TERMINAL, True, True),
        (b'WM_CLASS(STRING) = "foot", "foot"\n', False, True),
        (XTERM, True, False),  # no Ctrl+Shift+V paste
        (URXVT, True, False),
        (KITTY, True, False),  # its own route
        (b'WM_CLASS(STRING) = "steam", "Steam"\n', True, False),  # "st" in "steam", #113
    ],
)
def test_terminal_by_substring_paste_terminal_exactly(
    monkeypatch, linux, output, terminal, paste_terminal
):
    xprop(monkeypatch, output)
    assert t.is_terminal_window(WINDOW) is terminal
    assert (
        bool(t.PASTE_TERMINALS.intersection(t.window_classes(WINDOW))) is paste_terminal
    )


# === window_pid ===


def test_window_pid_reads_net_wm_pid(monkeypatch, calls):
    xprop(monkeypatch, PID)
    assert t.window_pid(WINDOW) == 1980726


@pytest.mark.parametrize(
    "fake",
    [NO_PID, BAD_WINDOW, missing, hanging],
    ids=["not-found", "bad-window", "missing", "timeout"],
)
def test_no_window_pid_without_net_wm_pid(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.window_pid(WINDOW) is None


def test_kitty_socket_gets_the_pid_of_the_focused_window(monkeypatch, linux):
    xprop(monkeypatch, PID)
    monkeypatch.setattr(t, "target_window", WINDOW)
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(kitty_socket="unix:/run/kitty-{kitty_pid}.sock"),
        raising=False,
    )
    assert t.kitty_socket() == "unix:/run/kitty-1980726.sock"


# === window_is_emacs ===


@pytest.mark.parametrize(
    "output, emacs", [(EMACS, True), (XTERM, False), (KITTY, False), (NO_CLASS, False)]
)
def test_emacs_frame_by_wm_class(monkeypatch, linux, output, emacs):
    xprop(monkeypatch, output)
    assert t.window_is_emacs(WINDOW) is emacs


@pytest.mark.parametrize(
    "fake", [failing, missing, hanging], ids=["bad-window", "missing", "timeout"]
)
def test_no_emacs_frame_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.window_is_emacs(WINDOW) is False


@pytest.mark.parametrize("system", ["Windows", "Darwin"])
def test_window_class_helpers_are_linux_only(monkeypatch, calls, system):
    monkeypatch.setattr(t, "SYSTEM", system)
    assert t.window_is_emacs(WINDOW) is False
    assert t.window_classes(WINDOW) == ()
    assert t.window_is_kitty(WINDOW) is False
    assert calls == []


# === kitty_reachable ===


@pytest.fixture
def kitty(monkeypatch, linux):
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(kitten="kitten", kitty_socket="unix:@kitty"),
        raising=False,
    )


@pytest.mark.parametrize("returncode, reachable", [(0, True), (1, False)])
def test_kitty_reachable_by_exit_status(monkeypatch, kitty, returncode, reachable):
    runs = []

    def run(cmd, **kw):
        runs.append((cmd, kw))
        return SimpleNamespace(returncode=returncode)

    monkeypatch.setattr(t.subprocess, "run", run)
    assert t.kitty_reachable() is reachable
    assert runs == [
        (
            ["kitten", "@", "--to", "unix:@kitty", "ls"],
            {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 2},
        )
    ]


@pytest.mark.parametrize("fake", [missing, hanging], ids=["missing", "timeout"])
def test_kitty_unreachable_without_an_answer(monkeypatch, kitty, fake):
    monkeypatch.setattr(t.subprocess, "run", fake)
    assert t.kitty_reachable() is False


# === no window has the focus ===


def test_helpers_given_no_window(calls):
    """get_active_window() is None when nothing has the focus; the helpers
    then answer without running xprop or xdotool."""
    t.focus_window(None)
    assert t.is_terminal_window(None) is False
    assert t.window_classes(None) == ()
    assert t.window_is_emacs(None) is False
    assert t.window_is_kitty(None) is False
    assert calls == []


def test_window_pid_given_no_window(monkeypatch, linux):
    # xprop -id None: subprocess refuses the argv before running anything
    monkeypatch.setattr(t.subprocess, "check_output", subprocess.check_output)
    assert t.window_pid(None) is None


# === every call is bounded ===


@pytest.mark.parametrize(
    "helper",
    [
        t.get_active_window,
        lambda: t.focus_window(WINDOW),
        lambda: t.is_terminal_window(WINDOW),
        lambda: t.window_classes(WINDOW),
        lambda: t.window_is_kitty(WINDOW),
        lambda: t.window_is_emacs(WINDOW),
        lambda: t.window_pid(WINDOW),
    ],
    ids=[
        "get_active_window",
        "focus_window",
        "is_terminal_window",
        "window_classes",
        "window_is_kitty",
        "window_is_emacs",
        "window_pid",
    ],
)
def test_every_x_call_has_a_timeout(calls, helper):
    """A hung X server or a window manager that never confirms
    windowactivate --sync must not block the caller for good."""
    helper()
    assert calls
    assert all(kw.get("timeout") == t.X_TIMEOUT for _, kw in calls)
