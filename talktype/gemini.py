"""Google's Gemini Transcribe Live (#171), without the network.

`stream_engine: gemini-realtime` sends the recording while you speak over
a WebSocket and types each final piece of text as it arrives. Interim
hypotheses, which later ones revise, only go to the Emacs tail, as
Deepgram's and ElevenLabs' interim results do. This module holds what can
be tested without network, X11 or audio: the URL, the messages sent
(setup, audio, the end of the stream) and `Transcript`, which turns the
server's messages into text to write.

**The API key is part of the URL's query** (`?key=KEY`), not a header. So
the URL `stream_url` returns without the key is the one that goes to logs
and messages (`talktype.realtime.redacted` cuts the query anyway), and
`connect_url` makes the one that is only handed to the WebSocket
connection. No error text, log line or usage record holds either the key
or the URL with it: `Transcript` cuts key-like runs from the server's
error messages, and `realtime.connect` words its errors without the
query.

As documented (December 2026, from the issue's links; not re-checked live
by this module's author, see the live test after the merge):
https://ai.google.dev/gemini-api/docs/live-api/live-transcribe
https://aistudio.google.com/docs/models/gemini-transcribe-live-1
(model `gemini-transcribe-live-1`, a setup message with
`inputAudioTranscription` holding `languageCodes` and `customVocabulary`,
`realtimeInput.audio` as base64 `audio/pcm;rate=16000`, `audioStreamEnd`,
and in `serverContent` the `interimInputTranscription`, the
`inputTranscription` (VERBATIM mode: each final piece is appended), and
`turnComplete` / `generationComplete`; a session lasts at most ten
minutes.)
"""

import base64
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype.realtime import clean

HOST = "generativelanguage.googleapis.com"
DEFAULT_URL = (
    f"wss://{HOST}/ws/google.ai.generativelanguage.v1beta."
    "GenerativeService.BidiGenerateContent"
)
DEFAULT_MODEL = "gemini-transcribe-live-1"
DEFAULT_SILENCE_MS = 300  # transcription.gemini_silence_ms: finals come sooner (#175)
RATE = 16000  # audio/pcm;rate=16000, the rate TalkType records at: no resampling
MIME_TYPE = f"audio/pcm;rate={RATE}"
# "About 100 ms per message": a backlog after a slow connect goes out in
# messages of this size.
CHUNK_BYTES = RATE * 2 // 10
# customVocabulary: "up to 1,000 terms".
VOCABULARY_TERMS = 1000
# A session lasts at most ten minutes: the recording's maximum length
# (autostop) must stay below it, or the server ends the stream.
SESSION_LIMIT_S = 600
# The session's clock starts at the connection, before the setup: connecting
# and setting up take part of it, so a recording must end this much sooner.
SESSION_MARGIN_S = 30
# The query parameter that carries the key.
KEY_PARAM = "key"
# Region added to a bare language code: BCP-47 codes with a region are
# what the API documents (`de-DE`), so a bare code is completed to its
# most common region. Another bare code, and every regional one, goes as
# given. To be checked by the live test.
REGIONS = {
    "en": "en-US",
    "de": "de-DE",
    "fr": "fr-FR",
    "es": "es-ES",
    "pt": "pt-BR",
    "it": "it-IT",
    "nl": "nl-NL",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "zh": "zh-CN",
    "ru": "ru-RU",
    "pl": "pl-PL",
    "sv": "sv-SE",
    "da": "da-DK",
    "fi": "fi-FI",
    "tr": "tr-TR",
    "hi": "hi-IN",
}
# Google API keys are "AIza" and 35 more characters; anything as long
# that looks like a key is cut from messages.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{24,}(?![A-Za-z0-9_\-])")
# What an error says about the session's end by the server.
_QUERY_KEY = re.compile(r"([?&]" + KEY_PARAM + r"=)[^&\s\"']*")


