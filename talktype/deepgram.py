"""Deepgram Nova-3 (#135), live and pre-recorded, without the network.

`stream_engine: deepgram-realtime` sends the recording while you speak over
a WebSocket and types each final result as it arrives; interim results
(which Deepgram may still revise) only go to the Emacs tail. With
`final_engine: api` and an `api_url` at deepgram.com, the retry sends the
recording to Deepgram's pre-recorded endpoint. This module holds what can
be tested without network, X11 or audio: the URLs (Deepgram takes its
settings in the query), the messages sent (raw PCM, CloseStream),
`Transcript`, which turns the server's messages into text to write, and the
pre-recorded answer's transcript. The connection itself is
`realtime.connect` with `scheme="Token"`.

As documented (December 2026):
https://developers.deepgram.com/reference/speech-to-text/listen-streaming
(query parameters, Results with is_final/speech_final, Metadata,
UtteranceEnd, Error {variant, description}; "Fatal failures close the
socket with a close frame and send no Error message"; audio as "raw binary
WebSocket messages")
https://developers.deepgram.com/docs/authenticating (`Authorization: Token`)
https://developers.deepgram.com/docs/close-stream (CloseStream: the rest,
then "a summary metadata object", then the server closes)
https://developers.deepgram.com/docs/understand-endpointing-interim-results
https://developers.deepgram.com/docs/utterance-end (needs interim_results)
https://developers.deepgram.com/docs/keyterm (Nova-3, one parameter per term)
https://developers.deepgram.com/docs/models-languages-overview (nova-3:
monolingual codes, or `multi` for code-switching)
https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded
"""

import json
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "wss://api.deepgram.com/v1/listen"
DEFAULT_MODEL = "nova-3"
RATE = 16000  # linear16 at the rate TalkType records: no resampling
# One binary message per second of audio at most: a backlog after a slow
# connect goes out in pieces, as for Mistral.
MEDIA_BYTES = RATE * 2
# "Focus on the most important 20-50 terms"; at most 500 tokens in all,
# which 1000 characters stay well under (a token is a few characters).
KEYTERMS = 50
KEYTERM_CHARS = 1000
# Fixed by how TalkType sends the audio and reads the answer: a URL's own
# value for these is replaced.
FIXED = {
    "encoding": "linear16",
    "sample_rate": str(RATE),
    "channels": "1",
    # Interim results feed the Emacs tail and UtteranceEnd; only final
    # ones are typed.
    "interim_results": "true",
}
# Defaults a URL may set otherwise (say, endpointing=500 in deepgram_realtime_url).
DEFAULTS = {
    "smart_format": "true",  # punctuation, numbers as digits, ...
    # 300-500 ms: "Better for conversations where speakers pause
    # mid-thought" (the API's default is 10 ms).
    "endpointing": "300",
    "utterance_end_ms": "1000",
}
# text.verbatim false (#188): no "uh", "um". Deepgram's default already,
# sent so a change of default doesn't change TalkType. A URL's own value
# is kept.
NO_FILLERS = {"filler_words": "false"}
# Deepgram keys are 40 hex digits; anything as long that looks like one is cut.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{24,}(?![A-Za-z0-9])")  # also after "_"


def language(code: str | None) -> str:
    """Deepgram's `language`: the configured code, else `multi` (Nova-3's
    code-switching, which detects the language)."""
    return code or "multi"


def _with(base: str, fixed: dict, defaults: dict, keyterms: list[str]) -> str:
    parts = urllib.parse.urlsplit(base)
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k not in fixed and k != "keyterm"
    ]
    given = {k for k, _ in query}
    query += [(k, v) for k, v in defaults.items() if k not in given]
    query += list(fixed.items())
    query += [("keyterm", term) for term in keyterms]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def stream_url(
    base: str,
    model: str,
    code: str | None,
    keyterms: list[str] | None = None,
    verbatim: bool = True,
) -> str:
    """The WebSocket URL: model, language, the audio format and the defaults
    in the query, the URL's other parameters kept; without `verbatim`,
    `filler_words=false` unless the URL sets it."""
    fixed = {"model": model, "language": language(code), **FIXED}
    defaults = DEFAULTS if verbatim else {**DEFAULTS, **NO_FILLERS}
    return _with(base, fixed, defaults, keyterms_that_fit(keyterms or []))


def keyterms_that_fit(terms: list[str]) -> list[str]:
    """Whole terms in their order, at most KEYTERMS and KEYTERM_CHARS in all:
    the first ones listed are the ones kept."""
    kept, chars = [], 0
    for term in terms[:KEYTERMS]:
        chars += len(term)
        if chars > KEYTERM_CHARS:
            break
        kept.append(term)
    return kept


def media(pcm: bytes) -> list[bytes]:
    """The binary messages that send `pcm` (16-bit at RATE). Never an empty
    one: Deepgram takes an empty message as the end of the stream."""
    return [pcm[i : i + MEDIA_BYTES] for i in range(0, len(pcm), MEDIA_BYTES)]


def close_stream() -> dict:
    """No more audio: the server sends the rest, then Metadata, then closes."""
    return {"type": "CloseStream"}


def _text(event: dict) -> str:
    """The first alternative's transcript of a Results message."""
    channel = event.get("channel")
    alternatives = channel.get("alternatives") if isinstance(channel, dict) else None
    first = alternatives[0] if isinstance(alternatives, list) and alternatives else None
    return clean(first.get("transcript")).strip() if isinstance(first, dict) else ""


