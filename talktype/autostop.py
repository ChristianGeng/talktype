"""Stop a recording that nobody stops.

A key that sends press and release at once (Fn+P on a ThinkPad) turned
"hold to talk" into "tap to start", and recordings ran for hours. AutoStop
ends a recording after a stretch without speech, or at a maximum length,
with a warning shortly before the silence stop. Speech means a 50 ms
segment above the RMS threshold that has_speech() uses.

No pynput, X11 or sounddevice dependencies, so it can be tested on its own.
"""

import math

import numpy as np

SPEECH_RMS = 0.01  # has_speech()'s threshold
SEGMENT_S = 0.05
WARN_BEFORE_S = 10  # the warning comes this long before the silence stop
NO_WARNING = math.inf  # warn_s of a recording that gets no silence warning


def number_or_text(text):
    """A flag's text as a float; text that isn't one stays text, which
    resolve_warning then rejects with a message naming the key."""
    try:
        return float(text)
    except ValueError:
        return text


def resolve_warning(silence_stop_s, before_s):
    """The seconds of silence until the warning, from recording.silence_warn_before_s.

    None (unset) gives None, which AutoStop reads as WARN_BEFORE_S before the
    stop, none for a stop that short. 0 gives NO_WARNING. Without a silence
    stop the value is ignored. An explicit value must be a number >= 0 and
    less than the stop, else ValueError.
    """
    if before_s is None:
        return None
    if (isinstance(before_s, bool) or not isinstance(before_s, (int, float))
            or not math.isfinite(before_s) or before_s < 0):
        raise ValueError(
            "recording.silence_warn_before_s must be a number of seconds >= 0 "
            f"(0: no warning), got {before_s!r}")
    if not silence_stop_s:
        return None
    if before_s == 0:
        return NO_WARNING
    if before_s >= silence_stop_s:
        raise ValueError(
            f"recording.silence_warn_before_s ({before_s:g}) must be less than "
            f"recording.silence_stop_s ({silence_stop_s:g}), or 0 for no warning")
    return silence_stop_s - before_s


MIN_SPEECH_S = 0.5  # transcribe() skips shorter recordings


def peak_level(audio: np.ndarray, sample_rate: int = 16000, segment_s: float = SEGMENT_S) -> float:
    """The RMS of the loudest 50 ms segment, the value has_speech() compares.

    A last segment shorter than half a segment is left out, as in
    has_speech(); 0.0 for a recording without a whole one.
    """
    samples = np.asarray(audio, np.float32).reshape(-1)
    seg = max(1, int(sample_rate * segment_s))
    full = len(samples) // seg * seg
    rms = list(np.sqrt(np.mean(samples[:full].reshape(-1, seg) ** 2, axis=1))) if full else []
    if len(samples) - full >= seg // 2 and len(samples) > full:
        rms.append(np.sqrt(np.mean(samples[full:] ** 2)))
    return float(max(rms, default=0.0))


def silence_reason(audio: np.ndarray, sample_rate: int = 16000) -> str:
    """Why a recording gave no text, for the NO SPEECH line.

    Too short to transcribe, too quiet to be speech (the voice didn't reach
    the microphone: muted at the headset, or turned away), or loud enough
    but the engine heard no words.
    """
    seconds = len(np.asarray(audio).reshape(-1)) / sample_rate
    if seconds < MIN_SPEECH_S:
        return f"too short ({seconds:.1f} s)"
    peak = peak_level(audio, sample_rate)
    if peak <= SPEECH_RMS:
        return f"too quiet: loudest {peak:.4f}, speech from {SPEECH_RMS} (microphone muted?)"
    return f"loud enough (loudest {peak:.4f}), but no words heard"


class LoudnessMeter:
    """Speech in a recording fed block by block, as has_speech() sees it.

    The 50 ms segments run over the continuous recording, from its start,
    not over each block: a block's unfinished segment waits for the next
    block, so speech across a block boundary is not lost. One meter per
    recording.
    """

    def __init__(self, sample_rate: int = 16000,
                 threshold: float = SPEECH_RMS, segment_s: float = SEGMENT_S):
        self.threshold = threshold
        self._seg = max(1, int(sample_rate * segment_s))
        self._tail = np.zeros(0, np.float32)

    def feed(self, block: np.ndarray) -> bool:
        """True if a segment completed by this block is above the threshold."""
        samples = np.concatenate((self._tail, np.asarray(block, np.float32).reshape(-1)))
        full = len(samples) // self._seg * self._seg
        self._tail = samples[full:].copy()
        if not full:
            return False
        rms = np.sqrt(np.mean(samples[:full].reshape(-1, self._seg) ** 2, axis=1))
        return bool(np.any(rms > self.threshold))


LOUD_RUN_S = 3.0  # loud audio without words this long is logged (#124)
LOUD_REPORT_S = 0.5  # loud audio after the last word, logged at the end


