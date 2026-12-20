"""The control socket (#274): permissions, others' sockets, requests."""

import json
import os
import socket
import stat
import subprocess
import sys
import threading

import pytest

from talktype import control


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    return run


def echo(request):
    return {"ok": True, "got": request}


def test_path_is_in_the_runtime_dir(runtime):
    assert control.socket_path() == runtime / "talktype.sock"


def test_no_path_without_a_runtime_dir(monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert control.socket_path() is None
    monkeypatch.setenv("XDG_RUNTIME_DIR", "relative")
    assert control.socket_path() is None


def test_socket_is_0600(runtime):
    server = control.Server(control.socket_path(), echo)
    try:
        assert stat.S_IMODE(os.stat(server.path).st_mode) == 0o600
    finally:
        server.close()
    assert not server.path.exists()


def test_round_trip(runtime):
    server = control.Server(control.socket_path(), echo)
    try:
        answer = control.send(server.path, {"cmd": "status"})
        assert answer == {"ok": True, "got": {"cmd": "status"}}
    finally:
        server.close()


def test_unknown_command_and_bad_json_are_refused(runtime):
    server = control.Server(control.socket_path(), echo)
    try:
        assert control.send(server.path, {"cmd": "rm"})["ok"] is False
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(server.path))
            s.sendall(b"not json\n")
            assert json.loads(s.makefile().readline())["ok"] is False
    finally:
        server.close()


@pytest.mark.parametrize(
    "extra",
    [{"text": "x"}, {"path": "/etc/passwd"}, {"emacs_socket": 3}, {"emacs_socket": "a\0b"}],
)
def test_text_and_other_fields_are_refused(runtime, extra):
    server = control.Server(control.socket_path(), echo)
    try:
        assert control.send(server.path, {"cmd": "start", **extra})["ok"] is False
    finally:
        server.close()


def test_oversized_line_is_refused(runtime):
    server = control.Server(control.socket_path(), echo)
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(server.path))
            s.sendall(b"x" * (control.MAX_LINE + 10))
            s.shutdown(socket.SHUT_WR)
            assert json.loads(s.makefile().readline())["ok"] is False
    finally:
        server.close()


def test_second_server_does_not_take_over_a_live_socket(runtime):
    first = control.Server(control.socket_path(), echo)
    try:
        with pytest.raises(control.ControlError):
            control.Server(control.socket_path(), echo)
        assert control.send(first.path, {"cmd": "status"})["ok"]
    finally:
        first.close()


def test_stale_socket_is_replaced(runtime):
    path = control.socket_path()
    dead = socket.socket(socket.AF_UNIX)
    dead.bind(str(path))
    dead.close()  # the file stays, nobody listens
    server = control.Server(path, echo)
    try:
        assert control.send(path, {"cmd": "status"})["ok"]
    finally:
        server.close()


def test_a_file_that_is_no_socket_is_left_alone(runtime):
    path = control.socket_path()
    path.write_text("mine")
    with pytest.raises(control.ControlError):
        control.Server(path, echo)
    assert path.read_text() == "mine"


def test_client_refuses_a_socket_open_to_others(runtime):
    server = control.Server(control.socket_path(), echo)
    try:
        os.chmod(server.path, 0o666)
        with pytest.raises(control.ControlError, match="open to others"):
            control.send(server.path, {"cmd": "status"})
    finally:
        server.close()


def test_client_refuses_a_socket_of_another_user(runtime, monkeypatch):
    server = control.Server(control.socket_path(), echo)
    try:
        owner = os.stat(server.path).st_uid
        monkeypatch.setattr(os, "getuid", lambda: owner + 1)
        with pytest.raises(control.ControlError, match="not yours"):
            control.send(server.path, {"cmd": "status"})
    finally:
        server.close()


def test_client_refuses_a_directory_open_to_others(tmp_path):
    d = tmp_path / "open"
    d.mkdir()
    os.chmod(d, 0o777)
    with pytest.raises(control.ControlError):
        control.check_socket(d / "talktype.sock")


def test_server_refuses_a_peer_of_another_user(runtime, monkeypatch):
    monkeypatch.setattr(control, "peer_uid", lambda conn: os.getuid() + 1)
    server = control.Server(control.socket_path(), echo)
    try:
        assert control.send(server.path, {"cmd": "status"})["ok"] is False
    finally:
        server.close()


def test_not_running_is_a_clear_error(runtime):
    with pytest.raises(control.ControlError, match="not running"):
        control.send(control.socket_path(), {"cmd": "status"})


def test_handler_error_is_an_answer_not_a_crash(runtime):
    def boom(request):
        raise RuntimeError("secret detail")

    server = control.Server(control.socket_path(), boom)
    try:
        answer = control.send(server.path, {"cmd": "status"})
        assert answer["ok"] is False
        assert "secret" not in json.dumps(answer)
        assert control.send(server.path, {"cmd": "status"})["ok"] is False
    finally:
        server.close()


def test_main_prints_the_answer(runtime, capsys):
    server = control.Server(control.socket_path(), echo)
    try:
        assert control.main(["status"]) == 0
        assert json.loads(capsys.readouterr().out)["ok"] is True
    finally:
        server.close()


def test_main_exit_code_when_not_running(runtime, capsys):
    assert control.main(["toggle"]) == 1
    assert "not running" in capsys.readouterr().err


def test_main_emacs_option_sends_the_socket(runtime, capsys):
    server = control.Server(control.socket_path(), echo)
    try:
        assert control.main(["start", "--emacs", "/run/emacs/server"]) == 0
        got = json.loads(capsys.readouterr().out)["got"]
        assert got == {"cmd": "start", "emacs": True, "emacs_socket": "/run/emacs/server"}
    finally:
        server.close()


def test_control_imports_no_app():
    code = (
        "import sys, talktype.control;"
        "print([m for m in ('talktype.app', 'pynput', 'sounddevice', 'Xlib') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_concurrent_clients_are_served(runtime):
    gate = threading.Event()

    def slow(request):
        gate.wait(2)
        return {"ok": True}

    server = control.Server(control.socket_path(), slow)
    results = []
    try:
        threads = [
            threading.Thread(
                target=lambda: results.append(control.send(server.path, {"cmd": "status"}))
            )
            for _ in range(3)
        ]
        for t in threads:
            t.start()
        gate.set()
        for t in threads:
            t.join(5)
        assert len(results) == 3
    finally:
        server.close()
