"""No test run reaches the real sound output (conftest.no_sound_on_the_desk).

Beeps from the suite played on the developer's headset: Xvfb isolates the
display, not the sound server. If the fixture goes, these tests fail.
"""

import os
import threading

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


def _diagnosed():
    """Wait for the beep diagnosis threads (they run off the caller's thread)."""
    for thread in threading.enumerate():
        if thread.name == t.BEEP_DIAGNOSIS_THREAD:
            thread.join(5)


def _failing_play(error):
    def play(*args, **kwargs):
        raise error
    return play


def _no_device_queries(monkeypatch):
    """The device lookup must not reach the real PortAudio either."""
    monkeypatch.setattr(t.sd, "query_devices", lambda **kw: {
        "name": "fake out", "index": 3, "hostapi": 0,
        "default_samplerate": 44100.0, "max_output_channels": 2})
    monkeypatch.setattr(t.sd, "default", type("D", (), {"device": (1, 3)})())


def test_a_failing_beep_logs_why_once(monkeypatch, capsys, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())
    _no_device_queries(monkeypatch)
    error = t.sd.PortAudioError("Error opening OutputStream: Invalid number of channels", -9998)
    monkeypatch.setattr(t.sd, "play", _failing_play(error))

    assert t.beep(880, 0.08) is False
    t.beep_stop()
    t.beep_stop()
    _diagnosed()

    out = capsys.readouterr().out
    reasons = [line for line in out.splitlines() if "beep error:" in line]
    assert len(reasons) == 1
    line = reasons[0]
    assert "PortAudioError" in line and "Invalid number of channels" in line
    assert "-9998" in line
    assert "samplerate=16000" in line and "latency=low" in line
    assert "'fake out'" in line and "configured=[1, 3]" in line
    assert out.count("beep stop failed to play") == 2  # the old lines stay


def test_a_different_beep_failure_is_logged_again(monkeypatch, capsys, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())
    _no_device_queries(monkeypatch)
    monkeypatch.setattr(t.sd, "play", _failing_play(RuntimeError("first")))
    t.beep(880, 0.08)
    monkeypatch.setattr(t.sd, "play", _failing_play(RuntimeError("second")))
    t.beep(880, 0.08)
    _diagnosed()
    out = capsys.readouterr().out
    assert out.count("beep error:") == 2
    assert "RuntimeError: first" in out and "RuntimeError: second" in out


def test_a_changed_code_or_device_is_logged_again(monkeypatch, capsys, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())
    _no_device_queries(monkeypatch)
    for code in (-9998, -9996):
        monkeypatch.setattr(t.sd, "play", _failing_play(t.sd.PortAudioError("same", code)))
        t.beep(880, 0.08)
        _diagnosed()
    monkeypatch.setattr(t.sd, "query_devices", lambda **kw: {
        "name": "other out", "index": 5, "hostapi": 0,
        "default_samplerate": 48000.0, "max_output_channels": 2})
    t.beep(880, 0.08)
    _diagnosed()
    out = capsys.readouterr().out
    assert out.count("beep error:") == 3
    assert "-9998" in out and "-9996" in out and "'other out'" in out


def test_a_failed_log_line_is_tried_again(monkeypatch, capsys, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())
    _no_device_queries(monkeypatch)
    monkeypatch.setattr(t.sd, "play", _failing_play(RuntimeError("boom")))
    real_log = t.log_stream
    monkeypatch.setattr(t, "log_stream", lambda message: 1 / 0)
    t.beep(880, 0.08)
    _diagnosed()
    monkeypatch.setattr(t, "log_stream", real_log)
    t.beep(880, 0.08)
    _diagnosed()
    assert capsys.readouterr().out.count("beep error:") == 1


def test_beep_returns_while_the_device_query_blocks(monkeypatch, capsys, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())
    _no_device_queries(monkeypatch)
    release = threading.Event()
    asked = threading.Event()

    def stalled(**kw):
        asked.set()
        release.wait(10)
        return {"name": "late", "index": 1}
    monkeypatch.setattr(t.sd, "query_devices", stalled)
    monkeypatch.setattr(t.sd, "play", _failing_play(RuntimeError("boom")))
    try:
        assert t.beep(880, 0.08) is False  # returned: the query is in a thread
        assert asked.wait(5)
        assert not release.is_set()
    finally:
        release.set()
    _diagnosed()
    assert "beep error:" in capsys.readouterr().out


def test_the_diagnosis_itself_never_breaks_a_beep(monkeypatch, no_sound_on_the_desk):
    monkeypatch.setattr(t, "_beep_errors_logged", set())

    def broken(**kw):
        raise OSError("no sound server")
    monkeypatch.setattr(t.sd, "query_devices", broken)
    monkeypatch.setattr(t.sd, "play", _failing_play(RuntimeError("boom")))
    monkeypatch.setattr(t, "log_stream", lambda message: 1 / 0)
    assert t.beep(880, 0.08) is False
    _diagnosed()
    assert "no output device" in t.beep_device_info()


def test_an_output_stream_is_refused():
    with pytest.raises(AssertionError, match="OutputStream"):
        t.sd.OutputStream(samplerate=16000, channels=1)