class DecodeWatch:
    """Where Nemotron's words stop while the audio is loud (#124).

    Diagnostic only: it keeps no audio and its lines hold seconds and
    levels, never text. feed() gets each batch of audio the model was given,
    whether it gave words, and the time; finish() the end. Both return the
    lines to log:

    - the delay from the start to the first sound above the speech
      threshold and to the first word (a late-waking microphone shows as a
      late first sound, a held word as a late first word);
    - one line per run of loud audio without words once it lasts `run_s`
      (Nemotron decodes whole 560 ms chunks and needs 1.6-2.7 s for its
      first word, so shorter runs are normal);
    - at the end, the loud audio after the last word, if at least `report_s`.

    Loudness is counted in 50 ms segments over the continuous audio, as
    has_speech() measures it. The audio of a batch that gave words is not
    counted: the words cover it.
    """

    def __init__(self, now: float = 0.0, sample_rate: int = 16000,
                 threshold: float = SPEECH_RMS, run_s: float = LOUD_RUN_S,
                 report_s: float = LOUD_REPORT_S):
        self._t0 = now
        self._threshold = threshold
        self._seg = max(1, int(sample_rate * SEGMENT_S))
        self._run_s = run_s
        self._report_s = report_s
        self._tail = np.zeros(0, np.float32)
        self._first_sound: float | None = None
        self._first_word: float | None = None
        self._loud = 0  # loud segments since the last words
        self._peak = 0.0  # loudest segment since the last words
        self._reported = False  # this run is logged

    def _levels(self, block: np.ndarray) -> np.ndarray:
        samples = np.concatenate((self._tail, np.asarray(block, np.float32).reshape(-1)))
        full = len(samples) // self._seg * self._seg
        self._tail = samples[full:].copy()
        if not full:
            return np.zeros(0, np.float32)
        return np.sqrt(np.mean(samples[:full].reshape(-1, self._seg) ** 2, axis=1))

    def _seconds(self, segments: int) -> float:
        return segments * SEGMENT_S

    def _heard_sound(self, now: float):
        if self._first_sound is None:
            self._first_sound = now - self._t0

    def _words(self, now: float) -> list[str]:
        self._loud, self._peak, self._reported = 0, 0.0, False
        if self._first_word is not None:
            return []
        self._first_word = now - self._t0
        if self._first_sound is None:
            return [f"no sound above the speech level, first word after {self._first_word:.1f} s"]
        return [f"first sound after {self._first_sound:.1f} s, first word after {self._first_word:.1f} s"]

    def feed(self, audio: np.ndarray, words: bool, now: float) -> list[str]:
        levels = self._levels(audio)
        loud = levels[levels > self._threshold]
        if len(loud):
            self._heard_sound(now)
        if words:
            return self._words(now)
        self._loud += len(loud)
        self._peak = max(self._peak, float(loud.max())) if len(loud) else self._peak
        if not self._reported and self._seconds(self._loud) >= self._run_s - 1e-9:
            self._reported = True
            return [f"{self._seconds(self._loud):.1f} s loud, no words (peak {self._peak:.4f})"]
        return []

    def finish(self, now: float, flushed_words: bool) -> list[str]:
        """The recording ended; the model's flush gave words or not."""
        if flushed_words:
            return self._words(now)
        lines = []
        seconds = self._seconds(self._loud)
        if self._first_word is None and self._first_sound is not None:
            lines.append(f"first sound after {self._first_sound:.1f} s, no word")
        if seconds >= self._report_s - 1e-9:
            after = " after the last word" if self._first_word is not None else ", no word at all"
            lines.append(f"{seconds:.1f} s of loud audio{after} (peak {self._peak:.4f})")
        return lines


class AutoStop:
    """When a recording should warn or stop by itself.

    silence_stop_s: seconds without speech until the stop (0: never).
    max_s:          longest recording in seconds (0: no limit).
    warn_s:         seconds of silence until the warning; by default
                    WARN_BEFORE_S before the stop, none for a stop that short;
                    NO_WARNING: none (see resolve_warning).

    heard(now) marks speech; check(now, held) answers None, "warn",
    "stop-silence" or "stop-max". The warning comes once per stretch of
    silence. While the record key is held there is no silence warning or
    stop, but the maximum length still applies.
    """

    def __init__(self, silence_stop_s: float = 60, max_s: float = 600,
                 warn_s: float | None = None, now: float = 0.0):
        self.silence_stop_s = silence_stop_s
        self.max_s = max_s
        if warn_s is None and silence_stop_s > WARN_BEFORE_S:
            warn_s = silence_stop_s - WARN_BEFORE_S
        self.warn_s = warn_s if silence_stop_s else None
        self._started = now
        self._last_speech = now
        # Speech is marked from the audio thread and checked from another;
        # remembering which silence was warned about needs no lock.
        self._warned_for = None

    def heard(self, now: float):
        self._last_speech = now

    def check(self, now: float, held: bool = False):
        if self.max_s and now - self._started >= self.max_s:
            return "stop-max"
        if held or not self.silence_stop_s:
            return None
        last = self._last_speech
        silence = now - last
        if silence >= self.silence_stop_s:
            return "stop-silence"
        if self.warn_s is not None and silence >= self.warn_s and self._warned_for != last:
            self._warned_for = last
            return "warn"
        return None

    def next_warning_in(self, now: float, held: bool = False):
        """Seconds until a warning still to come, or None if none is pending.

        The watchdog polls once per second; a warning closer than that to the
        stop would fall between two polls, so it also wakes for this.
        """
        if (held or not self.silence_stop_s or self.warn_s is None
                or self.warn_s == NO_WARNING):
            return None
        last = self._last_speech
        if self._warned_for == last:
            return None
        remaining = last + self.warn_s - now
        return remaining if remaining > 0 else None

    def describe(self, verdict: str) -> str:
        """Why the recording ended, for the log."""
        if verdict == "stop-max":
            return f"max length {self.max_s:g} s"
        return f"silence {self.silence_stop_s:g} s"
