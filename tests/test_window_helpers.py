"""The X11 window helpers, fed recorded xprop and xdotool output.

subprocess.check_output and subprocess.run are fakes, so no window on the
desktop running the tests is read or focused. The outputs below were
recorded with xprop and xdotool against xterm, xclock and a GUI Emacs on an
xvfb-run display (no window manager, so no _NET_ACTIVE_WINDOW); the ones of
the other terminals are their known WM_CLASS values in xprop's format.
"""

import argparse
import os
import pathlib
import re
import subprocess
from types import SimpleNamespace

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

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


def test_no_active_window_without_xdotool(monkeypatch, linux):
    xprop(monkeypatch, missing)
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


def test_focus_window_survives_a_missing_xdotool(monkeypatch, linux):
    monkeypatch.setattr(t.subprocess, "run", missing)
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
        # PASTE_TERMINALS, by exact name
        (b'WM_CLASS(STRING) = "mate-terminal", "Mate-terminal"\n', True),
        (b'WM_CLASS(STRING) = "terminology", "terminology"\n', True),
        (b'WM_CLASS(STRING) = "lxterminal", "Lxterminal"\n', True),
        (b'WM_CLASS(STRING) = "foot", "foot"\n', True),
        # Ctrl+Shift+V terminals that matched only through the "st" accident
        (b'WM_CLASS(STRING) = "com.mitchellh.ghostty", "com.mitchellh.ghostty"\n', True),
        (b'WM_CLASS(STRING) = "org.gnome.Ptyxis", "Org.gnome.Ptyxis"\n', True),
        (b'WM_CLASS(STRING) = "qterminal", "qterminal"\n', True),
        (FIREFOX, False),  # "st" is in "WM_CLASS(STRING)", not in a name
        (XCLOCK, False),
        (EMACS, False),
        (NO_CLASS, False),
    ],
)
def test_terminal_by_wm_class(monkeypatch, linux, output, terminal):
    xprop(monkeypatch, output)
    assert t.is_terminal_window(WINDOW) is terminal


@pytest.mark.parametrize("fake", [failing, missing], ids=["bad-window", "missing"])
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


@pytest.mark.parametrize("fake", [failing, missing], ids=["bad-window", "missing"])
def test_no_window_classes_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.window_classes(WINDOW) == ()


@pytest.mark.parametrize(
    "output, terminal, paste_terminal",
    [
        (GNOME_TERMINAL, True, True),
        (b'WM_CLASS(STRING) = "foot", "foot"\n', True, True),
        (XTERM, True, False),  # no Ctrl+Shift+V paste
        (URXVT, True, False),
        (KITTY, True, False),  # its own route
        # "st" only exactly (#113)
        (b'WM_CLASS(STRING) = "steam", "Steam"\n', False, False),
        (b'WM_CLASS(STRING) = "postman", "Postman"\n', False, False),
        (b'WM_CLASS(STRING) = "st", "St"\n', True, True),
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
    [NO_PID, BAD_WINDOW, missing],
    ids=["not-found", "bad-window", "missing"],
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


# === window_is_kitty ===


@pytest.mark.parametrize(
    "output, kitty", [(KITTY, True), (XTERM, False), (EMACS, False), (NO_CLASS, False)]
)
def test_kitty_window_by_wm_class(monkeypatch, linux, output, kitty):
    xprop(monkeypatch, output)
    assert t.window_is_kitty(WINDOW) is kitty


@pytest.mark.parametrize("fake", [failing, missing], ids=["bad-window", "missing"])
def test_no_kitty_window_without_an_answer(monkeypatch, linux, fake):
    xprop(monkeypatch, fake)
    assert t.window_is_kitty(WINDOW) is False


# === window_is_emacs ===


@pytest.mark.parametrize(
    "output, emacs", [(EMACS, True), (XTERM, False), (KITTY, False), (NO_CLASS, False)]
)
def test_emacs_frame_by_wm_class(monkeypatch, linux, output, emacs):
    xprop(monkeypatch, output)
    assert t.window_is_emacs(WINDOW) is emacs


@pytest.mark.parametrize("fake", [failing, missing], ids=["bad-window", "missing"])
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
    assert t.window_pid(None) is None
    assert calls == []


# === an X server that doesn't answer (#117) ===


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
        lambda: t.focus_left(WINDOW),
    ],
    ids=[
        "get_active_window",
        "focus_window",
        "is_terminal_window",
        "window_classes",
        "window_is_kitty",
        "window_is_emacs",
        "window_pid",
        "focus_left",
    ],
)
def test_every_x_call_has_a_timeout(calls, helper):
    """A hung X server or a window manager that never confirms
    windowactivate --sync must not block the caller for good."""
    helper()
    assert calls
    assert all(kw.get("timeout") == t.X_TIMEOUT_S for _, kw in calls)


