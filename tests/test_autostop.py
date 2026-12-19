"""When a recording stops by itself: silence, maximum length, held key."""

import numpy as np
import pytest

from talktype.autostop import NO_WARNING, AutoStop, LoudnessMeter, resolve_warning

RATE = 16000


def run(auto, speech=(), until=700, held=lambda now: False):
    """Check once a second on a fake clock; return (time, verdict) pairs up to the stop."""
    verdicts = []
    for now in range(1, until + 1):
        if now in speech:
            auto.heard(now)
        verdict = auto.check(now, held(now))
        if verdict:
            verdicts.append((now, verdict))
            if verdict.startswith("stop"):
                break
    return verdicts


def test_silence_for_60_s_stops_after_a_warning_at_50_s():
    assert run(AutoStop(60, 600)) == [(50, "warn"), (60, "stop-silence")]


def test_speech_at_55_s_resets_the_timer():
    verdicts = run(AutoStop(60, 600), speech={55})
    assert (60, "stop-silence") not in verdicts
    assert verdicts == [(50, "warn"), (105, "warn"), (115, "stop-silence")]


def test_the_warning_plays_once_per_silence():
    verdicts = run(AutoStop(60, 600), until=59)
    assert verdicts == [(50, "warn")]


def test_steady_speech_runs_into_the_maximum_length():
    verdicts = run(AutoStop(60, 600), speech=set(range(1, 701, 5)))
    assert verdicts == [(600, "stop-max")]


def test_a_held_key_prevents_the_silence_stop_but_not_the_maximum():
    assert run(AutoStop(60, 600), held=lambda now: True) == [(600, "stop-max")]


def test_releasing_the_key_lets_the_silence_stop_again():
    verdicts = run(AutoStop(60, 600), held=lambda now: now < 100)
    assert verdicts == [(100, "stop-silence")]


def test_zero_turns_the_silence_stop_and_its_warning_off():
    assert run(AutoStop(0, 600)) == [(600, "stop-max")]


def test_zero_turns_the_maximum_length_off():
    speech = set(range(1, 2001, 5))
    assert run(AutoStop(60, 0), speech=speech, until=2000) == []


def test_both_off_never_stops():
    assert run(AutoStop(0, 0), until=2000) == []


def test_the_warning_comes_10_s_before_the_stop():
    assert run(AutoStop(30, 600)) == [(20, "warn"), (30, "stop-silence")]


def test_a_short_silence_stop_has_no_warning():
    assert run(AutoStop(10, 600)) == [(10, "stop-silence")]


def test_the_clock_starts_at_the_start_of_the_recording():
    auto = AutoStop(60, 600, now=1000)
    assert auto.check(1049) is None
    assert auto.check(1060) == "stop-silence"


def test_the_log_names_the_limit():
    auto = AutoStop(60, 600)
    assert auto.describe("stop-silence") == "silence 60 s"
    assert auto.describe("stop-max") == "max length 600 s"


def tone(seconds, amplitude):
    t = np.arange(int(RATE * seconds)) / RATE
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def heard(audio, frames):
    """Feed audio to a LoudnessMeter in blocks; True if any block counted as speech."""
    meter = LoudnessMeter(RATE)
    return any(
        meter.feed(audio[i:i + frames].reshape(-1, 1)) for i in range(0, len(audio), frames)
    )


@pytest.mark.parametrize("frames", [256, 512, 1024, 8000])
def test_silence_and_quiet_noise_are_not_speech(frames):
    rng = np.random.default_rng(0)
    assert not heard(np.zeros(RATE, np.float32), frames)
    assert not heard(rng.normal(0, 0.005, RATE).astype(np.float32), frames)


@pytest.mark.parametrize("frames", [256, 512, 1024, 8000])
def test_speech_is_heard_whatever_the_block_size(frames):
    assert heard(tone(0.1, 0.1), frames)


def test_one_loud_50_ms_segment_is_enough():
    audio = np.zeros(RATE, np.float32)
    audio[8000:8800] = tone(0.05, 0.1)
    assert heard(audio, 1024)


def test_speech_across_a_block_boundary_is_heard():
    audio = np.zeros(2048, np.float32)
    audio[640:1440] = 0.013  # 640 samples in the 800-1599 segment, as has_speech() sees it
    meter = LoudnessMeter(RATE)
    assert not meter.feed(audio[:1024])  # its segment isn't complete yet
    assert meter.feed(audio[1024:])


