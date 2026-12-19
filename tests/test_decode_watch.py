"""DecodeWatch: loud audio Nemotron decodes to no words (#124).

Diagnostic only: seconds and levels, never text, no audio kept.
"""

import numpy as np

from talktype.autostop import DecodeWatch

RATE = 16000


def tone(seconds, level=0.1):
    return np.full(int(RATE * seconds), level, np.float32)


def quiet(seconds):
    return np.zeros(int(RATE * seconds), np.float32)


def test_first_sound_and_first_word_are_logged_once():
    watch = DecodeWatch(now=100.0)
    assert watch.feed(quiet(1.0), False, 101.0) == []
    assert watch.feed(tone(0.5), False, 104.8) == []
    assert watch.feed(tone(0.5), True, 105.2) == ["first sound after 4.8 s, first word after 5.2 s"]
    assert watch.feed(tone(0.5), True, 105.7) == []


def test_a_word_before_any_sound_says_so():
    watch = DecodeWatch(now=0.0)
    assert watch.feed(quiet(1.0), True, 2.0) == [
        "no sound above the speech level, first word after 2.0 s"
    ]


def test_a_run_of_loud_audio_without_words_is_logged_once():
    watch = DecodeWatch(now=0.0, run_s=3.0)
    watch.feed(tone(0.5), True, 1.0)
    lines = []
    for i in range(8):  # 4 s of loud audio, no text
        lines += watch.feed(tone(0.5, 0.2 if i == 3 else 0.1), False, 2.0 + i / 2)
    assert lines == ["3.0 s loud, no words (peak 0.2000)"]


def test_the_line_names_the_peak_of_the_run_so_far():
    watch = DecodeWatch(now=0.0, run_s=1.0)
    watch.feed(tone(0.5), True, 1.0)
    assert watch.feed(tone(1.0, 0.25), False, 2.0) == ["1.0 s loud, no words (peak 0.2500)"]


def test_quiet_audio_without_words_is_not_a_loud_run():
    watch = DecodeWatch(now=0.0, run_s=3.0)
    watch.feed(tone(0.5), True, 1.0)
    assert [watch.feed(quiet(1.0), False, 2.0 + i) for i in range(10)] == [[]] * 10


def test_words_end_a_run_and_the_next_run_is_logged_again():
    watch = DecodeWatch(now=0.0, run_s=1.0)
    watch.feed(tone(0.5), True, 1.0)
    assert len(watch.feed(tone(1.0), False, 2.0)) == 1
    assert watch.feed(tone(0.5), False, 3.0) == []  # same run
    watch.feed(tone(0.5), True, 4.0)
    assert len(watch.feed(tone(1.0), False, 5.0)) == 1


def test_finish_reports_loud_audio_after_the_last_word():
    watch = DecodeWatch(now=0.0, run_s=10.0, report_s=0.5)
    watch.feed(tone(0.5), True, 1.0)
    watch.feed(tone(1.0), False, 2.0)
    watch.feed(quiet(1.0), False, 3.0)
    assert watch.finish(3.5, False) == ["1.0 s of loud audio after the last word (peak 0.1000)"]


def test_finish_is_silent_when_the_flush_gave_the_last_words():
    watch = DecodeWatch(now=0.0, run_s=10.0, report_s=0.5)
    watch.feed(tone(0.5), True, 1.0)
    watch.feed(tone(1.0), False, 2.0)
    assert watch.finish(3.0, True) == []


def test_finish_is_silent_for_a_short_loud_tail():
    watch = DecodeWatch(now=0.0, run_s=10.0, report_s=0.5)
    watch.feed(tone(0.5), True, 1.0)
    watch.feed(tone(0.2), False, 1.5)
    assert watch.finish(2.0, False) == []


def test_finish_without_any_word_names_first_sound():
    watch = DecodeWatch(now=0.0, run_s=10.0, report_s=0.5)
    watch.feed(tone(1.0), False, 1.5)
    assert watch.finish(2.0, False) == [
        "first sound after 1.5 s, no word",
        "1.0 s of loud audio, no word at all (peak 0.1000)",
    ]


def test_finish_without_sound_or_words_logs_nothing():
    watch = DecodeWatch(now=0.0)
    watch.feed(quiet(1.0), False, 1.0)
    assert watch.finish(2.0, False) == []


def test_a_flush_with_the_first_words_logs_the_timing():
    watch = DecodeWatch(now=0.0)
    watch.feed(tone(1.0), False, 1.0)
    assert watch.finish(2.0, True) == ["first sound after 1.0 s, first word after 2.0 s"]


def test_segments_run_over_the_continuous_audio_not_each_block():
    watch = DecodeWatch(now=0.0, run_s=0.04)
    watch.feed(tone(0.5), True, 0.5)
    assert watch.feed(tone(0.03), False, 1.0) == []  # no whole 50 ms segment yet
    assert len(watch.feed(tone(0.03), False, 1.1)) == 1  # 60 ms: one segment
