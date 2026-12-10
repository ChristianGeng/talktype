"""The single-instance lock, against a second real process (#104).

Every test uses a lock file under `tmp_path`, never the real
~/.cache/talktype/talktype.lock, which a running TalkType holds.
"""

import os
import select
import signal
import subprocess
import sys
from pathlib import Path

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the flock lock is the POSIX one"
)

ROOT = Path(__file__).resolve().parent.parent
STARTUP_TIMEOUT_S = 60
EXIT_TIMEOUT_S = 10

# Takes the lock, says so, and holds it until a line arrives on stdin.
HOLDER = """
import sys
import talktype.app
lock = talktype.app.acquire_instance_lock(sys.argv[1])
print("locked", flush=True)
sys.stdin.readline()
"""


@pytest.fixture
def lock_file(tmp_path):
    return tmp_path / "cache" / "talktype.lock"


@pytest.fixture
def holder(lock_file):
    """Start a second TalkType process that holds the lock."""
    started = []

    def start():
        proc = subprocess.Popen(
            [sys.executable, "-c", HOLDER, str(lock_file)],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        started.append(proc)
        # A child that hangs before taking the lock fails the test, not the run.
        ready, _, _ = select.select([proc.stdout], [], [], STARTUP_TIMEOUT_S)
        assert ready, f"the lock holder did not start in {STARTUP_TIMEOUT_S} s"
        assert proc.stdout.readline().strip() == "locked"
        return proc

    yield start
    for proc in started:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=EXIT_TIMEOUT_S)


def test_second_instance_is_refused_naming_the_pid(lock_file, holder, capsys):
    proc = holder()

    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock(lock_file)

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.strip() == (
        f"TalkType is already running (PID {proc.pid})"
    )
    # The refused attempt leaves the running instance's PID in place.
    assert lock_file.read_text() == str(proc.pid)


def test_lock_of_a_crashed_process_is_taken_over(lock_file, holder):
    proc = holder()
    proc.send_signal(signal.SIGKILL)
    proc.wait(timeout=EXIT_TIMEOUT_S)
    assert lock_file.read_text() == str(proc.pid)

    lock = t.acquire_instance_lock(lock_file)
    try:
        assert lock_file.read_text() == str(os.getpid())
    finally:
        lock.close()


def test_lock_is_released_when_the_process_exits(lock_file, holder):
    proc = holder()
    proc.communicate("\n", timeout=EXIT_TIMEOUT_S)
    assert proc.returncode == 0

    t.acquire_instance_lock(lock_file).close()


def test_closing_the_lock_lets_another_process_take_it(lock_file, holder):
    t.acquire_instance_lock(lock_file).close()

    proc = holder()
    assert lock_file.read_text() == str(proc.pid)


def test_garbage_in_a_free_lock_file_is_replaced(lock_file):
    lock_file.parent.mkdir(parents=True)
    lock_file.write_bytes(b"not a pid\n\xff\x00" * 100)

    lock = t.acquire_instance_lock(lock_file)
    try:
        assert lock_file.read_text() == str(os.getpid())
    finally:
        lock.close()


def test_garbage_in_a_held_lock_file_is_not_shown_as_pid(lock_file, holder, capsys):
    holder()
    # Arabic-Indic digits pass str.isdigit() but are no PID os.getpid() wrote.
    for garbage in (b"not a pid\n\xff", "١٢٣".encode()):
        lock_file.write_bytes(garbage)

        with pytest.raises(SystemExit) as exit_info:
            t.acquire_instance_lock(lock_file)

        assert exit_info.value.code == 1
        assert capsys.readouterr().out.strip() == "TalkType is already running"


def test_unreadable_lock_file_exits_with_a_message(lock_file, capsys):
    lock_file.parent.mkdir(parents=True)
    lock_file.write_text("123")
    lock_file.chmod(0)
    try:
        try:
            lock_file.open("a+").close()
        except PermissionError:
            pass
        else:
            pytest.skip("this user opens any file (root or CAP_DAC_OVERRIDE)")
        with pytest.raises(SystemExit) as exit_info:
            t.acquire_instance_lock(lock_file)
    finally:
        lock_file.chmod(0o600)

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.startswith(f"Cannot open the lock file {lock_file}:")


