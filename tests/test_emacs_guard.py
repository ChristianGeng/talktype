"""No keys into an Emacs, and its server found without config (#151).

The Doom daemon ran as `--fg-daemon=doom`; the systemd service had no
EMACS_SOCKET_NAME and the config no emacs_socket, so emacsclient found no
server, and auto typed the dictations into the Emacs frame, where keys
are commands. Here every window, process and emacsclient answer is a
fake: subprocess.run answers emacsclient per socket name and records
every other command, and paste_text, type_text and paste_into_terminal
record that keys would have gone out. tests/test_emacs_e2e.py does the
same against real Emacs daemons.
"""

import argparse
import os
import re
import socket as sockets
from types import SimpleNamespace

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

FRAME_PID = 369346  # the Doom daemon of the incident
OTHER_PID = 100  # an Emacs of its own on the default socket "server"


class Desktop:
    def __init__(self, socket_dir):
        self.socket_dir = socket_dir
        self.kind = "emacs"  # the target window: "emacs" frame, "kitty" or "firefox"
        self.frame = FRAME_PID  # the frame's _NET_WM_PID
        self.classes = ("emacs", "emacs")
        self.processes = []  # kitty's foreground processes
        self.environ = {}  # pid → environment, as /proc shows it
        self.cwd = {}  # pid → working directory, as /proc shows it
        self.paths = {}  # socket path → pid, where a name isn't enough
        self.begin = b"frame"  # what talktype-begin's expression returns
        self.servers = {}  # socket name → the pid of the Emacs listening there
        self.clients = []  # (socket, expression) of every emacsclient call
        self.keys = []  # everything that would have reached the window by keys
        self.shown = []
        self.beeps = []
        self.refuse = set()  # expressions Emacs answers with an error

    def sockets(self, *names):
        """Unix socket files in the socket directory, as Emacs leaves them."""
        os.makedirs(self.socket_dir, mode=0o700, exist_ok=True)
        for name in names:
            s = sockets.socket(sockets.AF_UNIX)
            s.bind(os.path.join(self.socket_dir, name))
            s.close()

    def run(self, cmd, **kw):
        if cmd[0] != "emacsclient":
            self.keys.append(cmd)
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        socket = cmd[2] if cmd[1] == "-s" else None
        expr = cmd[-1]
        self.clients.append((socket, expr))
        pid = self.paths.get(socket, self.servers.get(t.emacssocket.name(socket)))
        if pid is None or any(f in expr for f in self.refuse):
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"*ERROR*")
        out = str(pid).encode() if expr == "(emacs-pid)" else b"t"
        if "talktype-begin" in expr:
            out = self.begin
        return SimpleNamespace(returncode=0, stdout=out, stderr=b"")

    def tried(self):
        return [s for s, expr in self.clients if expr == "(emacs-pid)"]

    def calls(self):
        """The talktype.el calls, with the socket each went to."""
        return [
            (s, next(n for n in re.findall(r"talktype-[a-z-]+", expr) if n != "talktype-read-file"))
            for s, expr in self.clients
            if expr != "(emacs-pid)"
        ]


@pytest.fixture
def desk(monkeypatch, tmp_path):
    d = Desktop(str(tmp_path / "emacs"))
    config = argparse.Namespace(
        stream_output="auto", emacsclient="emacsclient", emacs_socket=None,
        kitten="kitten", kitty_socket="unix:@kitty", minimal=True, language="en",
        stream_interval=0.01, api=None, final_engine="whisper", hotkey="f9",
    )
    monkeypatch.setattr(t, "config", config, raising=False)
    monkeypatch.setattr(t, "SYSTEM", "Linux")
    monkeypatch.setattr(t, "target_window", b"0x1")
    monkeypatch.setattr(t, "active_window", lambda: b"0x1")
    monkeypatch.setattr(t, "emacs_socket_dirs", lambda: [d.socket_dir])
    monkeypatch.setattr(t, "window_is_emacs", lambda w: d.kind == "emacs")
    monkeypatch.setattr(t, "window_is_kitty", lambda w: d.kind == "kitty")
    monkeypatch.setattr(t, "window_pid", lambda w: d.frame)
    monkeypatch.setattr(t, "window_classes", lambda w: d.classes)
    monkeypatch.setattr(t, "kitty_reachable", lambda: True)
    monkeypatch.setattr(t, "kitty_foreground_processes", lambda: d.processes)
    monkeypatch.setattr(t, "kitty_window", lambda *a: (b"0x1", "unix:@kitty", 7))
    monkeypatch.setattr(t, "process_environ", lambda pid: d.environ.get(pid, {}))
    monkeypatch.setattr(t, "process_cwd", lambda pid: d.cwd.get(pid))
    monkeypatch.setattr(t.subprocess, "run", d.run)
    for name in ("paste_text", "type_text", "paste_into_terminal"):
        monkeypatch.setattr(
            t, name, lambda *a, _name=name, **kw: d.keys.append((_name,) + a)
        )
    monkeypatch.setattr(t, "show_status", lambda s, detail="": d.shown.append((s, detail)))
    monkeypatch.setattr(t, "beep_error", lambda: d.beeps.append("error"))
    monkeypatch.setattr(t, "beep_success", lambda: d.beeps.append("success"))
    monkeypatch.setattr(t, "set_terminal_title", lambda *a: None)
    return d


