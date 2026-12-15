"""NemotronSession must not block the hotkey callback that creates it.

Setting up a real Nemotron stream takes about 0.5 s (it decodes a lead-in
chunk of silence). Done in __init__, that ran inside the F10 callback: the
start beep came half a second late and the keyboard listener was blocked.
A fake stream with the same set-up cost stands in for the model here.
"""

import argparse
import os
import time

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

SETUP_SECONDS = 0.5


class SlowStream:
    def __init__(self, engine, language):
        time.sleep(SETUP_SECONDS)
        self.fed = 0

    def feed(self, audio):
        self.fed += len(audio)
        return " word" if len(audio) else ""

    def flush(self):
        return " end"


@pytest.fixture
def session_env(monkeypatch):
    monkeypatch.setattr(t.nemotron, "Stream", SlowStream)
    monkeypatch.setattr(t, "config", argparse.Namespace(language="en", stream_output="paste"), raising=False)
    monkeypatch.setattr(t, "nemotron_engine", object(), raising=False)
    monkeypatch.setattr(t, "audio_chunks", [])
    monkeypatch.setattr(t.pyperclip, "paste", lambda: "")
    pasted = []
    monkeypatch.setattr(t, "paste_text", lambda text, **kw: pasted.append(text))
    monkeypatch.setattr(t, "show_status", lambda *a, **k: None)
    return pasted


def test_creating_a_session_does_not_wait_for_the_stream(session_env):
    start = time.monotonic()
    session = t.NemotronSession()
    elapsed = time.monotonic() - start
    session.finish()
    assert elapsed < SETUP_SECONDS / 2


def test_audio_recorded_during_setup_still_reaches_the_stream(session_env):
    session = t.NemotronSession()
    t.audio_chunks.append(np.zeros((1600, 1), dtype=np.float32))  # before set-up ends
    text = session.finish()
    assert text == "word end"
    assert "".join(session_env).strip() == "word end"


class MuteStream:
    """Decodes everything to no words, as a model that drops loud audio."""

    buffered = 0

    def __init__(self, engine, language):
        pass

    def feed(self, audio):
        return ""

    def flush(self):
        return ""


def test_loud_audio_without_words_is_logged_with_seconds_and_levels_only(session_env, monkeypatch, capsys):
    monkeypatch.setattr(t.nemotron, "Stream", MuteStream)
    now = [50.0]
    monkeypatch.setattr(t, "stream_clock", lambda: now[0])
    session = t.NemotronSession()
    now[0] = 52.0
    t.audio_chunks.append(np.full((16000 * 4, 1), 0.1, dtype=np.float32))  # 4 s, loud
    session.finish()
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[stream]")]
    assert [l for l in lines if "loud" in l or "first sound" in l] == [
        "[stream] 4.0 s loud, no words (peak 0.1000)",
        "[stream] first sound after 2.0 s, no word",
        "[stream] 4.0 s of loud audio, no word at all (peak 0.1000)",
    ]


def test_first_sound_and_first_word_delays_are_logged(session_env, monkeypatch, capsys):
    now = [10.0]
    monkeypatch.setattr(t, "stream_clock", lambda: now[0])
    session = t.NemotronSession()
    now[0] = 14.8
    t.audio_chunks.append(np.full((16000, 1), 0.1, dtype=np.float32))
    session.finish()  # SlowStream gives " word" for the audio
    assert "[stream] first sound after 4.8 s, first word after 4.8 s" in capsys.readouterr().out
