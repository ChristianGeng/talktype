"""The control socket drives a dictation into Emacs without X (#274).

Every xdotool / xprop / xclip call is made to fail the test: a start from
Emacs must not ask X for a window (there is none on Wayland).
"""

import argparse
import os
import threading

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402
from talktype import control  # noqa: E402

SOCKET = "/run/user/1000/emacs/server"


class FakeStream:
    def __init__(self, callback, **kwargs):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


@pytest.fixture
def daemon(monkeypatch):
    """The record key's handlers with fake audio, an Emacs server list and
    X that fails the test when asked."""
    x_calls = []

    def no_x(*args, **kwargs):
        x_calls.append(args)
        raise AssertionError(f"X was asked: {args}")

    for name in ("x_output", "x_run", "active_window", "take_target", "get_active_window"):
        monkeypatch.setattr(t, name, no_x)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "session", None)
    monkeypatch.setattr(t, "control_emacs", False)
    monkeypatch.setattr(t, "emacs_socket_used", None)
    monkeypatch.setattr(t, "target_window", None)
    monkeypatch.setattr(t.sd, "InputStream", FakeStream)
    monkeypatch.setattr(t, "beep", lambda *a, **k: True)
    monkeypatch.setattr(t, "credit_refusal", lambda: None)
    monkeypatch.setattr(t, "emacs_candidates", lambda: [SOCKET])
    monkeypatch.setattr(t, "emacs_socket_dirs", lambda: ["/run/user/1000/emacs"])
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: 4242)
    monkeypatch.setattr(
        t,
        "config",
        argparse.Namespace(
            silence_stop_s=0, max_s=0, stream=False, sounds=dict(t.DEFAULT_SOUNDS),
            minimal=False, stream_output="auto", record_mode="toggle", hold_ms=500,
        ),
        raising=False,
    )
    transcribed = []
    done = threading.Event()

    def fake_transcribe(audio, live):
        transcribed.append((t.control_emacs, t.target_window))
        with t.state_lock:
            t.state = t.State.IDLE
            t.control_emacs = False
        done.set()

    monkeypatch.setattr(t, "transcribe_and_paste", fake_transcribe)
    t.create_hotkey_handler(None, t.RecordKey("toggle"))
    return argparse.Namespace(x=x_calls, transcribed=transcribed, done=done)


def test_start_for_emacs_fixes_the_route_without_x(daemon):
    answer = t.control_command({"cmd": "start", "emacs": True, "emacs_socket": SOCKET})
    assert answer == {"ok": True, "state": "recording", "route": "emacs"}
    assert t.state == t.State.RECORDING
    assert t.emacs_socket_used == SOCKET and t.emacs_frame is None
    assert t.choose_route() == "emacs"
    assert daemon.x == []


def test_stop_transcribes_and_ends_the_forced_route(daemon):
    t.control_command({"cmd": "start", "emacs": True})
    assert t.control_command({"cmd": "stop"})["ok"]
    assert daemon.done.wait(5)
    assert daemon.transcribed == [(True, None)]
    assert t.control_emacs is False
    assert daemon.x == []


def test_final_text_goes_to_emacs_without_x(daemon, monkeypatch):
    calls = []
    monkeypatch.setattr(t, "emacs_begin", lambda: calls.append("begin") or True)
    monkeypatch.setattr(t, "emacs_call", lambda *a: calls.append(a) or True)
    monkeypatch.setattr(t, "emacs_end", lambda: calls.append("end"))
    t.control_command({"cmd": "start", "emacs": True})
    assert t.write_text("hello") == "emacs"
    assert calls == ["begin", ("talktype-append", "hello"), "end"]
    assert daemon.x == []


def test_second_start_is_refused(daemon):
    assert t.control_command({"cmd": "start", "emacs": True})["ok"]
    answer = t.control_command({"cmd": "start", "emacs": True})
    assert answer["ok"] is False and "busy" in answer["error"]