def session():
    return SimpleNamespace(
        route=None, emacs_open=False, error_beeped=False, wrote_any=False,
        kitty_window=None,
    )


def dictate(*chunks):
    live = session()
    for chunk in chunks:
        t.StreamingSession.write(live, chunk)
    t.StreamingSession.end(live)
    return live


# === 1. never keys into an Emacs ===


def test_the_incident_an_emacs_frame_without_its_server_gets_no_keys(desk, capsys):
    desk.sockets("doom")  # the daemon's socket, but the service doesn't look
    desk.socket_dir = "/nonexistent"  # as before #151: only the default
    live = dictate(" Hallo", " Welt")

    assert live.route == "none"
    assert desk.keys == []  # neither keystrokes nor Ctrl+V
    assert desk.tried() == [None]  # emacsclient's default, "server"
    assert desk.shown[0] == ("⚠️ NO EMACS SERVER", "tried server; set emacs_socket")
    out = capsys.readouterr().out
    assert "the window is an Emacs" in out
    assert "set transcription.emacs_socket" in out
    t.report_done(live, "Hallo Welt")
    assert desk.shown[-1] == ("⚠️ NOT WRITTEN", "tried server; set emacs_socket")
    assert desk.beeps == ["error"]


def test_an_emacs_frame_of_another_emacs_gets_no_keys(desk):
    desk.servers = {"server": OTHER_PID}  # answers, but isn't the frame's Emacs
    live = dictate(" Hallo")
    assert live.route == "none"
    assert desk.keys == []


def test_kitty_running_emacs_without_its_server_gets_no_keys(desk):
    desk.kind = "kitty"
    desk.processes = [{"pid": 200, "cmdline": ["emacs", "-nw"]}]
    desk.servers = {"server": OTHER_PID}
    live = dictate(" Hallo")
    assert live.route == "none"
    assert desk.keys == []  # kitty send-text would be keys in emacs -nw too


def test_kitty_running_a_shell_still_gets_send_text(desk):
    desk.kind = "kitty"
    desk.processes = [{"pid": 200, "cmdline": ["zsh"]}]
    live = dictate(" Hallo")
    assert live.route == "kitty"
    assert desk.tried() == []  # no Emacs, no server asked


def test_kitty_mode_never_pastes_into_an_emacs_frame(desk):
    t.config.stream_output = "kitty"
    live = dictate(" Hallo")
    assert live.route == "none"
    assert desk.keys == []


def test_kitty_mode_writes_into_an_emacs_frame_through_its_server(desk):
    t.config.stream_output = "kitty"
    desk.servers = {"server": FRAME_PID}
    live = dictate(" Hallo")
    assert live.route == "emacs"
    assert desk.keys == []


def test_emacs_mode_without_a_server_says_so(desk):
    t.config.stream_output = "emacs"
    desk.kind = "firefox"
    live = dictate(" Hallo")
    assert live.route == "none"
    assert desk.keys == []
    assert desk.shown[0] == ("⚠️ NO EMACS SERVER", "tried server; set emacs_socket")


@pytest.mark.parametrize("mode", ["type", "paste"])
def test_asked_for_keys_the_user_gets_keys(desk, mode):
    """type and paste are the user's own choice, Emacs or not."""
    t.config.stream_output = mode
    assert dictate(" Hallo").route == mode
    assert desk.keys


