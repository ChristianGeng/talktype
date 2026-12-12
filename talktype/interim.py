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


@dataclass
class Segment:
    """The words of one stretch of speech typed ahead of its final (#186).

    `interim()` takes each interim result of the stretch and returns the
    words to type now (with `on`); `final()` takes the stretch's final text
    and returns what is left to write, then starts the next stretch. Typed
    words the final doesn't cover (the interim ran ahead of the audio the
    final settles) carry over: the next stretch's interims start with them,
    so they are not typed twice. A final that contradicts the typed words
    is aligned with them and sets `uncertain`; the log line (`log`, `name`
    the engine) holds word counts only, never text.
    """

    on: bool = False
    log: object = None  # (text) -> None
    name: str = ""
    uncertain: bool = False
    words: list = field(default_factory=list)  # written for this stretch
    prev: list = field(default_factory=list)  # the latest interim's words
    before: list = field(default_factory=list)  # the one before it
    typed_ahead: bool = False

    def interim(self, text: str) -> str:
        """The interim words the last two interims agree on, not written yet."""
        self.before, self.prev = self.prev, text.split()
        return self.catch_up()

    def catch_up(self) -> str:
        """The agreed words not written yet; once typing is decided the
        words heard before are typed at once, not at the next interim."""
        if not self.on:
            return ""
        rest = completion(self.words, " ".join(agreed(self.before, self.prev)))
        if not rest:
            return ""
        self.words.extend(rest.split())
        self.typed_ahead = True
        return rest

    def final(self, text: str) -> str:
        """The final text's words to write: all of it, or after interim
        words were typed only those after them. Ends the stretch."""
        if not self.typed_ahead:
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
        words = text.split()
        at = aligned(self.words, words)
        typed = len(self.words)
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

    def _next(self, carry: list) -> None:
        self.words, self.prev, self.before = list(carry), [], []
        self.typed_ahead = bool(carry)

    def _log(self, message: str) -> None:
        if self.log:
            try:
                self.log(f"{self.name}: {message}" if self.name else message)
            except Exception:
                pass  # a diagnostic never costs the text