@dataclass
class Transcript:
    """Deepgram's messages as text to write.

    Final results (is_final) are never revised and come in order, one per
    stretch of audio: each is written as it arrives, a space before it.
    Interim results are kept in `interim` for the Emacs tail. UtteranceEnd
    (utterance_end_ms, a second without words, as long as the pause after
    which the other engines release a held number) ends a turn; speech_final
    does not: endpointing fires after 300 ms, within "twenty ... two".
    The Metadata after CloseStream ends the transcript. Same interface as
    `realtime.Transcript`.

    With `type_interim` (#186, outside Emacs) the words two interim results
    agree on are written before their final (`interim.Segment`: an interim
    covers the audio since the last final), and a final writes only its
    words after them; one that contradicts them sets `uncertain`.
    """

    interim: str = ""  # the latest interim result, "" after a final one
    error: str | None = None  # the first error that ends the session
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    # "no", "sent" (CloseStream), then "answered" (its Metadata)
    final_commit: str = "no"
    type_interim: bool = False  # write agreed interim words (#186)
    uncertain: bool = False  # a final contradicted typed interim words
    log: object = None  # (text) -> None; counts only
    segment: Segment = field(default_factory=lambda: Segment(name="deepgram"))

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered":
            return []
        kind = event.get("type", "")
        if kind == "Results":
            text = _text(event)
            self._sync()
            if not event.get("is_final"):
                self.interim = text
                typed = self.segment.interim(text)
                return [(" " + typed, False)] if typed else []
            self.interim = ""
            text = self.segment.final(text)
            self.uncertain = self.uncertain or self.segment.uncertain
            return [(" " + text, False)] if text else []
        if kind == "UtteranceEnd":
            return [("", True)]
        if kind == "Metadata" and self.final_commit == "sent":
            # Before CloseStream it ends nothing: a server that stops early
            # closes the connection, which fails the stream.
            self.final_commit = "answered"
        elif kind == "Error":
            self.error = self.error or _reason(event)
            self.quota = self.quota or _quota(event)
        return []

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def catch_up(self) -> list[tuple[str, bool]]:
        """The agreed interim words not written yet, once typing is decided."""
        self._sync()
        typed = self.segment.catch_up()
        return [(" " + typed, False)] if typed else []

    def _sync(self) -> None:
        self.segment.on, self.segment.log = self.type_interim, self.log

    def committing(self):
        """CloseStream is sent next; done() waits for its Metadata."""
        if self.final_commit != "answered":
            self.final_commit = "sent"

    def done(self) -> bool:
        return self.final_commit == "answered"

    def flush(self) -> str:
        """Nothing waits: final results were written as they arrived, and
        an interim one may still be wrong."""
        return ""


def _reason(event: dict) -> str:
    """An Error message's description and variant, for the log, with
    anything that looks like a key cut out and control characters as spaces."""
    message = str(event.get("description") or event.get("message") or "unknown error")
    variant = event.get("variant")
    text = f"{message} ({variant})" if variant else message
    return clean(_KEY_LIKE.sub("[redacted]", text))


# --- the pre-recorded endpoint, for the retry with final_engine api ---


def is_deepgram(url: str | None) -> bool:
    """Whether `url` is Deepgram's API (it takes the audio as the body)."""
    try:
        host = urllib.parse.urlsplit(url or "").hostname or ""
    except ValueError:
        return False
    return host == "deepgram.com" or host.endswith(".deepgram.com")


def listen_url(
    base: str,
    model: str | None,
    code: str | None,
    keyterms: list[str] | None = None,
    verbatim: bool = True,
) -> str:
    """The pre-recorded request's URL: model, language and smart_format in the
    query, the URL's other parameters kept; `filler_words=false` without
    `verbatim`, as for the stream. The WAV body says its format."""
    fixed = {"model": model or DEFAULT_MODEL, "language": language(code)}
    defaults = {"smart_format": "true"} if verbatim else {"smart_format": "true", **NO_FILLERS}
    return _with(base, fixed, defaults, keyterms_that_fit(keyterms or []))


def _quota(event: dict) -> bool:
    """An Error that says the credit is gone: `INSUFFICIENT_CREDITS`
    (https://developers.deepgram.com/reference/speech-to-text/listen-streaming,
    https://developers.deepgram.com/docs/errors; HTTP 402 "Payment Required"
    when the handshake fails). Rate limits (429, `TOO_MANY_REQUESTS`) never
    count."""
    return credit.lacks(
        event.get("err_code"), event.get("variant"), event.get("err_msg"), event.get("description")
    ) or credit.payment_required(event.get("code"))


def batch_quota(status: int, body: str) -> bool:
    """Whether a refused pre-recorded request says the credit is gone
    (#153): HTTP 402, or an answer with `err_code` INSUFFICIENT_CREDITS."""
    if credit.payment_required(status):
        return True
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return False
    return isinstance(answer, dict) and credit.lacks(answer.get("err_code"), answer.get("err_msg"))


def error_message(body: str) -> str:
    """The err_msg of a refused pre-recorded request, for the log: shortened,
    key-like runs and control characters cut; "" if there is none."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return ""
    message = answer.get("err_msg") if isinstance(answer, dict) else None
    if not isinstance(message, str):
        return ""
    return clean(_KEY_LIKE.sub("[redacted]", message))[:120].strip()


def transcript(body: str) -> str:
    """The text of a pre-recorded answer: results.channels[0].alternatives[0].

    ValueError if the answer has no channel: that is not "nothing said".
    """
    try:
        channel = json.loads(body)["results"]["channels"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        channel = None
    if not isinstance(channel, dict):
        raise ValueError("the answer holds no transcript")
    return _text({"channel": channel})
