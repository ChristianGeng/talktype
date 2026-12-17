"""Mistral's Voxtral Realtime transcription (#132), without the network.

`stream_engine: mistral-realtime` sends the recording while you speak over
a WebSocket and types the text deltas as they arrive: word by word, not
after each pause as OpenAI's Realtime API does. This module holds what can
be tested without network, X11 or audio: the URL (the model goes in its
query), the events sent (session set-up, audio, the end of the audio) and
`Transcript`, which turns the server's events into text to write. The
connection itself is `realtime.connect` (the `realtime` extra's websockets):
the protocol is four JSON messages, so the official SDK (`mistralai[realtime]`,
async, with pydantic and httpx) would add much and save little.

As documented (December 2026):
https://docs.mistral.ai/studio/audio/speech-to-text/transcribe-in-realtime
(URL, `model` query parameter, Bearer key, the lifecycle: wait for
`session.created` "before you send anything else", then `session.update`
before the first audio; the streaming delay, `input_audio.append` /
`input_audio.end`, the server events; "each delta ... never corrects
earlier text", and `transcription.done` holds the transcript of record). The message models of
the official Python SDK (mistralai 3.11, `extra/realtime/`) agree, and give
the limit of one append: "Max decoded size: 262144 bytes".
"""

import base64
import re
import urllib.parse
from dataclasses import dataclass

from talktype import credit
from talktype.realtime import clean

DEFAULT_URL = "wss://api.mistral.ai/v1/audio/transcriptions/realtime"
DEFAULT_MODEL = "voxtral-mini-transcribe-realtime-3"
RATE = 16000  # pcm_s16le at the rate TalkType records: no resampling
# target_streaming_delay_ms: how far the text may lag the audio. Lower types
# sooner, higher is more accurate. "Multiple of 80 from 80 to 1200, or 2400";
# 480 is the API's default, written out so a change of default doesn't
# change TalkType.
DEFAULT_DELAY_MS = 480
DELAY_STEP_MS = 80
MAX_DELAY_MS = 1200
LONGEST_DELAY_MS = 2400
# One append carries at most 262144 bytes of PCM (8 s); after a slow
# connect the backlog goes out one second per message.
APPEND_BYTES = RATE * 2
# Mistral keys are 32 letters and digits, without a prefix.
_KEY_LIKE = re.compile(r"\b[A-Za-z0-9]{24,}\b")


def valid_delay(ms) -> bool:
    """Whether the API takes `ms` as target_streaming_delay_ms."""
    if isinstance(ms, bool) or not isinstance(ms, int):
        return False
    return ms == LONGEST_DELAY_MS or (
        DELAY_STEP_MS <= ms <= MAX_DELAY_MS and ms % DELAY_STEP_MS == 0
    )


def url(base: str, model: str) -> str:
    """The WebSocket URL with `model` in its query, other parameters kept."""
    parts = urllib.parse.urlsplit(base)
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k != "model"
    ]
    query.append(("model", model))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def session_update(
    delay_ms: int = DEFAULT_DELAY_MS,
    language: str | None = None,
    context_bias: list[str] | None = None,
) -> dict:
    """The `session.update` sent before the first audio."""
    session: dict = {
        "audio_format": {"encoding": "pcm_s16le", "sample_rate": RATE},
        "target_streaming_delay_ms": delay_ms,
    }
    if language:
        session["language"] = language
    if context_bias:
        session["context_bias"] = list(context_bias)
    return {"type": "session.update", "session": session}


def append(pcm: bytes) -> list[dict]:
    """The events that send `pcm` (16-bit at RATE), at most APPEND_BYTES each."""
    return [
        {
            "type": "input_audio.append",
            "audio": base64.b64encode(pcm[i : i + APPEND_BYTES]).decode("ascii"),
        }
        for i in range(0, len(pcm), APPEND_BYTES)
    ]


def end() -> dict:
    """No more audio: the server transcribes the rest, then transcription.done."""
    return {"type": "input_audio.end"}


@dataclass
class Transcript:
    """The server's events as text to write.

    The deltas are final ("never corrects earlier text") and carry their
    own spaces, so each is written as it arrives. `transcription.done` ends
    the transcript; what its text has beyond the deltas is written too (a
    text that differs leaves the deltas as written). Same interface as
    `realtime.Transcript`: `feed` returns the pieces to write, each with
    whether a turn (here: the transcript) ends after it.
    """

    text: str = ""  # the deltas so far
    error: str | None = None  # the first error that ends the session
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    # "no", "sent" (input_audio.end), then "answered" (transcription.done)
    final_commit: str = "no"

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        kind = event.get("type", "")
        if kind == "transcription.text.delta":
            if self.final_commit == "answered":
                return []
            piece = clean(event.get("text"))
            self.text += piece
            return [(piece, False)] if piece else []
        if kind == "transcription.done":
            if self.final_commit == "answered":
                return []
            if self.final_commit == "no":
                # Before input_audio.end: the audio still to come is lost.
                self.error = self.error or "the server ended the transcript before the audio"
            self.final_commit = "answered"
            final = clean(event.get("text"))
            final = final.strip()
            written = self.text.lstrip()  # as written, a space at the end included
            words = written.rstrip()
            rest = ""
            if not words:
                rest = final
            elif final.startswith(written):
                rest = final[len(written) :]
            elif final.startswith(words) and final[len(words) : len(words) + 1].isspace():
                # The deltas end in more space than the final text has here:
                # the rest starts after it ("note " + "book" would be wrong).
                rest = final[len(words) :].lstrip()
            self.text += rest
            return [(rest, True)]
        if kind == "error" and self.final_commit != "answered":
            # After transcription.done nothing is lost: an error then (say,
            # to an input_audio.end that crossed it) ends nothing.
            self.error = self.error or _reason(event.get("error"))
            # HTTP 402 or the words of a spent balance (the error object of
            # https://docs.mistral.ai/api/endpoint/audio/transcriptions, 429: not credit).
            self.quota = self.quota or credit.error_lacks(event.get("error"))
        return []

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def committing(self):
        """input_audio.end is sent next; done() waits for transcription.done.
        One that came before is an error already (feed)."""
        if self.final_commit != "answered":
            self.final_commit = "sent"

    def done(self) -> bool:
        return self.final_commit == "answered"

    def flush(self) -> str:
        """Nothing waits: every delta was written as it arrived."""
        return ""


def _reason(error) -> str:
    """An error object's message, for the log, with anything that looks
    like a key cut out and control characters as spaces (it goes to the
    terminal). `message` may be text or an object with `detail`."""
    if not isinstance(error, dict):
        return "unknown error"
    message = error.get("message")
    if isinstance(message, dict):
        message = message.get("detail")
    message = str(message or "unknown error")
    code = error.get("code")
    text = f"{message} ({code})" if code is not None else message
    return clean(_KEY_LIKE.sub("[redacted]", text))  # the code too
