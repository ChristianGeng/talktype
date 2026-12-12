"""Interim words typed ahead of the final text, outside Emacs (#175, #179, #186).

A cloud stream engine sends interim results (a hypothesis, revised as you
speak) and final ones (never revised). In Emacs the interim result is a
tail the final replaces; other windows get keys, which can't be taken
back. With `transcription.type_interim` those windows get the words the
last two interim results agree on (`agreed`) while you speak, and the
final writes only its words after them (`completion`); a final that
contradicts them is aligned with them (`aligned`) and nothing typed is
retracted.

The rule is engine-independent: Gemini's Transcript uses the functions
per turn, `Segment` holds the state for the engines whose interim covers
one stretch of speech ended by a final (Deepgram's `is_final`,
ElevenLabs' committed transcript). No pynput, X11 or sounddevice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher


def word(text: str) -> str:
    """A word for comparing: lower case, without punctuation."""
    return "".join(c for c in text.casefold() if c.isalnum())


def agreed(previous: list, current: list) -> list:
    """The leading words of `current` that `previous` has too, compared
    without case and punctuation, the last one included: the cloud
    engines' interim results hold whole words (#179), unlike Whisper's
    passes, for which `streaming.stable_prefix` holds the last word back."""
    count = 0
    for old, new in zip(previous, current):
        if word(old) != word(new):
            break
        count += 1
    return current[:count]


def aligned(typed: list, final: list) -> int:
    """How many words of `final` the `typed` words cover, for a final that
    contradicts them (#179). A word split or joined differently keeps the
    letters: where the final's letters so far equal the typed ones, that
    boundary holds. Otherwise one word was heard as another, so the final
    covers as many words as were typed, moved to just after the last typed
    word if the final has it within two words of there."""
    target = "".join(word(w) for w in typed)
    letters = ""
    for i in range(len(final) + 1):
        if letters == target:
            return i
        if i < len(final):
            letters += word(final[i])
            if len(letters) > len(target):
                break
    guess = len(typed)
    last = word(typed[-1]) if typed else ""
    after = [
        j + 1
        for j, w in enumerate(final)
        if last and word(w) == last and abs(j + 1 - guess) <= 2
    ]
    return min(after, key=lambda i: (abs(i - guess), i)) if after else guess


def completion(finals: list, interim: str) -> str | None:
    """The part of `interim` after the words of `finals` ("" if nothing
    follows), None if a word differs, compared word by word without case
    and punctuation. An interim that runs out before the finals' words do
    lags behind them (#177): nothing is missing, "". Without interim text
    nothing is known to be missing: ""."""
    rest = continues(finals, interim)
    if rest is None and continues([interim], " ".join(finals)) is not None:
        return ""
    return rest


def continues(finals: list, interim: str) -> str | None:
    """`completion` for an interim that must hold all of the finals' words:
    None if it runs out first or a word differs."""
    heard = interim.split()
    i = 0
    for w in " ".join(finals).split():
        want = word(w)
        if not want:
            continue
        while i < len(heard) and not word(heard[i]):
            i += 1
        if not heard:
            return ""
        if i >= len(heard) or word(heard[i]) != want:
            return None
        i += 1
    rest = heard[i:]
    return " ".join(rest) if any(word(w) for w in rest) else ""


def similar(a: str, b: str) -> bool:
    """The same word, or one heard as a revision of it (``gamma`` →
    ``games``): at least 60 % of the letters in common."""
    a, b = word(a), word(b)
    return a == b or (bool(a and b) and SequenceMatcher(None, a, b).ratio() >= 0.6)


def _letters(words: list) -> str:
    return "".join(word(w) for w in words)


def covered(carry: list, final: list) -> int:
    """How many leading words of `final` repeat the `carry`, words typed
    before `final`'s stretch began (#187 review): the letters up to a word
    boundary, else word by word while `similar`. A final that starts with
    other words covers none, so none of its words is lost."""
    target = "".join(word(w) for w in carry)
    letters = ""
    for i, w in enumerate(final):
        letters += word(w)
        if letters == target:
            return i + 1
        if not target.startswith(letters):
            break
    count = 0
    for old, new in zip(carry, final):
        if not similar(old, new):
            break
        count += 1
    return count


def beyond(typed: list, final: list) -> list | None:
    """The typed words after the end of `final`, where `final` splits or
    joins them differently but its letters end on a typed word's end
    ("ice cream tastes" for the typed "icecream tastes good": ["good"]);
    None if they don't."""
    target = "".join(word(w) for w in final)
    letters = ""
    for i, w in enumerate(typed):
        if letters == target and target:
            return typed[i:]
        letters += word(w)
        if not letters.startswith(target) and not target.startswith(letters):
            return None
    return None


@dataclass
class Segment:
    """The words of one stretch of speech typed ahead of its final (#186).

    `interim()` takes each interim result of the stretch and returns the
    words to type now (with `on`); `final()` takes the stretch's final text
    and returns what is left to write, then starts the next stretch. Typed
    words the final doesn't cover (the interim ran ahead of the audio the
    final settles) carry over (`carry`): the next stretch's words that
    repeat them (`covered`) are not typed twice, other words are never
    dropped. A final that contradicts the typed words is aligned with them
    and sets `uncertain`; the log line (`log`, `name` the engine) holds
    word counts only, never text. An empty final ends the stretch: its
    typed words were not heard after all and nothing carries.
    """

    on: bool = False
    log: object = None  # (text) -> None
    name: str = ""
    uncertain: bool = False
    carry: list = field(default_factory=list)  # typed before this stretch
    words: list = field(default_factory=list)  # typed for this stretch
    prev: list = field(default_factory=list)  # the latest interim's words
    before: list = field(default_factory=list)  # the one before it

    @property
    def typed_ahead(self) -> bool:
        return bool(self.carry or self.words)

    def interim(self, text: str) -> str:
        """The interim words the last two interims agree on, not written yet."""
        self.before, self.prev = self.prev, text.split()
        return self.catch_up()

    def catch_up(self) -> str:
        """The agreed words not written yet; once typing is decided the
        words heard before are typed at once, not at the next interim."""
        if not self.on:
            return ""
        heard = agreed(self.before, self.prev)
        if self.carry and not self.words:
            skip = covered(self.carry, heard)
            if skip < len(self.carry):
                if len(heard) <= len(self.carry):
                    return ""  # too few words yet to tell
                self._dropped(len(self.carry) - skip)
            self.carry, heard = self.carry[:skip], heard[skip:]
        elif self.carry:
            heard = heard[covered(self.carry, heard) :]
        rest = completion(self.words, " ".join(heard))
        if not rest:
            return ""
        self.words.extend(rest.split())
        return rest

    def final(self, text: str) -> str:
        """The final text's words to write: all of it, or after interim
        words were typed only those after them. Ends the stretch."""
        if not self.typed_ahead:
            self._next([])
            return text
        words = text.split()
        if not any(word(w) for w in words):
            self._next([])  # nothing heard: the typed words carry nowhere
            return ""
        if self.carry:
            skip = covered(self.carry, words)
            if skip == len(words) < len(self.carry):
                self._next(self.carry[skip:] + self.words)
                return ""
            if skip < len(self.carry):
                self._dropped(len(self.carry) - skip)
            elif _letters(self.carry) != _letters(words[:skip]):
                self.uncertain = True  # the carry on screen was revised
            words = words[skip:]
            text = " ".join(words)
            if not self.words:
                self._next([])
                return text
        rest = completion(self.words, text)
        if rest is not None:
            carry = (
                (continues([text], " ".join(self.words)) or "").split()
                if not rest
                else []
            )
            self._next(carry)
            return rest
        self.uncertain = True
        typed = len(self.words)
        rest_typed = beyond(self.words, words)
        if rest_typed is not None:
            self._next(rest_typed)
            self._log(
                f"the final text ({len(words)} words) ends inside the {typed} words "
                f"typed; {len(rest_typed)} carried, nothing written"
            )
            return ""
        at = aligned(self.words, words)
        if at > len(words):
            self._next(self.words[len(self.words) - (at - len(words)) :])
            self._log(
                f"the final text ({len(words)} words) is short of the {typed} words typed; nothing written"
            )
            return ""
        rest_words = words[at:]
        self._next([])
        self._log(
            f"the final text ({len(words)} words) contradicts the {typed} words typed "
            f"from the interim; aligned after its word {at}, {len(rest_words)} words written"
        )
        return " ".join(rest_words)

    def _dropped(self, count: int) -> None:
        self.uncertain = True
        self._log(f"the next text does not repeat {count} of the words carried over")

    def _next(self, carry: list) -> None:
        self.carry, self.words, self.prev, self.before = list(carry), [], [], []

    def _log(self, message: str) -> None:
        if self.log:
            try:
                self.log(f"{self.name}: {message}" if self.name else message)
            except Exception:
                pass  # a diagnostic never costs the text