def test_concurrent_starts_start_one_recording(daemon):
    answers = []
    gate = threading.Barrier(4)

    def go():
        gate.wait()
        answers.append(t.control_command({"cmd": "start", "emacs": True})["ok"])

    threads = [threading.Thread(target=go) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(5)
    assert sorted(answers) == [False, False, False, True]


def test_start_is_refused_while_transcribing(daemon):
    t.state = t.State.TRANSCRIBING
    answer = t.control_command({"cmd": "start", "emacs": True})
    assert answer["ok"] is False and "transcribing" in answer["error"]


def test_stop_without_recording_is_refused(daemon):
    assert t.control_command({"cmd": "stop"})["ok"] is False


def test_toggle_starts_then_stops(daemon):
    assert t.control_command({"cmd": "toggle", "emacs": True})["state"] == "recording"
    assert t.control_command({"cmd": "toggle"})["state"] == "transcribing"
    assert daemon.done.wait(5)


def test_status(daemon):
    assert t.control_command({"cmd": "status"}) == {"ok": True, "state": "idle"}
    t.control_command({"cmd": "start", "emacs": True})
    assert t.control_command({"cmd": "status"})["state"] == "recording"


def test_a_server_it_does_not_know_is_refused(daemon):
    answer = t.control_command({"cmd": "start", "emacs": True, "emacs_socket": "/tmp/evil/server"})
    assert answer["ok"] is False and "not an Emacs server" in answer["error"]
    assert t.state == t.State.IDLE


def test_a_server_that_does_not_answer_is_refused(daemon, monkeypatch):
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: None)
    answer = t.control_command({"cmd": "start", "emacs": True, "emacs_socket": SOCKET})
    assert answer["ok"] is False and "does not answer" in answer["error"]


def test_no_server_found_is_refused(daemon, monkeypatch):
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: None)
    answer = t.control_command({"cmd": "start", "emacs": True})
    assert answer["ok"] is False and "no Emacs server" in answer["error"]


def test_a_name_is_looked_up_in_the_socket_directories(daemon):
    answer = t.control_command({"cmd": "start", "emacs": True, "emacs_socket": "server"})
    assert answer["ok"] and t.emacs_socket_used == SOCKET


def test_microphone_failure_leaves_it_idle(daemon, monkeypatch):
    def broken(*a, **k):
        raise OSError("no microphone")

    monkeypatch.setattr(t.sd, "InputStream", broken)
    answer = t.control_command({"cmd": "start", "emacs": True})
    assert answer["ok"] is False
    assert t.state == t.State.IDLE and t.control_emacs is False


def test_credit_refusal_blocks_the_start(daemon, monkeypatch):
    monkeypatch.setattr(t, "credit_refusal", lambda: "deepgram")
    assert t.control_command({"cmd": "start", "emacs": True})["ok"] is False
    assert t.state == t.State.IDLE


def test_over_the_real_socket(daemon, tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    server = t.start_control_server()
    try:
        answer = control.send(server.path, {"cmd": "start", "emacs": True, "emacs_socket": SOCKET})
        assert answer["route"] == "emacs"
        assert control.send(server.path, {"cmd": "status"})["state"] == "recording"
    finally:
        server.close()
    assert daemon.x == []


def test_key_start_looks_at_the_window_again(daemon, monkeypatch):
    """The record key after a control dictation takes the focused window."""
    t.control_command({"cmd": "start", "emacs": True})
    t.control_command({"cmd": "stop"})
    assert daemon.done.wait(5)
    taken = []
    monkeypatch.setattr(t, "take_target", lambda: taken.append(1))
    t.recording_actions[0]()
    assert taken == [1] and t.control_emacs is False


def test_start_without_emacs_is_the_key_path(daemon, monkeypatch):
    taken = []
    monkeypatch.setattr(t, "take_target", lambda: taken.append(1))
    answer = t.control_command({"cmd": "start"})
    assert answer["route"] == "auto" and taken == [1]


def test_no_record_key_is_reported_not_a_crash(monkeypatch):
    monkeypatch.setattr(t, "keyboard", None)
    monkeypatch.setattr(t, "KEYBOARD_ERROR", "no display", raising=False)
    assert t.run_key_listener(None, None) == "no display"
    assert "talktype-dictate" in t.RECORD_KEY_UNAVAILABLE
    assert "talktype-ctl" in t.RECORD_KEY_UNAVAILABLE


def test_a_listener_that_fails_is_reported(monkeypatch):
    class Broken:
        def __init__(self, **kwargs):
            raise RuntimeError("cannot grab")

    class Keyboard:
        Listener = Broken

    monkeypatch.setattr(t, "keyboard", Keyboard)
    assert "cannot grab" in t.run_key_listener(None, None)


def test_status_before_the_handlers_exist_and_commands_refuse(monkeypatch):
    monkeypatch.setattr(t, "recording_actions", None)
    assert t.control_command({"cmd": "status"})["ok"]
    assert t.control_command({"cmd": "start"})["ok"] is False
