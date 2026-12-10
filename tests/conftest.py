"""Settings for every test."""

import sys
import threading

import pytest

from talktype import usage

pytest_plugins = ["pytester"]  # test_no_global_sleep_patch runs this file

CLIPBOARD_RESTORE_THREAD = "clipboard-restore"  # talktype.app names it so


@pytest.fixture(autouse=True)
def no_profile_of_the_developer(monkeypatch):
    """A profile.yaml on the machine running the tests must not change them (#89).

    Tests of the profile itself remove the variable again.
    """
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")


@pytest.fixture(autouse=True)
def usage_file_of_the_test(monkeypatch, tmp_path):
    """Dictations in tests are counted in a file of their own, never in the
    real ~/.cache/talktype/usage.jsonl (#138). Returns its path."""
    path = tmp_path / "usage-cache" / usage.FILE_NAME
    monkeypatch.setattr(usage, "usage_file", lambda: path)
    return path


@pytest.fixture(autouse=True)
def clipboard_restores_finish(monkeypatch):
    """A session's clipboard restore ends within its test (#108).

    It runs in a thread of its own; one still running would write into the
    next test's fake clipboard. This teardown comes before monkeypatch's,
    which it requests, so the fakes are still in place.
    """
    yield
    for thread in threading.enumerate():
        if thread.name == CLIPBOARD_RESTORE_THREAD:
            thread.join(5)
            assert not thread.is_alive(), "a clipboard restore is still waiting"


@pytest.fixture(autouse=True)
def no_lost_window(monkeypatch):
    """target_lost (#117) left set by one test would make every later
    paste and route refuse. monkeypatch puts it back after each test."""
    app = sys.modules.get("talktype.app")
    if app is not None:
        monkeypatch.setattr(app, "target_lost", False)
        # a clipboard restore pending from one test is no other test's (#119)
        monkeypatch.setattr(app, "_pending_clipboard", None)