@pytest.mark.parametrize(
    "helper",
    [
        t.is_terminal_window,
        t.window_classes,
        t.window_is_kitty,
        t.window_is_emacs,
        t.window_pid,
    ],
    ids=[
        "is_terminal_window",
        "window_classes",
        "window_is_kitty",
        "window_is_emacs",
        "window_pid",
    ],
)
def test_a_hung_xprop_is_no_harmless_answer(monkeypatch, linux, helper):
    """Not "no terminal", "no PID" or "no Emacs": the caller must not guess."""
    xprop(monkeypatch, hanging)
    with pytest.raises(t.XTimeout):
        helper(WINDOW)


def test_kitty_socket_raises_when_xprop_hangs(monkeypatch, linux):
    xprop(monkeypatch, hanging)
    monkeypatch.setattr(t, "target_window", WINDOW)
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(kitty_socket="unix:/run/kitty-{kitty_pid}.sock"),
        raising=False,
    )
    with pytest.raises(t.XTimeout):
        t.kitty_socket()  # not kitty-None.sock


def test_no_active_window_when_xdotool_hangs(monkeypatch, linux):
    xprop(monkeypatch, hanging)
    assert t.get_active_window() is None


def test_focus_left_raises_when_xdotool_hangs(monkeypatch, linux):
    """Unknown because xdotool can't tell (no EWMH) is not left; unknown
    because it doesn't answer stops the keys, reported as X hanging."""
    xprop(monkeypatch, hanging)
    with pytest.raises(t.XTimeout):
        t.focus_left(WINDOW)


def test_focus_window_raises_when_the_window_manager_never_confirms(
    monkeypatch, linux
):
    monkeypatch.setattr(t.subprocess, "run", hanging)
    with pytest.raises(t.XTimeout):
        t.focus_window(WINDOW)


@pytest.fixture
def auto_route(monkeypatch, linux):
    monkeypatch.setattr(t, "show_status", lambda *a: None)
    monkeypatch.setattr(t, "target_window", WINDOW)
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            stream_output="auto",
            kitten="kitten",
            kitty_socket="unix:@kitty",
            emacs_socket=None,
        ),
        raising=False,
    )
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: 1980726)
    monkeypatch.setattr(t, "kitty_reachable", lambda: True)


def test_no_route_when_xprop_hangs(auto_route, monkeypatch, capsys):
    xprop(monkeypatch, hanging)
    shown = []
    monkeypatch.setattr(t, "show_status", lambda *a: shown.append(a))
    assert t.choose_route() == "none"
    # while recording, not only at the stop: a later result shows no TYPING
    assert shown == [("⚠️ X11", "No answer from X; the text is in the history")]
    assert "[stream] xprop WM_CLASS: no answer in 2 s; writing nothing" in capsys.readouterr().out


def test_an_emacs_frame_without_its_pid_in_time_gets_no_route(
    auto_route, monkeypatch
):
    """Not the emacs route, which takes a missing PID as the server's own
    frame (it may be another Emacs), and not keys, which are commands there."""

    def answer(cmd, **kw):
        if cmd[-1] == "_NET_WM_PID":
            hanging(cmd, **kw)
        return EMACS

    xprop(monkeypatch, answer)
    assert t.choose_route() == "none"


