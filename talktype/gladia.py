"""Gladia real-time transcription (#216), without the network.

`stream_engine: gladia-realtime` sends the recording while you speak over
a WebSocket. Unlike the other cloud engines the connection starts with an
HTTP request: `POST /v2/live` (the API key in the `x-gladia-key` header,
the settings in the JSON body) answers with a session `id` and a WebSocket
`url` that carries a temporary token, and the audio goes over that URL.
The server then sends `transcript` messages per utterance, each partial
(`is_final` false: it may change) or final (never revised). Final
utterances are written, partial ones are the Emacs tail and, with
`transcription.type_interim`, the words typed ahead (`interim.Segment`).
This module holds what can be tested without network, X11 or audio: the
init request and its answer, the audio messages, the end of the stream and
`Transcript`, which turns the server's messages into text to write.

As documented (December 2026):
https://docs.gladia.io/api-reference/v2/live/init (the request: `model`
(solaria-1), `encoding` wav/pcm, `bit_depth`, `sample_rate`, `channels`,
`language_config.languages` / `code_switching`, `endpointing`,
`messages_config.receive_partial_transcripts`,
`realtime_processing.custom_vocabulary` with
`custom_vocabulary_config.vocabulary` (strings or objects); the key in the
`x-gladia-key` header; the 201 answer with `id` and `url`, "a temporary
token that authenticates the session"; error bodies with `statusCode` and
`message`)
https://docs.gladia.io/chapters/live-stt/quickstart (audio "directly as
binary, or in JSON by encoding your chunk in base64"; `{"type":
"stop_recording"}`; "Once the post-processing is done, the WebSocket is
closed with a code 1000"; partial transcripts are provisional, final ones
complete an utterance)
https://docs.gladia.io/api-reference/v2/live/websocket (the server's
messages: `transcript` with `data.is_final` and `data.utterance.text`,
`post_final_transcript`; the error object with `status_code`, `exception`
and `message`)
https://www.gladia.io/pricing (real-time from EUR 0.35 an hour on
Solaria-3, EUR 0.43 on Solaria-1; EUR 50 credit for new accounts)
"""

import json
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "https://api.gladia.io/v2/live"
DEFAULT_MODEL = "solaria-1"  # the only value the init request's reference lists
RATE = 16000  # wav/pcm, 16 bit, mono at the rate TalkType records at
# One second per message, so a backlog after a slow connect goes out in pieces.
CHUNK_BYTES = RATE * 2
# Seconds of silence that end an utterance (the server's default, 0.05, would
# cut a phrase at every breath). Not a config key.
ENDPOINTING_S = 0.3
# The reference lists no limit for the vocabulary: stay modest.
MAX_TERMS = 100
MAX_TERM_CHARS = 100
# The codes `language_config.languages` takes (the init request's
# reference); any other code is refused with HTTP 400 at every start.
LANGUAGES = tuple(
    "af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr "
    "gl gu ha haw he hi hr ht hu hy id is it ja jw ka kk km kn ko la lb ln lo lt lv "
    "mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru sa sd si sk sl sn so "
    "sq sr su sv sw ta te tg tk tl tr tt uk ur uz vi yi yo zh".split()
)
# Statuses that mean the key: read it again next time.
REFUSED = (401, 403)
# Anything as long as a key that looks like one is cut from error texts.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9])")
# The session token in the WebSocket URL's query.
_TOKEN = re.compile(r"([?&](?:token|key|api_key)=)[^&\s'\"]+", re.I)


def language(code: str | None) -> str | None:
    """The language: the language part of a code (`de` for `de-AT`), lower
    case; None without one, for `multi`, `auto` and a code the API doesn't
    list (LANGUAGES): Gladia detects the language then."""
    if not isinstance(code, str) or not code.strip():
        return None
    part = re.split(r"[-_]", code.strip(), maxsplit=1)[0].lower()
    return part if part in LANGUAGES else None


def terms_that_fit(terms: list[str] | None) -> list[str]:
    """The first MAX_TERMS terms of at most MAX_TERM_CHARS characters."""
    kept = [
        term.strip()
        for term in terms or []
        if isinstance(term, str) and term.strip() and len(term.strip()) <= MAX_TERM_CHARS
    ]
    return kept[:MAX_TERMS]


