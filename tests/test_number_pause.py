"""A held number is written after a pause, while recording (#93).

The pause is decoded audio without words (streaming.Pause), so these tests
set how much audio each chunk holds; none depends on real timing.
"""

import os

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

from talktype import numerals  # noqa: E402
from talktype import replacements  # noqa: E402
import talktype.app as t  # noqa: E402


@pytest.fixture
def on(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en"))
    monkeypatch.setattr(t, "replacer", replacements.Replacer({}))
    ChunkStream.chunks = []
    return env


def typed(env):
    return "".join(entry[0] for entry in env.written)


def start():
    """A Nemotron session whose stream exists: ChunkStream resets its count
    when the session thread creates it, so decode() compares the right one."""
    session = t.NemotronSession()
    wait_for(lambda: session._stream is not None)
    return session


def decode(text, seconds=0.5):
    """The Nemotron session decodes one more chunk: `seconds` of audio, `text`."""
    ChunkStream.chunks.append(text)
    fed = ChunkStream.fed
    add_audio(seconds)
    wait_for(lambda: ChunkStream.fed > fed)


def done(session):
    """Wait until the session handled every chunk so far: the decode thread
    takes the next only after the last; session.text is set on it.
    It is a real feed, of no audio: once a pause is complete, it may
    release, so tests use it only while the pause is still short."""
    decode("", seconds=0)
    return session.text


def finish(session):
    t.transcribe_and_paste(np.zeros(0, np.float32), session)


# --- Nemotron ---------------------------------------------------------------


def test_nemotron_writes_a_held_number_after_a_pause(on):
    session = start()
    decode(" we need two hundred thirty two")
    assert done(session) == " we need"
    decode("", seconds=t.NUMBER_PAUSE_S)
    wait_for(lambda: typed(on) == " we need 232")  # while still recording
    finish(session)
    assert typed(on) == " we need 232"  # not repeated at the stop
    assert on.history.entries == [("we need 232", "we need two hundred thirty two")]


def test_nemotron_holds_the_number_until_the_pause_is_over(on):
    session = start()
    decode(" we need two hundred")
    decode("", seconds=t.NUMBER_PAUSE_S - 0.1)
    assert done(session) == " we need"
    finish(session)
    assert typed(on) == " we need 200"


def test_nemotron_keeps_a_number_whole_when_speech_goes_on_within_the_pause(on):
    session = start()
    decode(" we need two hundred")
    decode("", seconds=0.9)
    decode(" thirty two")  # words: the pause starts again
    decode("", seconds=0.9)
    assert done(session) == " we need"
    decode("", seconds=0.2)
    wait_for(lambda: typed(on) == " we need 232")
    finish(session)
    assert typed(on) == " we need 232"


def test_nemotron_a_slow_decode_with_more_number_words_is_no_pause(on):
    # Devin Review on #94: 1.2 s of audio decoded at once, ending in words,
    # is speech that went on, however long the decode took.
    session = start()
    decode(" it costs two hundred")
    decode(" and five", seconds=1.2)
    assert done(session) == " it costs"
    finish(session)
    assert typed(on) == " it costs 205"


def test_nemotron_blank_chunks_do_not_start_the_pause_again(on):
    session = start()
    decode(" it costs ninety")
    decode(" ", seconds=0.6)  # silence may decode to a space
    decode("", seconds=0.6)
    wait_for(lambda: typed(on) == " it costs 90 ")  # with the decoded space
    finish(session)


def test_nemotron_goes_on_after_a_released_number(on):
    session = start()
    decode(" we need two hundred")
    decode("", seconds=t.NUMBER_PAUSE_S)
    wait_for(lambda: typed(on) == " we need 200")
    decode(" samples and three")
    decode(" runs")
    finish(session)
    # After the release the rest is converted on its own: "three runs".
    assert typed(on) == " we need 200 samples and 3 runs"


def test_nemotron_writes_nothing_extra_in_a_pause_without_a_number(on):
    session = start()
    decode(" hello world")
    wait_for(lambda: typed(on) == " hello world")
    writes = len(on.written)
    decode("", seconds=10 * t.NUMBER_PAUSE_S)
    assert done(session) == " hello world"
    assert len(on.written) == writes
    finish(session)
    assert typed(on) == " hello world"


def test_nemotron_releases_a_number_through_the_replacements(on, monkeypatch):
    monkeypatch.setattr(t, "replacer", replacements.Replacer({"gpt 4": "GPT-4"}))
    session = start()
    decode(" we use gpt four")
    decode("", seconds=t.NUMBER_PAUSE_S)
    wait_for(lambda: typed(on) == " we use GPT-4")
    finish(session)
    assert typed(on) == " we use GPT-4"


@pytest.mark.parametrize(
    "route", ["kitty", "type", "type-or-paste", "terminal-paste", "paste", "emacs"]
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
    session = start()
    decode(" call me at nine hundred")
    decode("", seconds=t.NUMBER_PAUSE_S)
    wait_for(lambda: typed(on) == " call me at 900")
    assert {r for _, r in on.written} == {route}
    finish(session)


def test_numbers_off_holds_nothing(on, monkeypatch):
    monkeypatch.setattr(t, "numbers", numerals.Numerals("en", enabled=False))
    session = start()
    decode(" we need two hundred")
    wait_for(lambda: typed(on) == " we need two hundred")
    finish(session)
    assert typed(on) == " we need two hundred"
def test_nemotron_keeps_a_cut_off_word_over_a_pause(on, monkeypatch):
    # Local Devin review on #94: "on" may become "one" or "onyx"; written
    # after the pause it would split the word and miss the replacement.
    monkeypatch.setattr(t, "replacer", replacements.Replacer({"onyx": "onnx"}))
    session = start()
    decode(" we run on")
    decode("", seconds=2 * t.NUMBER_PAUSE_S)
    assert done(session) == " we run"
    decode("yx models")
    finish(session)
    assert typed(on) == " we run onnx models"


class BufferingStream(ChunkStream):
    """ChunkStream that buffers like nemotron.Stream: it decodes whole
    chunks of 560 ms and keeps the rest, less than a chunk, for later."""

    chunk = int(0.56 * t.SAMPLE_RATE)
    buffered = 0

    def feed(self, audio):
        BufferingStream.buffered = (BufferingStream.buffered + len(audio)) % self.chunk
        return super().feed(audio)


def test_nemotron_counts_only_decoded_audio_as_pause(on, monkeypatch):
    # Local Devin review on #94: audio still buffered may hold the next
    # words, so it is no pause yet.
    monkeypatch.setattr(t.nemotron, "Stream", BufferingStream)
    BufferingStream.buffered = 0
    session = start()
    decode(" we need two hundred", seconds=0.56)  # one whole chunk
    decode("", seconds=1.0)  # one chunk decoded, 0.44 s kept: 0.56 s of pause
    assert done(session) == " we need"
    decode("", seconds=0.2)  # 0.64 s buffered: one more chunk, 1.12 s of pause
    wait_for(lambda: typed(on) == " we need 200")
    finish(session)


def test_nemotron_writes_a_spoken_ordinal_after_a_pause(on):
    # Devin Review on #94: "first" is no cardinal, but a whole word.
    session = start()
    decode(" I came twenty first")
    decode("", seconds=t.NUMBER_PAUSE_S)
    wait_for(lambda: typed(on) == " I came 21st")
    finish(session)
    assert typed(on) == " I came 21st"



# --- Whisper and Parakeet ---------------------------------------------------
# The last word of a pass is never settled before the stop, so a held
# number always has an open word after it: no release, in a pause or not.


def streaming(on, monkeypatch, engine, transcript):
    """A re-transcribing session whose every pass hears `transcript`."""
    on.config.stream_engine = on.config.final_engine = engine
    on.passes = 0

    def partial(audio):
        on.passes += 1
        return transcript.split(), None

    monkeypatch.setattr(t, "transcribe_partial", partial)
    monkeypatch.setattr(
        t, "transcribe", lambda audio, tail_from=0, language=None: t.Transcript(transcript)
    )
    add_audio(seconds=1.5)
    return t.StreamingSession()


@pytest.mark.parametrize("engine", ["whisper", "parakeet"])
def test_re_transcribing_never_writes_part_of_a_number_in_a_pause(
    on, monkeypatch, engine
):
    # "thirty" is settled, "two" still open: writing "two hundred thirty"
    # would end as "230 2". Many identical passes are a long pause.
    session = streaming(on, monkeypatch, engine, "we need two hundred thirty two")
    wait_for(lambda: on.passes >= 30)
    assert session.typed == ["we", "need", "two", "hundred", "thirty"]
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
    session = streaming(on, monkeypatch, "whisper", "we need two hundred thirty two")
    wait_for(lambda: (" we need", " 232") in calls)
    finish(session)
    assert typed(on) == " we need 232"
