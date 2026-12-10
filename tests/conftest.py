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


@pytest.fixture(autouse=True)
def no_emacs_or_keyboard_of_the_developer(monkeypatch, tmp_path):
    """The Emacs server search (#151) never reaches the developer's own
    Emacs: no EMACS_SOCKET_NAME, and the socket directory is the test's.
    No xinput call checks the keyboard unless a test asks for it, so the
    fakes of subprocess see the calls they did before. Tests of either
    set them again."""
    monkeypatch.delenv("EMACS_SOCKET_NAME", raising=False)
    app = sys.modules.get("talktype.app")
    if app is not None:
        monkeypatch.setattr(app, "emacs_socket_dirs", lambda: [str(tmp_path / "emacs-sockets")])
        monkeypatch.setattr(app, "emacs_socket_used", None)
        monkeypatch.setattr(app, "emacs_frame", None)
        monkeypatch.setattr(app, "route_refused", None)
        monkeypatch.setattr(app, "XINPUT", None)
        # The clipboard goes through pyperclip, which tests replace; the
        # tests of the bounded xclip calls (#147) set this to True again.
        monkeypatch.setattr(app, "xclip_in_use", lambda: False)


# sounddevice's own output functions, kept before any test replaces them,
# so tests/test_no_real_sound.py can tell a fake from the real one.
REAL_SOUND = {}


class RealSoundReached(AssertionError):
    """A test opened a real output stream: it would play on the desk."""


def _no_output_stream(*args, **kwargs):
    raise RealSoundReached("a test opened sounddevice.OutputStream")


@pytest.fixture(autouse=True)
def no_sound_on_the_desk(monkeypatch):
    """No test plays a beep through the sound server of the machine
    running it: xvfb-run isolates the display, not the audio, and the
    beeps reached the developer's headset. sounddevice's play becomes a
    recorder (this fixture's value, one (data, args, kwargs) per beep),
    wait a no-op and OutputStream an error. Tests of the beeps patch
    t.sd.play or beep themselves, on top of this."""
    played = []
    sd = sys.modules.get("sounddevice")
    if sd is not None:
        for name in ("play", "wait", "OutputStream"):
            REAL_SOUND.setdefault(name, getattr(sd, name))
        monkeypatch.setattr(sd, "play", lambda data, *a, **kw: played.append((data, a, kw)))
        monkeypatch.setattr(sd, "wait", lambda *a, **kw: None)
        monkeypatch.setattr(sd, "OutputStream", _no_output_stream)
    return played


@pytest.fixture
def real_sound():
    """sounddevice's real output functions, as no_sound_on_the_desk found them."""
    return REAL_SOUND