def test_another_window_still_gets_keys(desk):
    desk.kind = "firefox"
    desk.classes = ("navigator", "firefox")
    live = dictate(" Hallo")
    assert live.route == "type-or-paste"
    assert desk.keys == [("type_text", " Hallo")]


# === 2. the server found without config ===


def test_the_daemons_socket_is_found_in_the_runtime_directory(desk):
    desk.sockets("doom", "server")
    desk.servers = {"server": OTHER_PID, "doom": FRAME_PID}
    live = dictate(" Hallo", " Welt")

    doom = os.path.join(desk.socket_dir, "doom")
    assert live.route == "emacs"
    assert desk.tried() == [os.path.join(desk.socket_dir, "server"), doom]
    assert t.emacs_socket_used == doom
    # Every talktype.el call of the recording goes to the same server.
    assert desk.calls() == [
        (doom, "talktype-begin"),
        (doom, "talktype-append"),
        (doom, "talktype-append"),
        (doom, "talktype-end"),
    ]
    assert desk.keys == []


def test_emacs_socket_name_comes_before_the_directory(desk, monkeypatch):
    monkeypatch.setenv("EMACS_SOCKET_NAME", "doom")
    desk.sockets("doom", "server")
    desk.servers = {"server": OTHER_PID, "doom": FRAME_PID}
    live = dictate(" Hallo")
    assert live.route == "emacs"
    assert desk.tried() == ["doom"]
    assert {s for s, _ in desk.calls()} == {"doom"}


def test_emacs_socket_name_of_another_emacs_goes_on_to_the_directory(desk, monkeypatch):
    monkeypatch.setenv("EMACS_SOCKET_NAME", "work")
    desk.sockets("doom")
    desk.servers = {"work": OTHER_PID, "doom": FRAME_PID}
    assert dictate(" Hallo").route == "emacs"
    assert desk.tried() == ["work", os.path.join(desk.socket_dir, "doom")]


def test_the_configured_socket_alone_is_tried(desk):
    t.config.emacs_socket = "work"
    desk.sockets("doom")
    desk.servers = {"work": OTHER_PID, "doom": FRAME_PID}
    live = dictate(" Hallo")
    assert desk.tried() == ["work"]  # the user said which: nothing else
    assert live.route == "none"
    assert desk.shown[0] == ("⚠️ NO EMACS SERVER", "tried work; set emacs_socket")


def test_the_configured_socket_is_used_as_before(desk):
    t.config.emacs_socket = "work"
    desk.servers = {"work": FRAME_PID}
    assert dictate(" Hallo").route == "emacs"
    assert {s for s, _ in desk.calls()} == {"work"}


def test_a_frame_without_a_pid_takes_the_first_server(desk):
    desk.frame = None
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    assert dictate(" Hallo").route == "emacs"


def test_emacsclient_in_kitty_finds_its_socket_in_its_environment(desk):
    """`emacsclient -nw` from a shell with EMACS_SOCKET_NAME=doom: no -s on
    its command line, and still connected to doom."""
    desk.kind = "kitty"
    desk.processes = [{"pid": 300, "cmdline": ["emacsclient", "-nw"]}]
    desk.environ = {300: {
        "EMACS_SOCKET_NAME": "doom",
        "XDG_RUNTIME_DIR": os.path.dirname(desk.socket_dir),  # its .../emacs
    }}
    desk.sockets("doom", "server")
    desk.servers = {"server": OTHER_PID, "doom": FRAME_PID}
    assert dictate(" Hallo").route == "emacs"
    assert t.emacs_socket_used == os.path.join(desk.socket_dir, "doom")


def test_a_clients_name_is_looked_up_in_its_own_socket_directories(desk, tmp_path):
    """EMACS_SOCKET_NAME=doom in a client whose XDG_RUNTIME_DIR is not
    TalkType's: its doom is another file, another server (Claude review)."""
    desk.kind = "kitty"
    desk.processes = [{"pid": 300, "cmdline": ["emacsclient", "-nw"]}]
    desk.environ = {300: {"EMACS_SOCKET_NAME": "doom", "XDG_RUNTIME_DIR": str(tmp_path / "x")}}
    desk.frame = None
    desk.sockets("doom")
    desk.servers = {"doom": OTHER_PID}
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" Hallo")
    assert desk.keys == []