@pytest.mark.parametrize(
    "output, route",
    [(EMACS, "emacs"), (GNOME_TERMINAL, "terminal-paste"), (XTERM, "type-or-paste")],
)
def test_routes_with_xprop_answering(auto_route, monkeypatch, output, route):
    xprop(monkeypatch, lambda cmd, **kw: PID if cmd[-1] == "_NET_WM_PID" else output)
    assert t.choose_route() == route


def test_no_x_call_bypasses_the_timeout():
    """Every xdotool and xprop argv goes to x_output(), x_run() or x_keys(), so a new
    call can't block for good unnoticed (the helpers' tests cover only the
    helpers)."""
    source = pathlib.Path(t.__file__).read_text(encoding="utf-8")
    calls = re.findall(r"^.*\[\s*\"(?:xdotool|xprop)\".*$", source, re.M)
    assert calls  # the pattern still finds them
    bare = [line.strip() for line in calls if not re.search(r"\bx_(output|run|keys)\(", line)]
    assert bare == []


@pytest.mark.parametrize("socket", [None, 3])
def test_a_kitty_socket_that_is_no_text_is_still_unreachable(monkeypatch, linux, socket):
    """Only XTimeout passes through; a bad kitty_socket stays "no kitty"."""
    monkeypatch.setattr(
        t, "config", argparse.Namespace(kitten="kitten", kitty_socket=socket), raising=False
    )
    assert t.kitty_reachable() is False
    assert t.kitty_focused_window() == {}


# === The clipboard calls (#147): xclip through x_output() and x_run() ===


# The real one: tests/conftest.py replaces it before every test.
REAL_XCLIP_IN_USE = t.xclip_in_use


@pytest.mark.parametrize(
    "system, tools, wayland, bounded",
    [
        ("Linux", {"xclip"}, False, True),
        ("Linux", set(), False, False),  # pyperclip picks xsel or the like
        ("Linux", {"xclip", "wl-copy"}, True, False),  # pyperclip prefers wl-copy
        ("Linux", {"xclip"}, True, True),  # Wayland, but only XWayland's xclip
        ("Darwin", {"xclip"}, False, False),
    ],
)
def test_xclip_in_use(monkeypatch, system, tools, wayland, bounded):
    monkeypatch.setattr(t, "SYSTEM", system)
    monkeypatch.setattr(t.shutil, "which", lambda name: f"/usr/bin/{name}" if name in tools else None)
    if wayland:
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    else:
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert REAL_XCLIP_IN_USE() is bounded


@pytest.fixture
def xclip(monkeypatch, linux):
    """The bounded xclip path, with subprocess.run and check_output replaced."""
    monkeypatch.setattr(t, "xclip_in_use", lambda: True)
    monkeypatch.setattr(t, "_pending_clipboard", None)


def test_clipboard_copy_and_paste_are_bounded_xclip_calls(xclip, monkeypatch):
    seen = []

    def run(cmd, **kw):
        seen.append((cmd, kw))

    def output(cmd, **kw):
        seen.append((cmd, kw))
        return "grüße".encode()

    monkeypatch.setattr(t.subprocess, "run", run)
    monkeypatch.setattr(t.subprocess, "check_output", output)
    t.clipboard_copy("grüße")
    assert t.clipboard_paste() == "grüße"
    (copy, copy_kw), (paste, paste_kw) = seen
    assert copy == ["xclip", "-selection", "clipboard"]
    assert copy_kw["input"] == "grüße".encode()
    assert paste == ["xclip", "-selection", "clipboard", "-o"]
    assert copy_kw["timeout"] == paste_kw["timeout"] == t.X_TIMEOUT_S


