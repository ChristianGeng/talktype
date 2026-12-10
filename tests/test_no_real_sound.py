"""No test run reaches the real sound output (conftest.no_sound_on_the_desk).

Beeps from the suite played on the developer's headset: Xvfb isolates the
display, not the sound server. If the fixture goes, these tests fail.
"""

import os

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402



def test_a_beep_goes_to_the_recorder_not_the_sound_server(no_sound_on_the_desk, real_sound):
    assert real_sound, "conftest never saw sounddevice"
    assert t.sd.play is not real_sound["play"]
    assert t.sd.wait is not real_sound["wait"]
    assert t.beep(880, 0.01) is True
    assert len(no_sound_on_the_desk) == 1


def test_every_feedback_beep_is_recorded(monkeypatch, no_sound_on_the_desk):
    monkeypatch.setattr(t, "config", None, raising=False)  # all sounds on
    for beep in (t.beep_start, t.beep_stop, t.beep_error, t.beep_success,
                 t.beep_warn, t.beep_auto_stop):
        beep()
    assert len(no_sound_on_the_desk) == 6


def test_an_output_stream_is_refused():
    with pytest.raises(AssertionError, match="OutputStream"):
        t.sd.OutputStream(samplerate=16000, channels=1)