def language(code: str | None) -> list[str]:
    """`languageCodes`: the configured code as BCP-47 (`en` as `en-US`,
    `pt_BR` as `pt-BR`); empty, which makes the server detect the language,
    without one."""
    if not isinstance(code, str) or not code.strip():
        return []
    if code.strip().lower() == "auto":
        return []  # detection
    parts = re.split(r"[-_]", code.strip())
    base = parts[0].lower()
    if len(parts) == 1:
        return [REGIONS.get(base, base)]
    return [f"{base}-{'-'.join(p.upper() if len(p) == 2 else p.title() for p in parts[1:])}"]


def vocabulary_that_fit(terms: list[str]) -> list[str]:
    """The terms Gemini takes: at most VOCABULARY_TERMS, in their order,
    none empty."""
    return [t for t in terms if isinstance(t, str) and t.strip()][:VOCABULARY_TERMS]


def stream_url(base: str) -> str:
    """The WebSocket URL without a key: `base` without a `key` parameter
    in its query. This is the URL that goes into logs."""
    parts = urllib.parse.urlsplit(base)
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k != KEY_PARAM
    ]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def connect_url(base: str, key: str) -> str:
    """The URL to connect to, with the key in its query. Never to be
    logged, printed or put into a message: hand it to the connection
    only."""
    parts = urllib.parse.urlsplit(stream_url(base))
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    query.append((KEY_PARAM, key))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def model_name(model: str) -> str:
    """The model as the setup names it: `models/<model>`."""
    return model if model.startswith("models/") else f"models/{model}"