def test_an_empty_clipboard_reads_as_empty_text(xclip, monkeypatch):
    """xclip -o exits 1 when nothing is selected; pyperclip gave ""."""

    def empty(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(t.subprocess, "check_output", empty)
    assert t.clipboard_paste() == ""


def test_a_hanging_xclip_is_an_xtimeout(xclip, monkeypatch):
    monkeypatch.setattr(t.subprocess, "run", hanging)
    monkeypatch.setattr(t.subprocess, "check_output", hanging)
    with pytest.raises(t.XTimeout, match="xclip copy"):
        t.clipboard_copy("text")
    with pytest.raises(t.XTimeout, match="xclip paste"):
        t.clipboard_paste()


def test_a_clipboard_owner_that_doesnt_answer_is_not_written_over(xclip, monkeypatch):
    """A hang is not "can't be read": the owner may hold the user's cut
    text, so the save raises and the restore waiting stays (#147)."""
    monkeypatch.setattr(t.subprocess, "check_output", hanging)
    monkeypatch.setattr(t, "_pending_clipboard", (5, "mine", "dictation"))
    with pytest.raises(t.XTimeout, match="xclip paste"):
        t.take_pending()
    assert t._pending_clipboard == (5, "mine", "dictation")
    with pytest.raises(t.XTimeout):
        t.save_clipboard("terminal-paste")
    assert t._pending_clipboard == (5, "mine", "dictation")


def test_a_paste_whose_clipboard_read_hangs_writes_nothing(xclip, monkeypatch):
    """The final paste stops before the copy, so the history keeps the text
    and the user's clipboard is left as it is."""
    copies = []
    monkeypatch.setattr(t.subprocess, "check_output", hanging)
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: copies.append(cmd))
    monkeypatch.setattr(t, "check_target", lambda: None)
    monkeypatch.setattr(t, "types_instead", lambda window, text: False)
    with pytest.raises(t.XTimeout):
        t.paste_now("dictation", restore_clipboard=True)
    assert copies == []


def join_restores():
    """Join the restore threads, the retries they start included."""
    while True:
        waiting = [
            thread for thread in t.threading.enumerate()
            if thread.name == t.CLIPBOARD_RESTORE_THREAD
        ]
        if not waiting:
            return
        for thread in waiting:
            thread.join(5)
            assert not thread.is_alive()


def test_a_restore_x_doesnt_answer_is_tried_again(xclip, monkeypatch):
    """The saved text survives a hang and is put back once X answers (#147)."""
    reads, copies = [], []

    def read(cmd, **kw):
        reads.append(cmd)
        if len(reads) == 1:
            hanging(cmd, **kw)
        return b"dictation"

    monkeypatch.setattr(t.subprocess, "check_output", read)
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: copies.append(kw["input"]))
    monkeypatch.setattr(t, "RESTORE_RETRY_S", 0)
    t.schedule_restore("mine", 0, pasted="dictation")
    join_restores()
    assert len(reads) == 2 and copies == [b"mine"]
    assert t._pending_clipboard is None


def test_a_restore_x_never_answers_stays_for_the_next_paste(xclip, monkeypatch):
    """After RESTORE_TRIES hangs the saved text still waits, so the next
    paste or session takes it over instead of losing it."""
    reads = []

    def read(cmd, **kw):
        reads.append(cmd)
        hanging(cmd, **kw)

    monkeypatch.setattr(t.subprocess, "check_output", read)
    monkeypatch.setattr(t.subprocess, "run", hanging)
    monkeypatch.setattr(t, "RESTORE_RETRY_S", 0)
    t.schedule_restore("mine", 0, pasted="dictation")
    join_restores()
    assert len(reads) == t.RESTORE_TRIES
    assert t._pending_clipboard[1:] == ("mine", "dictation")
    monkeypatch.setattr(t.subprocess, "check_output", lambda cmd, **kw: b"dictation")
    assert t.take_clipboard() == "mine"


def test_a_streamed_chunk_whose_copy_hangs_is_an_xtimeout(xclip, monkeypatch):
    """Not ClipboardUnavailable: typing instead would hang on X as well."""
    monkeypatch.setattr(t.subprocess, "run", hanging)
    with pytest.raises(t.XTimeout):
        t.paste_into_terminal("chunk")


