"""Decide which words of a growing transcript are safe to type.

While recording, the whole recording so far is transcribed again every
second or so. Whisper revises its guess as more audio arrives, so a word is
only typed once two consecutive transcripts agree on it (the LocalAgreement-2
policy of whisper_streaming). Typed words cannot be taken back, so every
later transcript is aligned against what has already been typed.

No audio or X11 dependencies, so it can be tested on its own.
"""

import difflib
import re

_NOT_WORD = re.compile(r"[^\w']+")
_SENTENCE_END = re.compile(r"[.?!][\"')\]]*$")


def normalize(word: str) -> str:
    """Compare words without case or surrounding punctuation."""
    return _NOT_WORD.sub("", word.lower())


def rest_after(written: str, text: str) -> str | None:
    """The words of `text` after the words `written` (compared without case
    or surrounding punctuation), "" if nothing follows, None if `written`
    is not how `text` begins. For the re-paste key after a dictation
    stopped part way (#181)."""
    done = [normalize(word) for word in written.split()]
    words = text.split()
    if [normalize(word) for word in words[: len(done)]] != done:
        return None
    return " ".join(words[len(done):])


class Pause:
    """Decoded audio without words: a pause in speech, for held numbers (#93).

    A streaming engine's decoder tells, feed by feed, whether it heard
    words. A feed that decodes several chunks at once (after a slow
    decode) counts as speech if any of them has words, so the pause may
    end up to one feed later than `limit`. Counting the seconds of audio
    since the last words, not the time on the clock, keeps a slow decode
    from making a pause or hiding one.
    """

    def __init__(self, limit: float):
        self.limit = limit
        self.quiet = 0.0  # seconds of audio decoded since the last words

    def heard(self, seconds: float, words: bool) -> bool:
        """`seconds` more audio decoded, `words` if it held any; True while
        the audio since the last words reaches `limit`."""
        if words:
            self.quiet = 0.0
            return False
        self.quiet += seconds
        return self.quiet >= self.limit


def stable_prefix(previous: list[str], current: list[str]) -> list[str]:
    """Return the leading words of `current` that `previous` agrees with.

    The last word of `current` is always held back: it may be cut off mid-word.
    """
    agreed = 0
    for old, new in zip(previous, current[:-1]):
        if normalize(old) != normalize(new):
            break
        agreed += 1
    return current[:agreed]


def sentence_cut(stable: list[str]) -> int:
    """Return the index after the last sentence-final word of `stable`, or 0.

    Audio before that point can be dropped from later passes: its words are
    typed and settled, and a sentence end is usually a pause, so the next
    pass does not start in the middle of a word.
    """
    for i in range(len(stable) - 1, -1, -1):
        if _SENTENCE_END.search(stable[i]):
            return i + 1
    return 0


def remainder(typed: list[str], transcript: list[str]) -> list[str]:
    """Return the words of `transcript` after the already typed ones.

    Usually `transcript` starts with `typed`. If Whisper has since revised a
    word that is already on screen, typed words are aligned to the transcript
    and typing continues after the last match, so nothing is typed twice.
    """
    if not typed:
        return transcript
    a = [normalize(w) for w in typed]
    b = [normalize(w) for w in transcript]
    if b[: len(a)] == a:
        return transcript[len(a) :]
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    blocks = [m for m in matcher.get_matching_blocks() if m.size]
    if not blocks:
        return transcript[len(typed) :]
    last = blocks[-1]
    # Typed words after the last match have no counterpart; skip as many.
    end = last.b + last.size + (len(a) - (last.a + last.size))
    return transcript[min(end, len(transcript)) :]


def final_remainder(typed: list[str], transcript: list[str]) -> list[str]:
    """`remainder` for the pass after streaming, which is the last chance to
    write the words: when no typed word is in the transcript (the tail lost
    the open sentence's first words), the whole transcript is kept instead
    of skipping as many words as were typed. A doubled word is easier to
    fix than a lost one."""
    if typed and not shares_words(typed, transcript):
        return transcript
    return remainder(typed, transcript)


def aligned_rest(typed: list[str], transcript: list[str]) -> list[str] | None:
    """The words of `transcript` after the `typed` ones, or None when no
    reliable boundary exists (#153): another engine's transcript of the same
    audio, where `remainder`'s guess of one word per unmatched typed word
    fails ("22" against "twenty two"). The typed words must be an ordered
    subsequence of the transcript's, and every such match must end at the
    same word (earliest and latest match agree), else the cut is a guess
    and None is returned."""
    if not typed:
        return transcript
    a = [normalize(w) for w in typed]
    b = [normalize(w) for w in transcript]
    first = _subsequence_end(a, b)
    # A later occurrence of the last typed word also ends a valid match.
    if first is None or a[-1] in b[first + 1 :]:
        return None
    return transcript[first + 1 :]


def _subsequence_end(a: list[str], b: list[str]) -> int | None:
    """Index in `b` of the last word of the earliest in-order match of `a`."""
    at = 0
    for i, word in enumerate(b):
        if word == a[at]:
            at += 1
            if at == len(a):
                return i
    return None


def shares_words(typed: list[str], transcript: list[str]) -> bool:
    """Whether any word of `transcript` is one of `typed`."""
    words = {normalize(w) for w in typed}
    return any(normalize(w) in words for w in transcript)


def tail(written: list[str], current: list[str]) -> list[str]:
    """The words of the current pass after those written: the unsettled tail.

    `written` are the settled words of the pass's audio, `current` the
    pass's transcript. The tail is what the pass heard beyond them, still
    open to revision; with nothing written it is the whole pass.
    """
    return remainder(written, current)


def final_pass(engine: str, offset: int, typed: list[str], window: list[str]) -> tuple[int, list[str]]:
    """Where the final pass starts in the recording, and the words it continues.

    Streaming has typed everything before `offset` (the start of the open
    sentence); `window` are the typed words after it. Whisper and Parakeet
    then transcribe only the audio from `offset` on, and their transcript
    is aligned against `window`; any other engine (Nemotron, an API) and a
    recording without an offset get the whole recording, aligned against
    everything typed.
    """
    if offset > 0 and engine in ("whisper", "parakeet"):
        return offset, window
    return 0, typed
