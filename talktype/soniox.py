"""Soniox real-time transcription (#200), without the network.

`stream_engine: soniox-realtime` sends the recording while you speak over
a WebSocket. The server answers with tokens (words, pieces of words and
spaces), each provisional (`is_final` false: it may still change) or final
(sent once, never revised). Final tokens are written as they arrive, whole
words at a time; the provisional ones are the Emacs tail and, with
`transcription.type_interim`, the words typed ahead (`interim.Segment`).
This module holds what can be tested without network, X11 or audio: the
start request, the audio messages, the end of the stream and
`Transcript`, which turns the server's responses into text to write. The
connection itself is `realtime.connect` with `Authorization: Bearer`.

As documented (December 2026):
https://docs.soniox.com/api-reference/stt/websocket-api (URL, the key sent
with the connection: "the Authorization header or the protocols list";
the start request's `api_key` is deprecated and refused from 15 January
2027; the start request's fields; audio as binary frames of at most
2,097,144 bytes; the end: "an empty text frame ... An empty binary frame is
an empty audio chunk and does not end the stream"; the finished response;
the error response with error_code, error_type and error_message)
https://docs.soniox.com/stt/rt/real-time-transcription (tokens: "Final
tokens are sent only once and never repeated", non-final ones "may
change, disappear, or be replaced"; spaces are tokens too; raw audio as
pcm_s16le with sample_rate and num_channels)
https://docs.soniox.com/stt/rt/endpoint-detection (`<end>`, a final token
after an utterance) and /stt/rt/manual-finalization (`<fin>`)
https://docs.soniox.com/stt/concepts/context (`context.terms`; "Context is
too long: N tokens, the maximum is 8000 tokens")
https://docs.soniox.com/stt/models (stt-rt-v6, the active real-time model)
https://soniox.com/pricing ($0.12 an hour real-time; the full stream's
duration is billed, not only the audio)
"""

import re
import unicodedata
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "wss://stt-rt.soniox.com/transcribe-websocket"
DEFAULT_MODEL = "stt-rt-v6"
RATE = 16000  # pcm_s16le at the rate TalkType records at: no resampling
# One second per message: a backlog after a slow connect goes out in
# pieces, far below the 2,097,144 bytes a message may carry.
CHUNK_BYTES = RATE * 2
# The context may hold 8000 tokens. A token of a byte-level tokenizer covers
# at least one byte, so terms within this many UTF-8 bytes (each with one
# for its separator) normally fit, with room for the rest of the context.
TERM_BYTES = 6000
# Final tokens that mark an end, not words: an endpoint, a finalize.
MARKERS = ("<end>", "<fin>")
# The error codes that mean the key: read it again next time. A 403 counts
# only when its type says permission (`permission_denied`: the key is of the
# wrong type); a rate limit or a spent balance (#153) never does.
REFUSED = (401,)
PERMISSION = 403
# Soniox has two key types: a project key transcribes, an organization key
# reads the balance (#221); neither does both. The prefix tells them apart
# (older keys have none of these: they go on as before).
ORG_PREFIX = "snx_org_"
PROJECT_PREFIX = "snx_proj_"
# Anything as long as a key that looks like one is cut from error texts.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9])")
# A last provisional word ending so is complete; else it may still grow.
_WORD_END = (".", ",", "!", "?", ";", ":")


def key_type(key: str) -> str | None:
    """"organization" or "project" by the key's prefix; None for any other."""
    if isinstance(key, str):
        if key.startswith(ORG_PREFIX):
            return "organization"
        if key.startswith(PROJECT_PREFIX):
            return "project"
    return None


def stream_key_problem(key: str) -> str | None:
    """Why `key` can't dictate, or None; the text never holds the key."""
    if key_type(key) == "organization":
        return (
            f"Soniox organization key (balance only); dictation needs a "
            f"project key ({PROJECT_PREFIX}…)"
        )
    return None


def balance_key_problem(key: str) -> str | None:
    """Why `key` can't read the balance, or None; never holds the key."""
    if key_type(key) == "project":
        return (
            f"Soniox project key (dictation only); the balance needs an "
            f"organization key ({ORG_PREFIX}…)"
        )
    return None


def _is_refused(event: dict) -> bool:
    code = event.get("error_code")
    if code in REFUSED:
        return True
    return code == PERMISSION and "permission" in str(event.get("error_type") or "").lower()