def silence_ms(value) -> int | None:
    """The VAD silence in milliseconds that `value` asks for: None for 0,
    None, or anything but a positive whole number (Google's default then)."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def setup(
    model: str,
    code: str | None,
    vocabulary: list[str] | None = None,
    silence: int | None = None,
) -> dict:
    """The first message: text responses only, the transcription with the
    languages (none: detection) and the vocabulary. The default mode,
    VERBATIM, appends each final piece; SMART's cumulative text is not
    supported. With `silence` (ms, `transcription.gemini_silence_ms`) the
    server's voice activity detection ends a turn after that much silence,
    sooner than its default (#175); 0 or None sends nothing."""
    transcription: dict = {"languageCodes": language(code)}
    terms = vocabulary_that_fit(vocabulary or [])
    if terms:
        transcription["customVocabulary"] = terms
    message: dict = {
        "setup": {
            "model": model_name(model),
            "generationConfig": {"responseModalities": ["TEXT"]},
            "inputAudioTranscription": transcription,
        }
    }
    silence = silence_ms(silence)
    if silence:
        message["setup"]["realtimeInputConfig"] = {
            "automaticActivityDetection": {
                "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                "silenceDurationMs": silence,
            }
        }
    return message


def chunks(pcm: bytes) -> list[dict]:
    """The realtimeInput messages that send `pcm` (16-bit little-endian
    mono at RATE), at most CHUNK_BYTES each; none for no audio."""
    return [
        {
            "realtimeInput": {
                "audio": {
                    "data": base64.b64encode(pcm[i : i + CHUNK_BYTES]).decode("ascii"),
                    "mimeType": MIME_TYPE,
                }
            }
        }
        for i in range(0, len(pcm), CHUNK_BYTES)
    ]


def end() -> dict:
    """No more audio: the server finishes what it has heard."""
    return {"realtimeInput": {"audioStreamEnd": True}}


def too_long(max_s) -> bool:
    """Whether a recording of `max_s` seconds (0: no limit) may outlast
    the session's SESSION_LIMIT_S less SESSION_MARGIN_S for connecting and
    the setup."""
    return not max_s or max_s > SESSION_LIMIT_S - SESSION_MARGIN_S


@dataclass
class Transcript:
    """Gemini's messages as text to write.

    `inputTranscription` pieces are final (VERBATIM): each is written as it
    arrives, a space before it. `interimInputTranscription` is the
    hypothesis, kept in `interim` for the Emacs tail. `turnComplete` and
    `generationComplete` end a turn, and after the stream's end
    (`audioStreamEnd`) the first of them is the answer.

    The docs leave open what the server sends after `audioStreamEnd` when
    nothing is left to say, so two waits decide by the `now` clock (the
    session passes time.monotonic) instead: a final piece after the end is
    only `settling`, and done() comes `grace` seconds later unless a turn
    ends first; and with nothing heard at all after the end, done() comes
    `quiet` seconds after it was sent. An end by either wait is a guess,
    which `uncertain` says: the session then keeps the recording for the
    retry key. The exception (#177): when the last turn had ended after its
    text and nothing came since, the end waits only `done_quiet` seconds
    (default `quiet`) for words no interim announced and is then answered
    and **not** `uncertain`; any text in that time brings back the normal
    waits. Same interface as `elevenlabs.Transcript`.
    """

    grace: float = 0.0
    quiet: float = 0.0
    now: object = None  # () -> seconds; the session passes time.monotonic
    interim: str = ""  # the latest interim hypothesis, "" after a final piece
    error: str | None = None  # the first error that ends the session
    refused: bool = False  # the server refused the key: read it again
    # "no", "sent" (the end), "settling" (a final piece after it), then
    # "answered"
    final_commit: str = "no"
    sent_at: float = 0.0
    settled_at: float = 0.0
    uncertain: bool = False  # done() by a wait, not by a turn's end
    heard_at: float = 0.0  # latest interim text after the end: quiet counts from here
    secret: str = ""  # the session's key, cut from error texts whatever its form
    # Text (interim or final) received after the end was sent: only then does
    # a turn end answer. One before it may belong to speech from before.
    heard_after_end: bool = False
    # The final pieces written so far, and the latest non-empty interim
    # text (cumulative: the whole session so far, which the server's final
    # text is not after a pause, #173); flush() completes the one from the other.
    finals: list = field(default_factory=list)
    last_interim: str = ""
    log: object = None  # (text) -> None; one line when the interim completes the finals
    completed: bool = False
    failed: bool = False  # the session failed: flush() adds nothing
    # The interim restarts with each turn (#175), so completion works per
    # turn: `turn_finals` are the finals since the turn began, `turn_words`
    # the words written for it (finals, and with `type_interim` the stable
    # interim words typed ahead of them; after a final that contradicted
    # them, the final's words, #179), `turn_prev` the latest interim's and
    # `turn_before` the one before it
    # words. A turn's end resets them, unless it is the answer: flush() then
    # needs them.
    type_interim: bool = False  # write stable interim words before the final (#175)
    turn_finals: list = field(default_factory=list)
    turn_words: list = field(default_factory=list)
    turn_prev: list = field(default_factory=list)
    typed_ahead: bool = False  # interim words were typed in this turn
    turn_before: list = field(default_factory=list)
    turn_aligned: bool = False  # a final was aligned with typed words (#179)
    # The latest thing heard was a turn's end, after text: nothing is in
    # flight, so the stream's end needs no wait (#177).
    turn_ended: bool = False
    # Text (interim or final) arrived since the latest turn end: only a turn
    # end that closes such text sets `turn_ended`; a late end for earlier
    # speech, after a new phrase began, must not shorten the wait.
    text_since_end: bool = False
    turns: int = 0  # turn ends that closed text, for the short-wait log line
    # committing() after a turn's end: the stream's end waits only this long
    # (`done_quiet`) for words that no interim announced; any text ends that
    # short wait, the normal ones apply (#177).
    # None: the `quiet` value, so a caller that sets only `quiet` never
    # answers at once.
    done_quiet: float | None = None
    short_wait: bool = False

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered":
            return []
        if "error" in event:
            self.error = self.error or _reason(event.get("error"), self.secret)
            self.refused = self.refused or _refused(event.get("error"))
            return []
        content = event.get("serverContent")
        if not isinstance(content, dict):
            return self._voice_activity(event)  # a message without content
        out: list[tuple[str, bool]] = []
        interim = _text(content.get("interimInputTranscription"))
        if interim is not None:
            self.interim = interim.strip()
            if self.interim:
                self.turn_ended = self.short_wait = False
                self.text_since_end = True
                self.last_interim = self.interim
                out.extend(self._type_stable(self.interim))
            if self.interim and self.final_commit in ("sent", "settling"):
                self.heard_after_end = True
                self.final_commit = "sent"  # more words: their turn ends next
                self.heard_at = self._now()  # silence counts from this text
        final = _text(content.get("inputTranscription"))
        if final is not None:
            self.interim = ""
            if self.final_commit in ("sent", "settling") and final.strip():
                # An empty or whitespace-only piece is no text: it changes
                # no wait and does not make the end a guess (#177).
                self.final_commit = "settling"
                self.settled_at = self._now()
                self.heard_after_end = True
            if final.strip():
                self.turn_ended = self.short_wait = False
                self.text_since_end = True
                self.finals.append(final.strip())
                self.turn_finals.append(final.strip())
                piece = self._final_piece(final.strip())
                if piece:
                    out.append((" " + piece, False))
                if _continues([self.last_interim], " ".join(self.turn_finals)) is not None:
                    # An older, shorter hypothesis than the finals: stale.
                    self.last_interim = ""
        if content.get("turnComplete") or content.get("generationComplete"):
            self.interim = ""
            if self.final_commit in ("sent", "settling") and self.heard_after_end:
                self.final_commit = "answered"  # else an earlier turn's end
            out.extend(self._turn_end())
        # After the text it came with: an ACTIVITY_END next to a final must
        # not reset the turn before that final is handled. The server sends
        # it top level, usually with an empty serverContent; inside is
        # accepted too.
        out.extend(self._voice_activity(content))
        out.extend(self._voice_activity(event))
        return out

    def _voice_activity(self, holder: dict) -> list[tuple[str, bool]]:
        """`ACTIVITY_END` (a `voiceActivity` in the message or in
        `serverContent`) ends the turn whose final has arrived, unless the
        answer's text is still being collected. Before the final it changes
        nothing: the turn's words and interim stay for it (the server's
        order is final, generationComplete, ACTIVITY_END, but nothing relies
        on it)."""
        activity = holder.get("voiceActivity")
        if not isinstance(activity, dict):
            return []
        kind = activity.get("type", activity.get("voiceActivityType"))
        if kind == "ACTIVITY_START":
            # New speech: its text is in flight, so the last turn is no
            # longer the end and the short wait gives way to the normal ones
            # (#177). The current turn's buffers stay.
            self.turn_ended = self.short_wait = False
            return []
        if kind != "ACTIVITY_END":
            return []
        waiting = self.final_commit in ("sent", "settling") and self.heard_after_end
        if waiting or not self.turn_finals:
            return []
        return self._turn_end()

    def _turn_end(self) -> list[tuple[str, bool]]:
        """A turn ends. Its interim words after its finals are written (the
        server's final text may stop at a pause, #173), then the turn is
        forgotten: the next interim restarts, so the finals and words of
        this one are no longer compared with it. The turn-end marker
        releases held numbers and replacements. The answer keeps its state
        for flush()."""
        out: list[tuple[str, bool]] = []
        if self.final_commit != "answered":
            rest = "" if self.failed else self._completion()
            if rest:
                out.append((" " + rest, False))
            self.turn_finals, self.turn_words = [], []
            self.turn_prev, self.turn_before = [], []
            self.last_interim, self.typed_ahead, self.turn_aligned = "", False, False
            self.turn_ended = self.text_since_end and bool(self.finals)
            self.turns += self.turn_ended
            self.text_since_end = False
        out.append(("", True))
        return out

    def _completion(self) -> str:
        """The interim's words after the words written for this turn. An
        interim that does not continue them adds nothing and sets
        `uncertain`. Logs counts only."""
        rest = completion(self.turn_words, self.last_interim)
        counts = f"{len(self.turn_words)} written words"
        if rest is None and self.turn_aligned:
            # The interim follows the typed words, the turn's words are the
            # final's since the alignment: align the interim the same way,
            # so its words after them are not lost (#179). Still uncertain.
            words = self.last_interim.split()
            rest = " ".join(words[aligned(self.turn_words, words):])
        if rest is None:
            self.uncertain = True
            self._log(
                f"gemini: the interim text ({len(self.last_interim.split())} words) "
                f"does not continue the {counts}; nothing added"
            )
            return ""
        if rest:
            self._log(
                f"gemini: completed the final text from the interim: "
                f"{len(rest.split())} words added to {counts}"
            )
        return rest

    def _type_stable(self, interim: str) -> list[tuple[str, bool]]:
        """With `type_interim`: the words of this turn's interim that the
        last two interims agree on, the last word too (`agreed`: Gemini's
        interims hold whole words, #179), after the words already written.
        Never retracts: words that no longer start with them write nothing."""
        self.turn_before, self.turn_prev = self.turn_prev, interim.split()
        return self.catch_up()

    def catch_up(self) -> list[tuple[str, bool]]:
        """The agreed words of the last two interims not written yet. The
        session calls it once typing is decided (#179), so the words heard
        before the route was known are typed at once, not at the next
        interim."""
        if not self.type_interim or self.failed:
            return []
        stable = agreed(self.turn_before, self.turn_prev)
        rest = completion(self.turn_words, " ".join(stable))
        if not rest:
            return []
        self.turn_words.extend(rest.split())
        self.typed_ahead = True
        return [(" " + rest, False)]

    def _final_piece(self, piece: str) -> str:
        """The text of a final piece to write. Normally all of it. After
        interim words were typed (`type_interim`), only the final words
        after the ones written. A final that contradicts them is aligned
        with them (`aligned`, #179): its words after the typed ones are
        written, nothing typed is retracted, and the end is `uncertain`."""
        if not self.typed_ahead:
            self.turn_words.extend(piece.split())
            return piece
        whole = " ".join(self.turn_finals)
        rest = completion(self.turn_words, whole)
        if rest is not None:  # "" when the final stops short of what was typed
            self.turn_words.extend(rest.split())
            return rest
        self.uncertain = True
        words = whole.split()
        at = aligned(self.turn_words, words)
        if at > len(words):
            return ""  # it stops short of the typed words: a later final aligns
        self.turn_aligned = True
        typed, rest = len(self.turn_words), words[at:]
        self.turn_words = words  # later finals continue the final's words
        self._log(
            f"gemini: the final text ({len(words)} words) contradicts the {typed} "
            f"words typed from the interim; aligned after its word {at}, "
            f"{len(rest)} words written"
        )
        return " ".join(rest)

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def committing(self):
        """The end of the stream is sent next; done() waits for its answer."""
        if self.final_commit == "no":
            self.final_commit = "sent"
            self.sent_at = self._now()
            # The last turn is complete and nothing came after its end: a
            # short wait for words no interim announced (#177).
            self.short_wait = self.turn_ended

    def end_sent(self):
        """The end of the stream has been sent (the send may have blocked):
        the quiet wait counts from now."""
        if self.final_commit == "sent":
            self.sent_at = self._now()

    def close_settling(self) -> bool:
        """The server closed cleanly while the last words settle: nothing
        more can come, but no turn end confirmed it, so it is a guess
        (`uncertain`). True if that was the state."""
        if self.final_commit == "settling":
            self.final_commit, self.uncertain = "answered", True
            return True
        return False

    def done(self) -> bool:
        if self.final_commit == "settling" and self._now() - self.settled_at >= self.grace:
            self.final_commit, self.uncertain = "answered", True
        elif self.final_commit == "sent" and self.short_wait:
            wait = self.quiet if self.done_quiet is None else self.done_quiet
            if self._now() - self.sent_at >= wait:
                self.final_commit = "answered"  # nothing came: complete, not a guess
                words = sum(len(f.split()) for f in self.finals)
                self._log(
                    f"gemini: answered after the short wait ({self.turns} turns, "
                    f"{words} words), nothing after the last turn"
                )
        elif (
            self.final_commit == "sent"
            and self._now() - max(self.sent_at, self.heard_at) >= self.quiet
        ):
            self.final_commit, self.uncertain = "answered", True
        return self.final_commit == "answered"

    def flush(self) -> str:
        """The words the server's final text left out (#173), once the stream
        has ended: by a turn's end or by a wait (a wait completes too, and
        stays `uncertain`). Never after a failure.

        After a pause the final text stops at the first pause while the
        interim text holds everything. If the interim's words start with
        the finals' words (case and punctuation aside), its remaining words
        are the completion; if not, nothing is added and the end is
        `uncertain`, so the recording stays for the retry key."""
        if self.final_commit != "answered" or self.completed or self.failed:
            return ""
        rest = self._completion()
        self.completed = True  # only once the words are known
        return " " + rest if rest else ""

    def _log(self, message: str) -> None:
        if self.log:
            try:
                self.log(message)
            except Exception:
                pass  # a diagnostic never costs the completion

    def _now(self) -> float:
        return self.now() if self.now else 0.0


def _word(word: str) -> str:
    """A word for comparing: lower case, without punctuation."""
    return "".join(c for c in word.casefold() if c.isalnum())


def agreed(previous: list, current: list) -> list:
    """The leading words of `current` that `previous` has too, compared
    without case and punctuation, the last one included: Gemini's interims
    hold whole words (#179), unlike Whisper's passes, for which
    `streaming.stable_prefix` holds the last word back."""
    count = 0
    for old, new in zip(previous, current):
        if _word(old) != _word(new):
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
    target = "".join(_word(w) for w in typed)
    letters = ""
    for i in range(len(final) + 1):
        if letters == target:
            return i
        if i < len(final):
            letters += _word(final[i])
            if len(letters) > len(target):
                break
    guess = len(typed)
    last = _word(typed[-1]) if typed else ""
    after = [j + 1 for j, word in enumerate(final) if last and _word(word) == last and abs(j + 1 - guess) <= 2]
    return min(after, key=lambda i: (abs(i - guess), i)) if after else guess


def completion(finals: list, interim: str) -> str | None:
    """The part of `interim` after the words of `finals` ("" if nothing
    follows), None if a word differs, compared word by word without case
    and punctuation. An interim that runs out before the finals' words do
    lags behind them (#177): nothing is missing, "". Without interim text
    nothing is known to be missing: ""."""
    rest = _continues(finals, interim)
    if rest is None and _continues([interim], " ".join(finals)) is not None:
        return ""
    return rest


def _continues(finals: list, interim: str) -> str | None:
    """`completion` for an interim that must hold all of the finals' words:
    None if it runs out first or a word differs."""
    heard = interim.split()
    i = 0
    for word in " ".join(finals).split():
        want = _word(word)
        if not want:
            continue
        while i < len(heard) and not _word(heard[i]):
            i += 1
        if not heard:
            return ""
        if i >= len(heard) or _word(heard[i]) != want:
            return None
        i += 1
    rest = heard[i:]
    return " ".join(rest) if any(_word(w) for w in rest) else ""


def _text(piece) -> str | None:
    """The `text` of a transcription object, cleaned; None if the message
    has no such object."""
    if not isinstance(piece, dict):
        return None
    return clean(piece.get("text"))


def _refused(error) -> bool:
    if not isinstance(error, dict):
        return False
    status = str(error.get("status") or "").upper()
    return error.get("code") in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED")


def scrub(text: str, secret: str = "") -> str:
    """`text` without the session's key (exact, any length), a `key=`
    query value, or a key-like run."""
    if secret:
        text = text.replace(secret, "[redacted]")
    text = _QUERY_KEY.sub(r"\1[redacted]", text)
    return _KEY_LIKE.sub("[redacted]", text)


def _reason(error, secret: str = "") -> str:
    """An error's text and status, for the log: shortened, anything that
    looks like a key (or a `key=` in a URL) cut out, control characters as
    spaces."""
    if not isinstance(error, dict):
        text = str(error) if error else "unknown error"
    else:
        text = str(error.get("message") or "unknown error")
        status = error.get("status")
        if status:
            text = f"{text} ({status})"
    return clean(scrub(text, secret))[:200].strip()