def test_no_clipboard_call_bypasses_the_timeout():
    """xclip runs only through x_output() and x_run(), and the app calls
    pyperclip only in clipboard_copy() and clipboard_paste()."""
    source = pathlib.Path(t.__file__).read_text(encoding="utf-8")
    lines = [s.strip() for s in source.splitlines() if "XCLIP_CLIPBOARD" in s]
    assert lines
    bare = [
        s for s in lines
        if not s.startswith("XCLIP_CLIPBOARD =") and not re.search(r"\bx_(output|run)\(", s)
    ]
    assert bare == []
    others = [
        s.strip() for s in source.splitlines() if re.search(r"\bpyperclip\.(copy|paste)\(", s)
    ]
    assert others == ["pyperclip.copy(text)", "return pyperclip.paste()"]


def test_kitty_reachable_passes_an_x_timeout_on(monkeypatch, linux):
    xprop(monkeypatch, hanging)
    monkeypatch.setattr(t, "target_window", WINDOW)
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(kitten="kitten", kitty_socket="unix:/run/kitty-{kitty_pid}.sock"),
        raising=False,
    )
    with pytest.raises(t.XTimeout):
        t.kitty_reachable()
    with pytest.raises(t.XTimeout):
        t.kitty_focused_window()


# === the window taken when the recording starts ===


@pytest.fixture
def lost(monkeypatch, linux):
    monkeypatch.setattr(t, "show_status", lambda *a: None)
    monkeypatch.setattr(t, "target_window", None)
    monkeypatch.setattr(t, "target_lost", False)
    xprop(monkeypatch, hanging)
    t.take_target()


def test_take_target_tells_a_timeout_from_no_window(monkeypatch, linux):
    xprop(monkeypatch, hanging)
    t.take_target()
    assert (t.target_window, t.target_lost) == (None, True)
    xprop(monkeypatch, missing)  # no xdotool, or no EWMH
    t.take_target()
    assert (t.target_window, t.target_lost) == (None, False)
    xprop(monkeypatch, ACTIVE)
    t.take_target()
    assert (t.target_window, t.target_lost) == (WINDOW, False)


@pytest.mark.parametrize("mode", ["auto", "type", "paste", "kitty"])
def test_no_route_by_keys_when_the_window_was_lost(lost, monkeypatch, mode):
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(stream_output=mode, kitten="kitten", kitty_socket="unix:@kitty",
                           emacs_socket=None),
        raising=False,
    )
    monkeypatch.setattr(t, "emacs_route", lambda: None)
    assert t.choose_route() == "none"


def test_the_emacs_route_needs_no_window(lost, monkeypatch):
    monkeypatch.setattr(t, "config", argparse.Namespace(stream_output="emacs"), raising=False)
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: 42)
    assert t.choose_route() == "emacs"


def test_no_paste_when_the_window_was_lost(lost, monkeypatch):
    copied = []
    monkeypatch.setattr(t.pyperclip, "copy", copied.append)
    monkeypatch.setattr(t, "_last_paste_time", 0.0)
    with pytest.raises(t.XTimeout):
        t.paste_text(" hello")
    assert copied == []


def test_kitty_window_raises_when_xdotool_hangs(monkeypatch, linux):
    """A pane pinned (or an undo compared) with the X window unknown would
    write without knowing the focus, and never match after X recovers."""
    xprop(monkeypatch, hanging)
    monkeypatch.setattr(
        t, "config", argparse.Namespace(kitten="kitten"), raising=False
    )
    monkeypatch.setattr(t, "kitty_focused_window", lambda socket, timeout: {"id": 9})
    with pytest.raises(t.XTimeout):
        t.kitty_window("unix:@kitty")
    xprop(monkeypatch, missing)  # no EWMH: unknown, but no timeout
    assert t.kitty_window("unix:@kitty") == (None, "unix:@kitty", 9)
