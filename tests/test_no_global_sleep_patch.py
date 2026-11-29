"""No test replaces time.sleep itself (#108).

`t.time` is the time module, so patching its sleep takes the sleeps of
every thread in the process: session threads, clipboard restores, wait
loops. Tests skip a wait through the constant that names it instead
(READY_PAUSE_S, CLIPBOARD_RESTORE_S, EMACS_END_RETRY_S, START_PAUSE_S).
"""

import re
from pathlib import Path

TESTS = Path(__file__).parent
PATCHES = re.compile(
    r"""\btime\s*,\s*["']sleep["']|\btime\.sleep\s*(?:,[^=\n]*)?=(?!=)"""
)


def global_sleep_patches(source: str) -> list[str]:
    return [line.strip() for line in source.splitlines() if PATCHES.search(line)]


def test_the_pattern_finds_both_ways_of_patching():
    assert global_sleep_patches('monkeypatch.setattr(t.time, "sleep", lambda s: None)')
    assert global_sleep_patches("    t.time.sleep = lambda s: None")
    assert global_sleep_patches("t.time.sleep, sleep = (lambda s: None), t.time.sleep")
    assert not global_sleep_patches("time.sleep(0.01)")
    assert not global_sleep_patches('monkeypatch.setattr(t, "READY_PAUSE_S", 0)')


def test_no_test_patches_time_sleep():
    found = {
        path.name: lines
        for path in sorted(TESTS.glob("*.py"))
        if path.name != Path(__file__).name
        if (lines := global_sleep_patches(path.read_text()))
    }
    assert found == {}