def test_lock_directory_that_cannot_be_made_exits_with_a_message(tmp_path, capsys):
    (tmp_path / "cache").write_text("a file where the directory should be")
    lock_file = tmp_path / "cache" / "talktype" / "talktype.lock"

    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock(lock_file)

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.startswith(f"Cannot open the lock file {lock_file}:")


def test_default_lock_file_is_in_the_cache():
    assert t.LOCK_FILE == Path.home() / ".cache" / "talktype" / "talktype.lock"


def test_without_a_path_the_lock_is_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(t, "LOCK_FILE", tmp_path / "default" / "talktype.lock")

    lock = t.acquire_instance_lock()
    try:
        assert t.LOCK_FILE.read_text() == str(os.getpid())
    finally:
        lock.close()


# === without a usable ~/.cache/talktype (#120) ===

# The real one: the holder process's PulseAudio finds its server there.
RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR")


@pytest.fixture
def broken_cache(tmp_path, monkeypatch):
    """LOCK_FILE below a file where its directory should be, and an
    XDG_RUNTIME_DIR of its own; the fallback lock file."""
    (tmp_path / "cache").write_text("a file where the directory should be")
    monkeypatch.setattr(t, "LOCK_FILE", tmp_path / "cache" / "talktype" / "talktype.lock")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    return tmp_path / "run" / "talktype.lock"


def test_an_unusable_cache_locks_in_the_runtime_directory(broken_cache, capsys):
    lock = t.acquire_instance_lock()
    try:
        assert broken_cache.read_text() == str(os.getpid())
    finally:
        lock.close()
    out = capsys.readouterr().out
    assert f"Cannot open the lock file {t.LOCK_FILE}:" in out
    assert f"locking {broken_cache} instead" in out


def test_the_runtime_lock_still_keeps_a_second_instance_out(broken_cache, capsys):
    """Two starts without the cache: the second finds the first's lock."""
    broken_cache.parent.mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(broken_cache)],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
        | ({"XDG_RUNTIME_DIR": RUNTIME_DIR} if RUNTIME_DIR else {}),
    )
    try:
        ready, _, _ = select.select([proc.stdout], [], [], STARTUP_TIMEOUT_S)
        assert ready and proc.stdout.readline().strip() == "locked"

        with pytest.raises(SystemExit) as exit_info:
            t.acquire_instance_lock()
    finally:
        proc.kill()
        proc.communicate(timeout=EXIT_TIMEOUT_S)

    assert exit_info.value.code == 1
    assert f"TalkType is already running (PID {proc.pid})" in capsys.readouterr().out


def test_without_a_runtime_directory_an_unusable_cache_exits(broken_cache, monkeypatch, capsys):
    monkeypatch.delenv("XDG_RUNTIME_DIR")

    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock()

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.startswith(f"Cannot open the lock file {t.LOCK_FILE}:")


def test_an_unusable_runtime_directory_exits_naming_it(broken_cache, tmp_path, monkeypatch, capsys):
    (tmp_path / "run").write_text("not a directory either")

    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock()

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith(
        f"Cannot open the lock file {broken_cache}:"
    )


def test_a_lock_file_given_by_path_never_falls_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    (tmp_path / "cache").write_text("a file where the directory should be")

    with pytest.raises(SystemExit):
        t.acquire_instance_lock(tmp_path / "cache" / "talktype" / "talktype.lock")

    assert not (tmp_path / "run").exists()


def test_a_relative_runtime_directory_is_not_used(broken_cache, monkeypatch, capsys):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "run")

    assert t.runtime_lock_file() is None
    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock()

    assert exit_info.value.code == 1
    assert capsys.readouterr().out.startswith(f"Cannot open the lock file {t.LOCK_FILE}:")


def test_a_fallback_that_is_the_lock_file_is_not_tried_again(broken_cache, capsys):
    with pytest.raises(SystemExit) as exit_info:
        t.acquire_instance_lock(t.LOCK_FILE, fallback=t.LOCK_FILE)

    assert exit_info.value.code == 1
    assert "instead" not in capsys.readouterr().out