def init_body(model: str, code: str | None, terms: list[str] | None = None) -> dict:
    """The JSON body of `POST /v2/live`: raw 16 kHz mono PCM16, the language
    (none: Gladia detects it), partial transcripts, and with terms the
    vocabulary as `custom_vocabulary`. Never the key: that is a header."""
    lang = language(code)
    body = {
        "model": model,
        "encoding": "wav/pcm",
        "bit_depth": 16,
        "sample_rate": RATE,
        "channels": 1,
        "language_config": {"languages": [lang] if lang else [], "code_switching": False},
        "endpointing": ENDPOINTING_S,
        "messages_config": {
            "receive_partial_transcripts": True,
            "receive_final_transcripts": True,
            "receive_speech_events": False,
            "receive_pre_processing_events": False,
            "receive_realtime_processing_events": False,
            "receive_post_processing_events": True,
            "receive_acknowledgments": False,
            "receive_errors": True,
            "receive_lifecycle_events": False,
        },
    }
    kept = terms_that_fit(terms)
    if kept:
        body["realtime_processing"] = {
            "custom_vocabulary": True,
            "custom_vocabulary_config": {"vocabulary": kept},
        }
    return body


def headers(key: str) -> dict:
    """The init request's headers: the key as `x-gladia-key`."""
    return {"x-gladia-key": key, "Content-Type": "application/json"}


LOOPBACK = ("localhost", "127.0.0.1", "::1")


def proxies(url: str) -> dict:
    """`requests`' proxies argument for the init request: a URL on this
    machine (a test server) never goes through the environment's proxy,
    which would see the key in the clear; any other URL is https, which a
    proxy only tunnels."""
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return {}
    return {"no_proxy": host} if host in LOOPBACK else {}


def websocket_url(answer) -> str:
    """The WebSocket URL of the init answer. ValueError if there is none, or
    it is not wss (ws only to this machine): the token goes with it."""
    url = answer.get("url") if isinstance(answer, dict) else None
    if not isinstance(url, str) or not url.strip():
        raise ValueError("the answer holds no WebSocket URL")
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise ValueError("the answer's WebSocket URL is not a URL") from None
    local = parts.scheme == "ws" and host in LOOPBACK
    if not (parts.scheme == "wss" and host) and not local:
        raise ValueError("the answer's WebSocket URL is not wss")
    return url


def quota_error(error) -> bool:
    """Whether an error object (a message's, or a refused request's body)
    says the credit is gone: status 402 or its words, never a 429."""
    if not isinstance(error, dict):
        return False
    return credit.payment_required(_status(error)) or credit.lacks(
        error.get("exception"), error.get("message")
    )


def error_message(body: str) -> str:
    """Why the init request was refused, for the log: the error body's
    `message` (text), shortened, tokens and key-like runs and control
    characters cut; "" if the answer says nothing."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return ""
    message = answer.get("message") if isinstance(answer, dict) else None
    if not isinstance(message, str):
        return ""
    return clean(scrub(message))[:200].strip()


def chunks(pcm: bytes) -> list[bytes]:
    """The binary messages that send `pcm`, at most CHUNK_BYTES each; none
    for no audio."""
    return [pcm[i : i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]


def end() -> dict:
    """The end of the audio: the server finishes the rest, runs its
    post-processing, sends `post_final_transcript` and closes with 1000."""
    return {"type": "stop_recording"}


def token_values(url: str) -> list[str]:
    """The values in a WebSocket URL's query: the session token."""
    try:
        return [v for _, v in urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query) if v]
    except ValueError:
        return []


def scrub(text: str, secret: str | tuple | list = "") -> str:
    """`text` without the session's key and token (exact, any length: one
    text or several), a token in a URL's query or a key-like run."""
    for one in [secret] if isinstance(secret, str) else secret:
        if one:
            text = text.replace(one, "[redacted]")
    text = _TOKEN.sub(r"\1[redacted]", text)
    return _KEY_LIKE.sub("[redacted]", text)


def _status(error: dict):
    status = error.get("status_code")
    if isinstance(status, str) and status.isdigit():
        return int(status)
    return status


