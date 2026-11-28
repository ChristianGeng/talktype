"""A held number is written after a pause, while recording (#93).

The pause is measured with talktype.pause_clock, which these tests replace
with a clock they move by hand, so no test depends on real timing.
"""

import os
import threading

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_replacements_session import (  # noqa: E402,F401
    ChunkStream,
    add_audio,
    env,
    wait_for,
)

import numerals  # noqa: E402
import replacements  # noqa: E402
import talktype as t  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def settle():
    """Give the session threads time for several loop rounds."""
    threading.Event().wait(0.3)


@pytest.fixture
def on(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    monkeypatch.setattr(t, "replacer", replacements.Replacer({}))
    clock = Clock()
    monkeypatch.setattr(t, "pause_clock", clock)
    env.clock = clock
    return env


def typed(env):
    return "".join(entry[0] for entry in env.written)


def decode(*chunks):
    """Let the Nemotron session decode the next chunks, one per audio block."""
    for chunk in chunks:
        ChunkStream.chunks.append(chunk)
        fed = ChunkStream.fed
        add_audio()
        wait_for(lambda fed=fed: ChunkStream.fed > fed)


def finish(session):
    t.transcribe_and_paste(np.zeros(0, np.float32), session)


# --- Nemotron ---------------------------------------------------------------


def test_nemotron_writes_a_held_number_after_a_pause(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we need two hundred thirty two")
    wait_for(lambda: typed(on) == " we need")
    on.clock.now += t.NUMBER_PAUSE_S
    wait_for(lambda: typed(on) == " we need 232")  # while still recording
    finish(session)
    assert typed(on) == " we need 232"  # not repeated at the stop
    assert on.history.entries == [("we need 232", "we need two hundred thirty two")]


def test_nemotron_holds_the_number_until_the_pause_is_over(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we need two hundred")
    on.clock.now += t.NUMBER_PAUSE_S - 0.1
    settle()
    assert typed(on) == " we need"
    finish(session)
    assert typed(on) == " we need 200"


def test_nemotron_keeps_a_number_whole_when_speech_goes_on_within_the_pause(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we need two hundred")
    on.clock.now += 0.9
    decode(" thirty two")  # new words: the pause starts again
    on.clock.now += 0.9  # 1.8 s since the first, 0.9 s since the last words
    settle()
    assert typed(on) == " we need"
    on.clock.now += 0.2
    wait_for(lambda: typed(on) == " we need 232")
    finish(session)
    assert typed(on) == " we need 232"


def test_nemotron_empty_chunks_do_not_restart_the_pause(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" it costs ninety")
    on.clock.now += 0.6
    decode("", " ")  # silence decodes to nothing, or only a space
    on.clock.now += 0.6
    wait_for(lambda: typed(on) == " it costs 90 ")  # with the decoded space
    finish(session)


def test_nemotron_goes_on_after_a_released_number(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we need two hundred")
    on.clock.now += t.NUMBER_PAUSE_S
    wait_for(lambda: typed(on) == " we need 200")
    decode(" samples and three", " runs")
    finish(session)
    assert typed(on) == " we need 200 samples and 3 runs"  # after the release: on its own


def test_nemotron_writes_nothing_extra_in_a_pause_without_a_number(on):
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" hello world")
    wait_for(lambda: typed(on) == " hello world")
    writes = len(on.written)
    on.clock.now += 10 * t.NUMBER_PAUSE_S
    settle()
    assert len(on.written) == writes
    finish(session)
    assert typed(on) == " hello world"


def test_nemotron_releases_a_number_through_the_replacements(on, monkeypatch):
    monkeypatch.setattr(t, "replacer", replacements.Replacer({"gpt 4": "GPT-4"}))
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we use gpt four")
    on.clock.now += t.NUMBER_PAUSE_S
    wait_for(lambda: typed(on) == " we use GPT-4")
    finish(session)
    assert typed(on) == " we use GPT-4"


@pytest.mark.parametrize(
    "route", ["kitty", "type", "type-or-paste", "terminal-paste", "emacs"]
)
def test_nemotron_releases_on_every_route(on, monkeypatch, route):
    monkeypatch.setattr(t, "choose_route", lambda: route)
    monkeypatch.setattr(t, "emacs_call", lambda *a, **k: True)
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: on.written.append(
            (text, route)
        ),
    )
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" call me at nine hundred")
    on.clock.now += t.NUMBER_PAUSE_S
    wait_for(lambda: typed(on) == " call me at 900")
    assert {r for _, r in on.written} == {route}
    finish(session)


def test_numbers_off_holds_nothing(on, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en", enabled=False))
    ChunkStream.chunks = []
    session = t.NemotronSession()
    decode(" we need two hundred")
    wait_for(lambda: typed(on) == " we need two hundred")
    finish(session)
    assert typed(on) == " we need two hundred"


# --- Whisper and Parakeet ---------------------------------------------------
# The last word of a pass is never settled before the stop, so a held
# number always has an open word after it: no release, in a pause or not.


def streaming(on, monkeypatch, engine, passes):
    """A re-transcribing session whose passes return `passes`, the last repeating."""
    on.config.stream_engine = on.config.final_engine = engine
    passes = list(passes)
    monkeypatch.setattr(
        t,
        "transcribe_partial",
        lambda audio: ((passes.pop(0) if len(passes) > 1 else passes[0]).split(), None),
    )
    monkeypatch.setattr(
        t, "transcribe", lambda audio, tail_from=0, language=None: passes[-1]
    )
    add_audio(seconds=1.5)
    return t.StreamingSession()


@pytest.mark.parametrize("engine", ["whisper", "parakeet"])
def test_re_transcribing_never_writes_part_of_a_number_in_a_pause(
    on, monkeypatch, engine
):
    # "thirty" is settled, "two" still open: writing "two hundred thirty"
    # would end as "230 2".
    session = streaming(on, monkeypatch, engine, ["we need two hundred thirty two"])
    wait_for(lambda: session.typed == ["we", "need", "two", "hundred", "thirty"])
    on.clock.now += 10 * t.NUMBER_PAUSE_S
    settle()
    assert typed(on) == " we need"
    finish(session)
    assert typed(on) == " we need 232"


def test_re_transcribing_shows_the_whole_number_in_the_emacs_tail(on, monkeypatch):
    on.config.stream_tail = True
    monkeypatch.setattr(t, "choose_route", lambda: "emacs")
    monkeypatch.setattr(t, "emacs_call", lambda *a, **k: True)
    calls = []
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: calls.append((text, tail))
        or on.written.append((text, route)),
    )
    session = streaming(on, monkeypatch, "whisper", ["we need two hundred thirty two"])
    wait_for(lambda: (" we need", " 232") in calls)
    finish(session)
    assert typed(on) == " we need 232"
