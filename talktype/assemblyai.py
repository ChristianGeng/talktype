"""AssemblyAI streaming speech-to-text (#215), without the network.

`stream_engine: assemblyai-realtime` sends the recording while you speak
over a WebSocket. AssemblyAI answers with `Turn` messages: while someone
speaks, partial ones (`end_of_turn` false) with the turn's text so far, and
one with `end_of_turn` true when the turn is over. The final text of a turn
is written; partial text only goes to the Emacs tail and, with
`transcription.type_interim`, is typed ahead of its final
(`interim.Segment`). This module holds what can be tested without network,
X11 or audio: the URL, the audio messages, the end of the session and
`Transcript`, which turns the server's messages into text to write. The
connection is `realtime.connect(..., header="Authorization")`: the key
alone, without a scheme.

As documented (December 2026), the protocol detail and where it is from:
https://assemblyai.com/docs/streaming/api-spec/streaming-websocket.md
(endpoints `wss://streaming.assemblyai.com/v3/ws`, and US and EU hosts; the
key in the `Authorization` header "no `Bearer` prefix"; the query parameters
`speech_model`, `encoding` (`pcm_s16le`, the default), `sample_rate`,
`language_codes` ("Bias list of language codes, not a filter"),
`keyterms_prompt` ("Max 100 terms"); binary audio of 20 to 1000 ms, 50 to
100 ms recommended; the `Terminate` message; the server's `Begin`, `Turn`
(`turn_order`, `end_of_turn`, `turn_is_formatted`, `transcript`, `words`)
and `Termination`)
https://assemblyai.com/docs/streaming/getting-started/transcribe-streaming-audio.md
(`Terminate` "finalizes the open turn"; keep the connection open to receive
the last final; "Sessions are billed for their full open duration")
https://assemblyai.com/docs/streaming/prompting-and-keyterms.md (the
`keyterms_prompt` array is JSON-encoded in the query; at most 100 terms of
50 characters, longer ones ignored)
https://assemblyai.com/docs/streaming/turn-detection.md (for
assemblyai-stt-3-7-realtime: partials re-transcribe only recent audio, the
final re-transcribes the whole turn; noise can give "SpeechStarted followed
by an empty final, which clients should ignore"; "Ending the session also
finalizes any open turn")
https://assemblyai.com/docs/streaming/common-session-errors-and-closures.md
(the `Error` message with `error_code` and `error`; "Input duration
violation ... Expected between 20 and 1000 ms", "Audio Transmission Rate
Exceeded"; authentication failures are close code 1008, "Unauthorized
Connection: ...")
https://assemblyai.com/docs/faq/language-support-for-real-time-transcription.md
(German is one of the 32 languages every real-time model handles,
`assemblyai-stt-3-7-realtime` included; streaming takes no `language_code`)
https://www.assemblyai.com/docs/billing-and-pricing.md and
https://www.assemblyai.com/docs/streaming/message-sequence.md (streaming is
billed by session duration; seen live, 2026-12-17: `Termination` carries
`audio_duration_seconds` and `session_duration_seconds`, which `Transcript`
keeps and the usage file counts)

Seen live and in none of these pages: `{"type": "SpeechStarted",
"timestamp": ..., "confidence": ...}`. It changes nothing in `Transcript`.
https://assemblyai.com/docs/streaming/select-the-speech-model.md
(`assemblyai-stt-3-7-realtime` for notetakers and live captions, the
`-agent` model for voice agents)
"""

import json
import math
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "wss://streaming.assemblyai.com/v3/ws"
# The US and EU endpoints are the vendor's too (streaming-websocket.md).
REGION_HOSTS = ("streaming.us.assemblyai.com", "streaming.eu.assemblyai.com")
DEFAULT_MODEL = "assemblyai-stt-3-7-realtime"
RATE = 16000  # pcm_s16le at the rate TalkType records at: no resampling
# 100 ms per message (the recommended 50 to 100 ms); a message must be
# 20 to 1000 ms, or the server closes with 3007 (input duration violation).
CHUNK_BYTES = RATE * 2 // 10
MIN_BYTES = RATE * 2 * 20 // 1000
KEYTERMS = 100
# Codes that ask a provider to detect the language (language.DETECT; not
# imported: language imports capabilities, which imports this module).
DETECT = ("multi", "auto")
KEYTERM_CHARS = 50
# The query's parameters TalkType decides; the URL's other ones are kept.
FIXED = {"encoding": "pcm_s16le", "sample_rate": str(RATE)}
# Close code and text of a refused key: "Unauthorized Connection: ...".
REFUSED_CODE = 1008
_UNAUTHORIZED = "unauthorized connection"
# Anything as long as a key that looks like one is cut from error texts.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9])")
# A last provisional word ending so is complete; else it may still grow.
_WORD_END = (".", ",", "!", "?", ";", ":")