def test_a_relative_client_socket_is_read_from_the_clients_directory(desk, tmp_path):
    """`emacsclient -s ./doom -t` run in the socket directory, TalkType
    elsewhere, emacs_socket the same file by its full path (Devin Review)."""
    desk.kind = "kitty"
    desk.frame = None
    desk.processes = [{"pid": 300, "cmdline": ["emacsclient", "-s", "./doom", "-t"]}]
    desk.cwd = {300: desk.socket_dir}
    desk.sockets("doom")
    doom = os.path.join(desk.socket_dir, "doom")
    t.config.emacs_socket = doom
    desk.servers = {"doom": OTHER_PID}
    assert t.write_text(" Hallo") == "emacs"
    assert t.emacs_socket_used == doom
    desk.cwd = {300: str(tmp_path)}  # the client's ./doom is another file
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" Hallo")


def test_a_socket_of_the_same_name_elsewhere_is_tried_too(desk, tmp_path, monkeypatch):
    """A stale doom in the first directory, the frame's Emacs on the doom in
    the second (CodeRabbit, Claude review)."""
    other = str(tmp_path / "tmp-emacs")
    os.makedirs(other, mode=0o700)
    s = sockets.socket(sockets.AF_UNIX)
    s.bind(os.path.join(other, "doom"))
    s.close()
    monkeypatch.setattr(t, "emacs_socket_dirs", lambda: [desk.socket_dir, other])
    desk.sockets("doom")
    desk.paths = {os.path.join(desk.socket_dir, "doom"): OTHER_PID}
    desk.servers = {"doom": FRAME_PID}
    assert t.write_text(" Hallo") == "emacs"
    assert t.emacs_socket_used == os.path.join(other, "doom")


def test_no_emacs_found_leaves_no_socket_of_the_last_one(desk):
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    t.write_text(" Hallo")
    desk.servers = {}
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" Hallo")
    assert t.emacs_socket_used is None and t.emacs_frame is None


def test_emacs_nw_in_kitty_is_its_own_server(desk):
    desk.kind = "kitty"
    desk.processes = [{"pid": FRAME_PID, "cmdline": ["emacs", "-nw"]}]
    desk.sockets("doom", "server")
    desk.servers = {"server": OTHER_PID, "doom": FRAME_PID}
    assert dictate(" Hallo").route == "emacs"
    assert t.emacs_socket_used == os.path.join(desk.socket_dir, "doom")


def test_the_undo_key_goes_to_the_socket_found(desk):
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    dictate(" Hallo")
    desk.clients.clear()
    t.emacs_undo_last(" Hallo")
    assert desk.clients[0][0] == os.path.join(desk.socket_dir, "doom")


# === 1. the final paste, the re-paste and the retry key ===


def test_the_final_text_goes_into_an_emacs_frame_through_emacsclient(desk):
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    assert t.write_text(" Hallo Welt") == "emacs"
    doom = os.path.join(desk.socket_dir, "doom")
    assert desk.calls() == [
        (doom, "talktype-begin"), (doom, "talktype-append"), (doom, "talktype-end"),
    ]
    assert desk.keys == []


def test_a_frame_emacs_does_not_know_is_said(desk, capsys):
    """No frame has the window as its outer-window-id: the text goes to the
    selected frame, and the log says so (Claude review)."""
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    desk.begin = b"selected"
    assert t.write_text(" Hallo") == "emacs"
    assert "writing in the selected one" in capsys.readouterr().out
    desk.begin = b"frame"
    t.write_text(" Hallo")
    assert "selected one" not in capsys.readouterr().out


def test_a_region_left_open_is_retried_and_said(desk, capsys, monkeypatch):
    """talktype-end failing once is tried again; failing always, the text
    still counts as written and the open region is said (CodeRabbit)."""
    monkeypatch.setattr(t, "EMACS_END_RETRY_S", 0)
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    run = desk.run
    ends = []

    def flaky(cmd, **kw):
        if "talktype-end" in cmd[-1]:
            ends.append(1)
            if len(ends) == 1:
                return SimpleNamespace(returncode=1, stdout=b"", stderr=b"")
        return run(cmd, **kw)

    monkeypatch.setattr(t.subprocess, "run", flaky)
    assert t.write_text(" Hallo") == "emacs"
    assert len(ends) == 2 and "did not close" not in capsys.readouterr().out
    desk.refuse = {"talktype-end"}
    monkeypatch.setattr(t.subprocess, "run", desk.run)
    assert t.write_text(" Hallo") == "emacs"
    assert [c for c in desk.calls() if c[1] == "talktype-end"][-3:] == [
        (os.path.join(desk.socket_dir, "doom"), "talktype-end")
    ] * 3
    assert "did not close the dictation region" in capsys.readouterr().out
    assert desk.keys == []


