"""No test replaces time.sleep or time.monotonic itself (#108).

`t.time` is the time module, so patching its sleep takes the sleeps of
every thread in the process: session threads, clipboard restores, wait
loops; a scripted monotonic is read by them as well. Tests skip a wait
through the constant that names it instead (READY_PAUSE_S,
CLIPBOARD_RESTORE_S, EMACS_END_RETRY_S, START_PAUSE_S), and give
talktype.app a clock of its own (test_final_paste, test_stream_output).
"""

import re
from pathlib import Path

TESTS = Path(__file__).parent
# setattr(<...>time, "sleep", ...), over several lines too; an assignment to
# <...>time.sleep, alone or in a tuple; a target named as a string, as in
# mock.patch("time.sleep"). getattr(time, "sleep") is flagged too: a test
# that keeps the real sleep can use time.sleep itself.
NAMES = r"(?:sleep|monotonic)"
PATCHES = re.compile(
    rf"""\btime\s*,\s*["']{NAMES}["']"""
    rf"""|\btime\.{NAMES}\s*(?:,[^=\n]*)?=(?!=)"""
    rf"""|["'][\w.]*\btime\.{NAMES}["']"""
)


def global_sleep_patches(source: str) -> list[int]:
    """Line numbers where source patches time.sleep or time.monotonic."""
    return [source.count("\n", 0, m.start()) + 1 for m in PATCHES.finditer(source)]


def test_the_pattern_finds_every_way_of_patching():
    assert global_sleep_patches('monkeypatch.setattr(t.time, "sleep", lambda s: None)')
    assert global_sleep_patches('monkeypatch.setattr(\n    t.time,\n    "sleep",\n    f,\n)')
    assert global_sleep_patches("x = 1\n    t.time.sleep = lambda s: None") == [2]
    assert global_sleep_patches("t.time.sleep, sleep = (lambda s: None), t.time.sleep")
    assert global_sleep_patches('monkeypatch.setattr(t.time, "monotonic", f)')
    assert global_sleep_patches('mock.patch("time.sleep")')
    assert global_sleep_patches('monkeypatch.setattr("talktype.app.time.monotonic", f)')
    assert not global_sleep_patches("time.sleep(0.01)")
    assert not global_sleep_patches("deadline = time.monotonic() + 5")
    assert not global_sleep_patches("sleep = t.time.sleep")
    assert not global_sleep_patches('monkeypatch.setattr(t, "READY_PAUSE_S", 0)')
    assert not global_sleep_patches('monkeypatch.setattr(t, "time", Clock())')


def test_no_test_patches_time_sleep():
    found = {
        path.name: lines
        for path in sorted(TESTS.glob("*.py"))
        if path.name != Path(__file__).name
        if (lines := global_sleep_patches(path.read_text()))
    }
    assert found == {}


def test_conftest_waits_for_the_thread_the_app_names():
    from conftest import CLIPBOARD_RESTORE_THREAD

    app = (TESTS.parent / "talktype" / "app.py").read_text()
    assert f'CLIPBOARD_RESTORE_THREAD = "{CLIPBOARD_RESTORE_THREAD}"' in app
    assert "name=CLIPBOARD_RESTORE_THREAD" in app


INNER = '''
import threading
import time

calls = []


class Clipboard:
    @staticmethod
    def copy(text):
        calls.append(("real", text))


def test_a_restore_still_waiting_at_the_end(monkeypatch):
    monkeypatch.setattr(Clipboard, "copy", lambda text: calls.append(("fake", text)))

    def restore():
        time.sleep(0.05)
        Clipboard.copy("before")

    threading.Thread(target=restore, daemon=True, name=NAME).start()


def test_it_wrote_into_its_own_tests_fake():
    time.sleep(0.1)  # a restore left running is done by now
    assert calls == [("fake", "before")]
'''


def test_a_clipboard_restore_finishes_before_its_fakes_go(pytester):
    """conftest's clipboard_restores_finish joins the restore thread before
    monkeypatch undoes the test's fakes; without it the restore writes
    into whatever pyperclip is by then."""
    from conftest import CLIPBOARD_RESTORE_THREAD

    pytester.makeconftest((TESTS / "conftest.py").read_text())
    pytester.makepyfile(f"NAME = {CLIPBOARD_RESTORE_THREAD!r}\n" + INNER)
    pytester.runpytest_inprocess("-p", "no:cacheprovider").assert_outcomes(passed=2)