def language(code: str | None) -> str | None:
    """The language hint: the language part of a code (`de` for `de-AT`),
    lower case; None without one, or for `multi` / `auto` (detection codes
    of other providers; AssemblyAI has no such code and then detects)."""
    if not isinstance(code, str) or not code.strip():
        return None
    part = re.split(r"[-_]", code.strip(), maxsplit=1)[0].lower()
    return None if part in DETECT else part


def keyterms_that_fit(terms: list[str] | None) -> list[str]:
    """The terms AssemblyAI keeps: at most KEYTERMS, in their order, each of
    at most KEYTERM_CHARS characters (longer ones it ignores)."""
    return [t for t in (terms or []) if len(t) <= KEYTERM_CHARS][:KEYTERMS]


def stream_url(
    base: str, model: str, code: str | None, keyterms: list[str] | None = None
) -> str:
    """The WebSocket URL: model, audio format, the language hint
    (`language_codes`, a JSON list) and the vocabulary (`keyterms_prompt`,
    a JSON list) in the query, the URL's other parameters kept. Never the
    key: it goes in a header."""
    parts = urllib.parse.urlsplit(base)
    fixed = {"speech_model": model, **FIXED}
    if language(code):
        fixed["language_codes"] = json.dumps([language(code)])
    kept = keyterms_that_fit(keyterms)
    if kept:
        fixed["keyterms_prompt"] = json.dumps(kept, ensure_ascii=False)
    query = [
        (k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k not in fixed
    ] + list(fixed.items())
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def chunks(pcm: bytes) -> list[bytes]:
    """The binary messages that send `pcm`, each 20 to 1000 ms: pieces of
    CHUNK_BYTES, a remainder under 20 ms joined to the piece before it, or
    (all there is) padded with silence. None for no audio."""
    pieces = [pcm[i : i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]
    if pieces and len(pieces[-1]) < MIN_BYTES:
        if len(pieces) > 1:
            last = pieces.pop()
            pieces[-1] += last
        else:
            pieces[0] += bytes(MIN_BYTES - len(pieces[0]))
    return pieces


def terminate() -> dict:
    """The end of the session: finalizes the open turn, then the server
    sends Termination and closes."""
    return {"type": "Terminate"}


def is_interim(event: dict) -> bool:
    """Whether a message is a partial turn."""
    return (
        isinstance(event, dict)
        and event.get("type") == "Turn"
        and event.get("end_of_turn") is not True
        and isinstance(event.get("transcript"), str)
    )


@dataclass
class Transcript:
    """AssemblyAI's messages as text to write.

    A turn's final text (`end_of_turn`) is written whole, once per
    `turn_order` (a formatted repeat of it is ignored), and ends a turn,
    which releases a held number. The partial text, which AssemblyAI may
    still revise, is `interim`, the Emacs tail. After the `Terminate`
    message (`committing`) `Termination` answers; a turn still open then
    is written from its partial text and sets `uncertain`, so the
    recording is kept for the retry key. Same interface as
    `soniox.Transcript`.

    With `type_interim` (#186, outside Emacs) the words two partial results
    agree on are written before the final (`interim.Segment`); the last
    word only once a space or a sentence mark follows it. A final that
    contradicts typed words sets `uncertain`.
    """

    interim: str = ""  # the open turn's partial text
    error: str | None = None  # the first error, which ends the session
    refused: bool = False  # the key was refused: read it again
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    final_commit: str = "no"  # "no", "sent" (Terminate), "answered"
    type_interim: bool = False
    uncertain: bool = False
    log: object = None  # (text) -> None; counts only
    segment: Segment = field(default_factory=lambda: Segment(name="assemblyai"))
    gap: bool = True  # a space goes before the next text: a phrase starts
    done_turns: set = field(default_factory=set)  # turn_order values written
    # What Termination says AssemblyAI bills (None: no Termination came).
    session_duration_seconds: float | None = None
    audio_duration_seconds: float | None = None

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered" or not isinstance(event, dict):
            return []
        kind = event.get("type")
        if kind == "Error":
            text = _reason(event)
            self.error = self.error or text
            self.refused = self.refused or _refused(event)
            # "Insufficient Funds", per
            # https://www.assemblyai.com/docs/speech-to-text/streaming (error codes);
            # "Too many concurrent sessions" is a limit, never credit.
            self.quota = self.quota or credit.lacks(event.get("error"))
            return []
        self._sync()
        if kind == "Termination":
            # A later message without a usable value keeps an earlier one.
            session = _seconds(event.get("session_duration_seconds"))
            audio = _seconds(event.get("audio_duration_seconds"))
            if session is not None:
                self.session_duration_seconds = session
            if audio is not None:
                self.audio_duration_seconds = audio
            return self._termination()
        if kind != "Turn" or not isinstance(event.get("transcript"), str):
            return []
        text = clean(event["transcript"]).strip()
        if event.get("end_of_turn") is True:
            return self._end_of_turn(event.get("turn_order"), text)
        self.interim = text
        if not text:
            return []
        # Also while typing is not (yet) decided: the segment keeps the
        # results, and catch_up() types the agreed words once it is.
        typed = self.segment.interim(" ".join(self._typable(text)))
        return [(self._spaced(" " + typed), False)] if typed else []

    def _end_of_turn(self, order, text: str) -> list[tuple[str, bool]]:
        if order is not None and order in self.done_turns:
            return []  # the same turn again (formatted): already written
        self.interim = ""
        if not text:
            # Typed words on screen that were not heard after all: keep the
            # recording. The order stays open for a later non-empty final.
            self.uncertain = self.uncertain or self.segment.typed_ahead
            self.segment.final("")
            return []
        self.done_turns.add(order)
        out = []
        written = self._final(text)
        if written:
            out.append((written, False))
        # A final covers the whole turn: typed words it left unconfirmed
        # (carry) are uncertain, and belong to no later turn, which must
        # not skip its own opening words as a revision of them.
        self.uncertain = self.uncertain or self.segment.uncertain or bool(self.segment.carry)
        self.segment.carry = []
        self.gap = True
        out.append(("", True))
        return out

    def _termination(self) -> list[tuple[str, bool]]:
        if self.final_commit != "sent":
            return []
        out = []
        if self.interim:  # Terminate should have finalized it
            written = self.flush()
            if written:
                out.append((written, False))
        self.final_commit = "answered"
        return out

    def _final(self, text: str) -> str:
        """Final text to write: all of it, or after typed-ahead words only
        the words after them."""
        if self.segment.typed_ahead:
            rest = self.segment.final(text)
            self.uncertain = self.uncertain or self.segment.uncertain
            return self._spaced(" " + rest) if rest else ""
        self.segment.final(text)
        return self._spaced(" " + text if self.gap else text)

    def _spaced(self, raw: str) -> str:
        """`raw` as written: the first text of a phrase gets its space."""
        self.gap = False
        return raw

    def _typable(self, raw: str) -> list[str]:
        """The partial words that may be typed: the last one only once
        whitespace or a sentence mark follows it (a word may still grow)."""
        words = raw.split()
        if words and not (raw[-1:].isspace() or raw[-1:] in _WORD_END):
            words = words[:-1]
        return words

    def handle(self, event: dict) -> str:
        """The text to write for the message."""
        return "".join(text for text, _ in self.feed(event))

    def catch_up(self) -> list[tuple[str, bool]]:
        """The agreed partial words not written yet, once typing is decided."""
        self._sync()
        typed = self.segment.catch_up()
        return [(self._spaced(" " + typed), False)] if typed else []

    def _sync(self) -> None:
        self.segment.on, self.segment.log = self.type_interim, self.log

    def committing(self):
        """Terminate is sent next; done() waits for Termination."""
        if self.final_commit != "answered":
            self.final_commit = "sent"

    def done(self) -> bool:
        return self.final_commit == "answered"

    def flush(self) -> str:
        """After a failure or a timeout, or at a Termination that left a
        turn open: its partial text as final, which sets `uncertain`."""
        text, self.interim = self.interim, ""
        if not text:
            return ""
        self._sync()
        self.uncertain = True
        return self._final(text)


def _seconds(value) -> float | None:
    """A duration Termination reports: a finite number of at least 0, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def refused_text(text: str) -> bool:
    """Whether a failure text says the key was refused: AssemblyAI closes
    with code 1008 and "Unauthorized Connection: ..." (no HTTP status)."""
    return _UNAUTHORIZED in str(text).lower()


def _refused(event: dict) -> bool:
    return event.get("error_code") == REFUSED_CODE or refused_text(event.get("error") or "")


def scrub(text: str, secret: str = "") -> str:
    """`text` without the session's key (exact, any length) or a key-like run."""
    if secret:
        text = text.replace(secret, "[redacted]")
    return _KEY_LIKE.sub("[redacted]", text)


def _reason(event: dict) -> str:
    """An Error message's text and code, for the log, with anything that
    looks like a key cut out and control characters as spaces."""
    message = event.get("error")
    text = str(message) if message else "unknown error"
    if event.get("error_code") is not None:
        text = f"{text} ({event['error_code']})"
    return clean(scrub(text))[:300].strip()