@dataclass
class Transcript:
    """Gladia's messages as text to write.

    A final utterance is never revised and comes in the order spoken: it is
    written as it arrives, a space before it, and ends a turn (a held number
    is released). The latest partial utterance is kept in `interim` for the
    Emacs tail. After `stop_recording` (`committing`) the remaining finals
    arrive, then `post_final_transcript`, which is the answer; a clean close
    after the stop is too (the docs: the socket closes with 1000 once
    post-processing is done). Same interface as `realtime.Transcript`.

    With `type_interim` (#186, outside Emacs) the words two partial
    utterances agree on are written before they are final
    (`interim.Segment`), the final writes only its words after them; a
    final that contradicts them, or an end with typed words no final
    confirmed, sets `uncertain`.
    """

    interim: str = ""  # the latest partial utterance, "" after a final
    error: str | None = None  # the first error, which ends the session
    refused: bool = False  # the error is 401 or 403: read the key again
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    final_commit: str = "no"  # "no", "sent" (stop_recording), "answered"
    type_interim: bool = False
    uncertain: bool = False
    log: object = None  # (text) -> None; counts only
    secret: str | tuple | list = ""  # the session's key and token, cut from error texts
    segment: Segment = field(default_factory=lambda: Segment(name="gladia"))

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered" or self.error or not isinstance(event, dict):
            return []  # nothing is accepted after an error: the stream failed
        error = event.get("error")
        if isinstance(error, dict):
            self.error = self.error or self._reason(error)
            self.refused = self.refused or _status(error) in REFUSED
            # 402 Payment Required, or its words: https://docs.gladia.io/api-reference/v2/live/init
            # and https://docs.gladia.io/chapters/limits-and-specifications (429: not credit).
            self.quota = self.quota or quota_error(error)
            return []
        kind = event.get("type")
        if kind == "transcript":
            return self._transcript(event.get("data"))
        if kind == "post_final_transcript" and self.final_commit == "sent":
            self._answer()
        return []

    def _transcript(self, data) -> list[tuple[str, bool]]:
        utterance = data.get("utterance") if isinstance(data, dict) else None
        if not isinstance(utterance, dict):
            return []
        text = clean(utterance.get("text")).strip()
        self._sync()
        if data.get("is_final") is not True:
            self.interim = text
            words = text.split()
            if words and words[-1].endswith("-"):
                words = words[:-1]  # a word still being spoken: never typed
            typed = self.segment.interim(" ".join(words))
            return [(" " + typed, False)] if typed else []
        self.interim = ""
        written = self.segment.final(text)
        self.uncertain = self.uncertain or self.segment.uncertain
        return [(" " + written if written else "", True)]

    def _answer(self) -> None:
        if self.interim:  # a partial utterance no final confirmed
            self.uncertain = True
            if self.log:
                self.log("gladia: the stream ended with an unconfirmed partial utterance")
        if self.segment.typed_ahead:
            count = len(self.segment.carry) + len(self.segment.words)
            self.uncertain = True
            self.segment = Segment(name="gladia")
            if self.log:
                self.log(f"gladia: the stream ended with {count} typed words unconfirmed")
        self.final_commit = "answered"

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def catch_up(self) -> list[tuple[str, bool]]:
        """The agreed partial words not written yet, once typing is decided."""
        self._sync()
        typed = self.segment.catch_up()
        return [(" " + typed, False)] if typed else []

    def _sync(self) -> None:
        self.segment.on, self.segment.log = self.type_interim, self.log

    def committing(self):
        """stop_recording is sent next; done() waits for the answer."""
        if self.final_commit == "no":
            self.final_commit = "sent"

    def close(self) -> None:
        """The server closed the socket cleanly: after the stop that is the
        end of post-processing."""
        if self.final_commit == "sent":
            self._answer()

    def done(self) -> bool:
        return self.final_commit == "answered"

    def flush(self) -> str:
        """Final utterances were written as they arrived, and a partial one
        may still be wrong: nothing waits."""
        return ""

    def _reason(self, error: dict) -> str:
        """An error object's message, status and exception, for the log,
        with the key and key-like runs cut, control characters as spaces."""
        message = error.get("message")
        text = str(message) if message else "unknown error"
        detail = " ".join(
            str(part) for part in (error.get("status_code"), error.get("exception")) if part
        )
        if detail:
            text = f"{text} ({detail})"
        return clean(scrub(text, self.secret))[:300].strip()