def test_the_final_text_is_never_pasted_into_an_emacs_without_its_server(desk):
    with pytest.raises(t.EmacsNotWritten) as error:
        t.write_text(" Hallo")
    assert desk.keys == []
    assert error.value.detail == "tried server; set emacs_socket"


def test_emacs_refusing_the_final_text_gets_no_keys(desk):
    desk.servers = {"server": FRAME_PID}
    desk.refuse = {"talktype-begin"}
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" Hallo")
    assert desk.keys == []
    assert [c for _, c in desk.calls()] == ["talktype-begin"]


def test_emacs_failing_the_append_still_closes_the_region(desk):
    desk.servers = {"server": FRAME_PID}
    desk.refuse = {"talktype-append"}
    with pytest.raises(t.EmacsNotWritten):
        t.write_text(" Hallo")
    assert [c for _, c in desk.calls()] == [
        "talktype-begin", "talktype-append", "talktype-end",
    ]


def test_other_windows_get_the_paste_as_before(desk):
    desk.kind = "firefox"
    assert t.write_text(" Hallo") == "paste"
    assert desk.keys == [("paste_text", " Hallo")]


class History:
    def __init__(self, last=None):
        self.entries = [last] if last else []
        self.pending = b"RIFF"

    def add(self, text, raw=None):
        self.entries.append(text)

    def get_last(self):
        return self.entries[-1] if self.entries else None

    def get_pending_audio(self):
        return self.pending

    def clear_pending_audio(self):
        self.pending = None

    def save_pending_audio(self, wav):
        self.pending = wav


def test_the_final_paste_into_an_emacs_without_its_server_keeps_the_text(
    desk, monkeypatch
):
    import numpy as np

    history, wrote = History(), []
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "state", t.State.TRANSCRIBING)
    monkeypatch.setattr(t, "replacer", t.replacements.Replacer({}))
    monkeypatch.setattr(t, "transcribe", lambda audio, **kw: t.Transcript("hallo welt"))
    monkeypatch.setattr(t, "READY_PAUSE_S", 0)
    monkeypatch.setattr(t.last_dictation, "wrote", lambda *a: wrote.append(a))
    t.transcribe_and_paste(np.zeros(t.SAMPLE_RATE, np.float32))

    assert desk.keys == []
    assert history.entries == ["hallo welt"]  # for the re-paste key
    assert ("⚠️ NOT WRITTEN", "tried server; set emacs_socket") in desk.shown
    assert desk.beeps == ["error"]
    assert wrote == []  # nothing for the undo key


def test_the_final_paste_logs_the_window(desk, capsys):
    desk.kind = "firefox"
    desk.classes = ("navigator", "firefox")
    t.write_text(" Hallo")
    assert "[paste] 6 chars by paste into WM_CLASS navigator, firefox" in capsys.readouterr().out


def test_the_re_paste_key_never_pastes_into_an_emacs_without_its_server(
    desk, monkeypatch
):
    monkeypatch.setattr(t, "history", History("hallo welt"))
    monkeypatch.setattr(t, "state", t.State.IDLE)
    t.create_recovery_handler("f11")("f11")
    assert desk.keys == []
    assert desk.shown == [("⚠️ NOT WRITTEN", "tried server; set emacs_socket")]
    assert desk.beeps == ["error"]


def test_the_re_paste_key_writes_into_emacs_through_its_server(desk, monkeypatch):
    monkeypatch.setattr(t, "history", History("hallo welt"))
    monkeypatch.setattr(t, "state", t.State.IDLE)
    desk.servers = {"server": FRAME_PID}
    t.create_recovery_handler("f11")("f11")
    assert desk.keys == []
    assert [c for _, c in desk.calls()] == [
        "talktype-begin", "talktype-append", "talktype-end",
    ]
    assert desk.beeps == ["success"]


def test_the_retry_key_never_pastes_into_an_emacs_without_its_server(
    desk, monkeypatch
):
    history = History()
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: True)
    monkeypatch.setattr(t, "transcribe_api", lambda wav, kind: "hallo welt")
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert desk.keys == []
    assert history.entries == ["hallo welt"]
    assert desk.shown[-1] == ("⚠️ NOT WRITTEN", "tried server; set emacs_socket")


