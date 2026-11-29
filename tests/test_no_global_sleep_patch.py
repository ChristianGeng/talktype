"""No test replaces time.sleep itself (#108).

`t.time` is the time module, so patching its sleep takes the sleeps of
every thread in the process: session threads, clipboard restores, wait
loops. Tests skip a wait through the constant that names it instead
(READY_PAUSE_S, CLIPBOARD_RESTORE_S, EMACS_END_RETRY_S, START_PAUSE_S).
"""

import re
from pathlib import Path

TESTS = Path(__file__).parent
# setattr(<...>time, "sleep", ...), over several lines too, or an assignment
# to <...>time.sleep, alone or in a tuple.
PATCHES = re.compile(
    r"""\btime\s*,\s*["']sleep["']|\btime\.sleep\s*(?:,[^=\n]*)?=(?!=)"""
)


def global_sleep_patches(source: str) -> list[int]:
    """Line numbers where source patches time.sleep."""
    return [source.count("\n", 0, m.start()) + 1 for m in PATCHES.finditer(source)]


def test_the_pattern_finds_every_way_of_patching():
    assert global_sleep_patches('monkeypatch.setattr(t.time, "sleep", lambda s: None)')
    assert global_sleep_patches('monkeypatch.setattr(\n    t.time,\n    "sleep",\n    f,\n)')
    assert global_sleep_patches("x = 1\n    t.time.sleep = lambda s: None") == [2]
    assert global_sleep_patches("t.time.sleep, sleep = (lambda s: None), t.time.sleep")
    assert not global_sleep_patches("time.sleep(0.01)")
    assert not global_sleep_patches("sleep = t.time.sleep")
    assert not global_sleep_patches('monkeypatch.setattr(t, "READY_PAUSE_S", 0)')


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