def language(code: str | None) -> str | None:
    """The language hint: the language part of a code (`en` for `en-GB`),
    lower case; None without one (Soniox then detects)."""
    if not isinstance(code, str) or not code.strip():
        return None
    return re.split(r"[-_]", code.strip(), maxsplit=1)[0].lower()


def terms_that_fit(terms: list[str] | None) -> list[str]:
    """Whole terms in their order within TERM_BYTES: the first listed are kept."""
    kept, size = [], 0
    for term in terms or []:
        size += len(term.encode("utf-8")) + 1
        if size > TERM_BYTES:
            break
        kept.append(term)
    return kept


def start(model: str, code: str | None, terms: list[str] | None = None) -> dict:
    """The start request, the first (text) message: model, raw 16 kHz mono
    PCM16, endpoint detection, the language hint and the vocabulary as
    context terms. Never the key: that goes with the connection."""
    request = {
        "model": model,
        "audio_format": "pcm_s16le",
        "sample_rate": RATE,
        "num_channels": 1,
        "enable_endpoint_detection": True,
    }
    if language(code):
        request["language_hints"] = [language(code)]
    kept = terms_that_fit(terms)
    if kept:
        request["context"] = {"terms": kept}
    return request


def chunks(pcm: bytes) -> list[bytes]:
    """The binary messages that send `pcm`, at most CHUNK_BYTES each; none
    for no audio (an empty binary frame would be an empty chunk)."""
    return [pcm[i : i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]


def end() -> str:
    """The end of the stream: an empty text frame, answered by the
    remaining final tokens and the finished response."""
    return ""


def _wide(char: str) -> bool:
    """A character of a script written without spaces (CJK, full-width
    marks): a word, or a word's end, by itself."""
    return bool(char) and unicodedata.east_asian_width(char) in ("W", "F")


def _cut(text: str) -> int:
    """Where the text that may still grow starts: at the last whitespace,
    or after the last wide character; 0 if neither."""
    space = max(text.rfind(" "), text.rfind("\n"), text.rfind("\t"))
    wide = max((i + 1 for i, c in enumerate(text) if _wide(c)), default=0)
    return max(space, wide, 0)


def is_interim(event: dict) -> bool:
    """Whether a response holds provisional tokens."""
    tokens = event.get("tokens")
    return isinstance(tokens, list) and any(
        isinstance(t, dict) and not t.get("is_final") for t in tokens
    )


def _texts(event: dict) -> tuple[str, str, bool]:
    """A response's final text, its provisional text, and whether a final
    marker (<end>, <fin>) came: the token texts as sent, spaces included."""
    tokens = event.get("tokens")
    if not isinstance(tokens, list):
        return "", "", False
    final, provisional, marker = [], [], False
    for token in tokens:
        if not isinstance(token, dict) or not isinstance(token.get("text"), str):
            continue
        text = token["text"]
        if token.get("is_final"):
            if text in MARKERS:
                marker = True
            else:
                final.append(text)
        else:
            provisional.append(text)
    return clean("".join(final)), clean("".join(provisional)), marker


@dataclass
class Transcript:
    """Soniox's responses as text to write.

    Final tokens are written as they arrive, whole words only: a word whose
    tokens are final up to its end (`held`) may still grow by the next
    final token ("do", then "ing"), so it waits until a space follows it,
    in the final or the provisional tokens, or an end marker comes. The
    provisional tokens after the final ones, with the held word, are
    `interim`, the Emacs tail. `<end>` (endpoint detection, after an
    utterance) and `<fin>` end a turn, which releases a held number. After
    the empty text frame (`committing`) the finished response answers.
    Same interface as `realtime.Transcript`.

    With `type_interim` (#186, outside Emacs) the words two provisional
    results agree on are written before they are final
    (`interim.Segment`); a last word counts only once a space or a
    sentence mark follows it. A final that contradicts typed words sets
    `uncertain`.
    """

    interim: str = ""  # the held word and the provisional text after it
    held: str = ""  # final text not written yet: a word that may still grow
    error: str | None = None  # the first error, which ends the session
    refused: bool = False  # the error is 401 or a 403 permission error: read the key again
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    # "no", "sent" (the empty text frame), then "answered" (finished)
    final_commit: str = "no"
    type_interim: bool = False  # write agreed provisional words (#186)
    uncertain: bool = False  # a final contradicted typed words
    log: object = None  # (text) -> None; counts only
    segment: Segment = field(default_factory=lambda: Segment(name="soniox"))
    # A space goes before the next text unless it brings one: at the start
    # and after an endpoint; within a phrase the tokens' own separators.
    gap: bool = True
    last: str = ""  # the last character written

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered" or not isinstance(event, dict):
            return []
        if event.get("error_code") is not None or event.get("error_type"):
            self.error = self.error or _reason(event)
            self.refused = self.refused or _is_refused(event)
            # 402: the balance is used up ("Organization balance exhausted"),
            # https://soniox.com/docs/stt/api-reference/websocket-api (error
            # codes); 429 is a rate limit and never counts.
            self.quota = self.quota or credit.payment_required(event.get("error_code"))
            return []
        final, provisional, marker = _texts(event)
        finished = event.get("finished") is True
        self._sync()
        out = []
        text = self.held + final
        if marker or finished or provisional[:1].isspace():
            whole, self.held = text, ""
        else:
            cut = _cut(text)
            whole, self.held = text[:cut], text[cut:]
        if not whole.strip():
            self.held = whole + self.held  # a separator waits for its word
        else:
            written = self._final(whole)
            if written:
                out.append((written, False))
        if (marker or finished) and self.segment.typed_ahead:
            self._unconfirmed()
        self.interim = (self.held + provisional).strip()
        if marker:
            self.gap = True
            out.append(("", True))
        elif provisional.strip():
            typed = self.segment.interim(" ".join(self._typable(self.held + provisional)))
            if typed:
                out.append((self._spaced(" " + typed), False))
        if finished and self.final_commit == "sent":
            self.final_commit = "answered"
        return out

    def _final(self, raw: str) -> str:
        """Final text to write: as sent, or after typed-ahead words only
        the words after them."""
        if self.segment.typed_ahead:
            rest = self.segment.final(raw.strip())
            self.uncertain = self.uncertain or self.segment.uncertain
            return self._spaced(" " + rest) if rest else ""
        self.segment.final(raw.strip())  # ends the stretch: nothing typed ahead
        return self._spaced(raw)

    def _spaced(self, raw: str) -> str:
        """`raw` with a space before it where a phrase starts, unless it
        brings one or either side is written without spaces."""
        if self.gap and not raw[:1].isspace() and not _wide(raw[:1]) and not _wide(self.last):
            raw = " " + raw
        self.gap = False
        self.last = raw.rstrip()[-1:] or self.last
        return raw

    def _unconfirmed(self) -> None:
        """A phrase ended with typed-ahead words its final didn't confirm:
        they stay on screen, the dictation is uncertain (the recording is
        kept), and none carries into the next phrase."""
        count = len(self.segment.carry) + len(self.segment.words)
        self.uncertain = True
        self.segment = Segment(name="soniox")
        self._sync()
        if self.log:
            self.log(f"soniox: the phrase ended with {count} typed words unconfirmed")

    def _typable(self, raw: str) -> list[str]:
        """The provisional words that may be typed: the last one only once
        whitespace or a sentence mark ends it (a word arrives in pieces)."""
        words = raw.split()
        if words and not (raw[-1:].isspace() or raw[-1:] in _WORD_END):
            words = words[:-1]
        return words

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def catch_up(self) -> list[tuple[str, bool]]:
        """The agreed provisional words not written yet, once typing is decided."""
        self._sync()
        typed = self.segment.catch_up()
        return [(self._spaced(" " + typed), False)] if typed else []

    def _sync(self) -> None:
        self.segment.on, self.segment.log = self.type_interim, self.log

    def committing(self):
        """The empty text frame is sent next; done() waits for finished."""
        if self.final_commit != "answered":
            self.final_commit = "sent"

    def done(self) -> bool:
        return self.final_commit == "answered"

    def flush(self) -> str:
        """After a failure or a timeout: the final words still held."""
        held, self.held = self.held, ""
        if not held.strip():
            return ""
        self._sync()
        return self._final(held)


def scrub(text: str, secret: str = "") -> str:
    """`text` without the session's key (exact, any length) or a key-like run."""
    if secret:
        text = text.replace(secret, "[redacted]")
    return _KEY_LIKE.sub("[redacted]", text)


def _reason(event: dict) -> str:
    """An error response's message, code and type, for the log, with
    anything that looks like a key cut out and control characters as spaces."""
    message = event.get("error_message")
    text = str(message) if message else "unknown error"
    detail = " ".join(
        str(part) for part in (event.get("error_code"), event.get("error_type")) if part
    )
    if detail:
        text = f"{text} ({detail})"
    return clean(scrub(text))[:300].strip()