def test_segments_run_from_the_start_of_the_recording():
    meter = LoudnessMeter(RATE)
    meter.feed(np.zeros(500, np.float32))
    block = np.zeros(800, np.float32)
    block[:300] = 0.015  # ends segment 0-799 at 0.0092 RMS
    block[300:] = 0.006  # 0.0103 RMS if the block were a segment of its own
    assert not meter.feed(block)


# Found by mutation testing (#107): each test kills a mutant that survived.


def test_the_defaults_are_60_s_of_silence_and_10_minutes():
    # AutoStop() as the config's defaults describe it.
    assert run(AutoStop()) == [(50, "warn"), (60, "stop-silence")]
    assert run(AutoStop(), speech=set(range(1, 701, 5))) == [(600, "stop-max")]


def test_a_block_of_exactly_one_segment_completes_it():
    # The meter starts with nothing held: the first 800 samples are the
    # first segment, its last sample included.
    block = np.zeros(800, np.float32)
    block[-1] = 1.0  # RMS 0.035 over the segment
    assert LoudnessMeter(RATE).feed(block)


def test_each_segment_counts_on_its_own_in_a_long_block():
    # One loud segment among ten: averaged over the block it would be
    # 0.006, under the threshold.
    block = np.zeros(8000, np.float32)
    block[1600:2400] = 0.02
    assert LoudnessMeter(RATE).feed(block)


def test_speech_must_be_above_the_threshold():
    # A segment exactly at the threshold is not speech (0.5 is exact in float32).
    assert not LoudnessMeter(RATE, threshold=0.5).feed(np.full(800, 0.5, np.float32))
    assert LoudnessMeter(RATE, threshold=0.5).feed(np.full(800, 0.51, np.float32))


# recording.silence_warn_before_s (#260)


def test_the_warning_comes_before_seconds_ahead_of_the_stop():
    warn = resolve_warning(15, 5)
    assert run(AutoStop(15, 600, warn_s=warn)) == [(10, "warn"), (15, "stop-silence")]


def test_zero_turns_the_warning_off():
    warn = resolve_warning(60, 0)
    assert run(AutoStop(60, 600, warn_s=warn)) == [(60, "stop-silence")]


def test_a_fraction_of_a_second_works():
    assert resolve_warning(20, 2.5) == 17.5


def test_unset_keeps_todays_rule_also_for_a_short_stop():
    assert resolve_warning(60, None) is None
    assert run(AutoStop(60, 600, warn_s=None)) == [(50, "warn"), (60, "stop-silence")]
    assert run(AutoStop(10, 600, warn_s=None)) == [(10, "stop-silence")]


def test_without_a_silence_stop_the_value_is_ignored():
    assert run(AutoStop(0, 30, warn_s=resolve_warning(0, 99))) == [(30, "stop-max")]


@pytest.mark.parametrize("before", [10, 11, 60])
def test_an_explicit_value_not_below_the_stop_is_an_error(before):
    with pytest.raises(ValueError, match="silence_warn_before_s.*silence_stop_s"):
        resolve_warning(10, before)


@pytest.mark.parametrize("before", [-1, "5", True, float("nan"), float("inf")])
def test_a_bad_value_is_an_error(before):
    with pytest.raises(ValueError, match="silence_warn_before_s"):
        resolve_warning(60, before)


# the watchdog wakes for a warning closer than its poll (#260)

def test_next_warning_in_is_the_time_until_a_pending_warning():
    guard = AutoStop(silence_stop_s=15, max_s=0, warn_s=14.5, now=0.0)
    assert guard.next_warning_in(14.1, held=False) == pytest.approx(0.4)
    guard.heard(14.1)
    assert guard.next_warning_in(14.2, held=False) == pytest.approx(14.4)


def test_next_warning_in_is_none_when_no_warning_is_pending():
    assert AutoStop(15, 0, warn_s=14.5).next_warning_in(1, held=True) is None
    assert AutoStop(15, 0, warn_s=NO_WARNING).next_warning_in(1, False) is None
    assert AutoStop(5, 0).next_warning_in(1, False) is None
    assert AutoStop(0, 0, warn_s=3).next_warning_in(1, False) is None
    guard = AutoStop(15, 0, warn_s=14.5)
    assert guard.check(14.6) == "warn"
    assert guard.next_warning_in(14.7, False) is None
    assert AutoStop(15, 0, warn_s=14.5).next_warning_in(14.6, False) is None