# === 3. the window in the log ===


def test_the_route_line_names_the_window(desk, capsys):
    desk.kind = "firefox"
    desk.classes = ("navigator", "firefox")
    dictate(" Hallo")
    assert "[stream] route type-or-paste for WM_CLASS navigator, firefox, chosen in" in (
        capsys.readouterr().out
    )


def test_a_window_xprop_cannot_name_is_logged_as_unknown(desk, monkeypatch):
    def hang(window):
        raise t.XTimeout("xprop WM_CLASS: no answer in 2 s")

    monkeypatch.setattr(t, "window_classes", hang)
    assert t.window_label(b"0x1") == "a window of unknown WM_CLASS"
    assert t.window_label(None) == "no window"


# === review round 1 ===


def test_the_dictation_opens_in_the_recordings_frame(desk):
    """Devin Review: another frame of the same Emacs selected meanwhile
    must not get the text; talktype-begin runs in the recorded frame."""
    desk.servers = {"server": FRAME_PID}
    t.write_text(" Hallo")
    begin = [expr for _, expr in desk.clients if "talktype-begin" in expr][0]
    assert "(frame-parameter f 'outer-window-id) \"0x1\")" in begin
    assert "(with-selected-frame frame (talktype-begin))" in begin


def test_emacs_in_kitty_opens_in_the_selected_window(desk):
    desk.kind = "kitty"
    desk.processes = [{"pid": FRAME_PID, "cmdline": ["emacs", "-nw"]}]
    desk.servers = {"server": FRAME_PID}
    t.write_text(" Hallo")
    assert [expr for _, expr in desk.clients if "talktype-begin" in expr] == [
        "(if (fboundp 'talktype-read-file) (talktype-begin) 'outdated)"
    ]


def test_the_final_text_reads_the_recordings_kitty_pane(desk, monkeypatch):
    """Devin Review: kitty names the focused pane, so the recording's
    window gets the focus back before its foreground process is read."""
    order = []
    desk.kind = "kitty"
    focus = {"window": b"0x2"}  # the user moved on to another kitty window
    monkeypatch.setattr(t, "active_window", lambda: focus["window"])

    def focus_window(window):
        order.append(("focus", window))
        focus["window"] = window

    def processes():
        order.append(("ls", focus["window"]))
        return [{"pid": 1, "cmdline": ["bash"]}]

    monkeypatch.setattr(t, "focus_window", focus_window)
    monkeypatch.setattr(t, "kitty_foreground_processes", processes)
    t.write_text(" Hallo")
    assert order == [("focus", b"0x1"), ("ls", b"0x1")]


def test_a_paste_elsewhere_keeps_the_socket_for_the_undo_key(desk):
    """Claude review: a re-paste into another window must not make the
    undo of the Emacs dictation before it go to another server."""
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    t.write_text(" Hallo")
    doom = os.path.join(desk.socket_dir, "doom")
    desk.kind = "firefox"
    t.write_text(" Welt")
    assert t.emacs_socket_used == doom


def test_the_route_line_names_the_socket(desk, capsys):
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    desk.classes = ("emacs", "emacs")
    dictate(" Hallo")
    assert "[stream] route emacs (socket doom) for WM_CLASS emacs, emacs" in (
        capsys.readouterr().out
    )


def test_kitty_mode_sends_text_into_kitty_running_emacs(desk):
    """stream_output: kitty is the user's own choice for kitty windows,
    as type and paste are; only its paste fallback is guarded."""
    t.config.stream_output = "kitty"
    desk.kind = "kitty"
    desk.processes = [{"pid": 200, "cmdline": ["emacs", "-nw"]}]
    assert dictate(" Hallo").route == "kitty"


def test_a_kitty_client_on_a_path_elsewhere_is_another_server(desk):
    """Devin Review: emacsclient -s /custom/emacs/doom is not the doom of
    the runtime directory."""
    desk.kind = "kitty"
    desk.processes = [{"pid": 300, "cmdline": ["emacsclient", "-s", "/custom/emacs/doom", "-nw"]}]
    desk.sockets("doom")
    desk.servers = {"doom": FRAME_PID}
    assert dictate(" Hallo").route == "none"
    assert desk.keys == []
