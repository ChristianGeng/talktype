"""OpenAI's Realtime API in transcription-only mode (#126), without the network.

`stream_engine: openai-realtime` sends the recording while you speak over a
WebSocket and types the transcription deltas as they arrive. This module
holds what can be tested without network, X11 or audio: the events sent
(session set-up, audio, the last commit), the resampling of the recorded
16 kHz float blocks to the 24 kHz PCM16 the API takes, and `Transcript`,
which turns the server's events into text in the order it was spoken.
`connect` is the one function that needs the `realtime` extra
(websockets), imported only when it is called.

As documented (December 2026):
https://developers.openai.com/api/docs/guides/realtime-transcription
https://developers.openai.com/api/docs/guides/realtime-websocket
https://developers.openai.com/api/docs/guides/realtime-vad
https://developers.openai.com/api/reference/resources/realtime/client-events
https://developers.openai.com/api/reference/resources/realtime/server-events
"""

import base64
import json
import re
import urllib.parse
from dataclasses import dataclass, field

import numpy as np

from talktype import credit

# intent=transcription without a model: the model's URL opens a
# conversation session, which takes no transcription set-up.
DEFAULT_URL = "wss://api.openai.com/v1/realtime?intent=transcription"
DEFAULT_MODEL = "gpt-4o-mini-transcribe"
RATE = 24000  # "Only a 24kHz sample rate is supported" for audio/pcm
# Server VAD cuts the audio into turns, and each turn's transcript arrives
# while you speak the next. These are the API's defaults, written out so a
# change of default doesn't change TalkType.
VAD = {
    "type": "server_vad",
    "threshold": 0.5,
    "prefix_padding_ms": 300,
    "silence_duration_ms": 500,
}
# These models take no turn detection (it must be null): they transcribe as
# the audio arrives, and the last commit ends the only turn.
NO_VAD_MODELS = ("gpt-live-transcribe", "gpt-realtime-whisper")
FINAL_COMMIT_ID = "talktype-final-commit"
CLOSE_TIMEOUT_S = 2  # the closing handshake, after the last turn
# The error code of a commit with (almost) no audio in the buffer.
EMPTY_COMMIT = "input_audio_buffer_commit_empty"
_KEY_LIKE = re.compile(r"\bsk-[\w*.\-]+")
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{24,}(?![A-Za-z0-9])")  # a key of any provider
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")  # one space each: deltas split runs


def session_update(
    model: str, language: str | None = None, prompt: str | None = None
) -> dict:
    """The `session.update` that makes the connection a transcription session."""
    transcription: dict = {"model": model}
    if language:
        if model in NO_VAD_MODELS:
            transcription["languages"] = [language]  # these take a list, not `language`
        else:
            transcription["language"] = language
    # gpt-realtime-whisper takes no prompt; the others, gpt-live-transcribe
    # included (unverified), are assumed to, as the vocabulary was before #192.
    if prompt and model != "gpt-realtime-whisper":
        transcription["prompt"] = prompt
    return {
        "type": "session.update",
        "session": {
            "type": "transcription",
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": RATE},
                    "transcription": transcription,
                    "turn_detection": None if model in NO_VAD_MODELS else dict(VAD),
                }
            },
        },
    }


def append(pcm: bytes) -> dict:
    """The event that adds audio (PCM16 at RATE) to the input buffer."""
    return {
        "type": "input_audio_buffer.append",
        "audio": base64.b64encode(pcm).decode("ascii"),
    }


def commit() -> dict:
    """The last commit: the audio after the last turn becomes a turn too.

    Its event_id comes back in the error it causes when the buffer is
    empty (the server's VAD committed everything already).
    """
    return {"type": "input_audio_buffer.commit", "event_id": FINAL_COMMIT_ID}


def pcm16(audio: np.ndarray) -> bytes:
    """Float samples in [-1, 1] as little-endian 16-bit PCM, mono."""
    clipped = np.clip(np.asarray(audio, dtype=np.float32).reshape(-1), -1.0, 1.0)
    return (clipped * 32767).astype("<i2").tobytes()


class Resampler:
    """Linear interpolation from `source` to `target` Hz, block by block.

    Blocks fed one after another give the same samples as the whole
    recording at once: output sample k lies at source position
    k * source / target, computed in integers, so no error accumulates and
    nothing is cut at block edges. Enough for speech recognition; the
    audio is mono.
    """

    def __init__(self, source: int, target: int):
        self.source, self.target = source, target
        self._made = 0  # output samples made so far
        self._seen = 0  # input samples fed so far
        self._last = np.zeros(0, dtype=np.float32)  # the last input sample

    def feed(self, block: np.ndarray) -> np.ndarray:
        block = np.asarray(block, dtype=np.float32).reshape(-1)
        if not len(block):
            return np.zeros(0, dtype=np.float32)
        # buf[0] is input sample `base`.
        buf = np.concatenate([self._last, block])
        base = self._seen - len(self._last)
        end = self._seen + len(block) - 1  # the last input sample we have
        self._seen += len(block)
        self._last = buf[-1:]
        last_k = (
            end * self.target // self.source
        )  # the last output sample at or before `end`
        k = np.arange(self._made, last_k + 1, dtype=np.int64)
        self._made = last_k + 1
        position = k * self.source
        left = position // self.target
        frac = (position % self.target).astype(np.float32) / self.target
        right = np.minimum(left + 1, end)  # at `end` itself frac is 0
        a, b = buf[left - base], buf[right - base]
        return (a + (b - a) * frac).astype(np.float32)


@dataclass
class _Item:
    """One committed turn: its deltas and, once completed, its transcript."""

    text: str = ""  # the deltas so far
    done: bool = False
    final: str | None = None


@dataclass
class Transcript:
    """The server's events as text to write, in the order it was spoken.

    Each committed turn (`input_audio_buffer.committed`, in the order the
    audio was committed) gets the deltas with its item_id. "Ordering between
    completion events from different speech turns isn't guaranteed", so a
    later turn's text waits until the turns before it are complete; the
    first open turn's deltas are written right away. Turns are separated by
    a space. `feed` returns the pieces to write now, `handle` their text.

    Deltas for an item not committed yet, when no turn is open, start the
    next turn at once: models without turn detection (NO_VAD_MODELS)
    transcribe while the audio arrives and commit only at the stop.
    """

    order: list[str] = field(default_factory=list)  # item_ids, as committed
    items: dict[str, _Item] = field(default_factory=dict)
    written: int = 0  # turns in `order` written in full
    open_text: str = ""  # what was written of order[written]
    turns: int = 0  # turns written in full, in order (pauses in speech)
    error: str | None = None  # the first error that ends the session
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    # "no", "sent", then "answered" once the last commit has its answer
    final_commit: str = "no"
    # Items the server's VAD ends (speech_stopped): their commit is not ours.
    announced: set[str] = field(default_factory=set)

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        """The event's pieces to write: (text, whether a turn ends after it)."""
        kind = event.get("type", "")
        item_id = event.get("item_id")
        if kind == "input_audio_buffer.speech_stopped" and item_id:
            self.announced.add(item_id)
        elif kind == "input_audio_buffer.committed" and item_id:
            if item_id not in self.order:
                self.order.append(item_id)
                self.items.setdefault(item_id, _Item())
            if self.final_commit == "sent" and item_id not in self.announced:
                # VAD commits follow their speech_stopped; this one is ours.
                self.final_commit = "answered"
        elif kind == "conversation.item.input_audio_transcription.delta" and item_id:
            item = self.items.setdefault(item_id, _Item())
            item.text += clean(event.get("delta"))
            if item_id not in self.order and self.written == len(self.order):
                self.order.append(item_id)
        elif kind == "conversation.item.input_audio_transcription.completed" and item_id:
            item = self.items.setdefault(item_id, _Item())
            item.done, item.final = True, clean(event.get("transcript"))
        elif kind == "conversation.item.input_audio_transcription.failed" and item_id:
            item = self.items.setdefault(item_id, _Item())
            item.done = True
            self.error = self.error or f"a turn failed: {_reason(event.get('error'))}"
            self.quota = self.quota or credit.error_lacks(event.get("error"))
        elif kind == "error":
            error = event.get("error") or {}
            if error.get("event_id") == FINAL_COMMIT_ID and error.get("code") == EMPTY_COMMIT:
                # Nothing left after the last turn: no text was lost.
                self.final_commit = "answered"
            else:
                # Any other refusal of the last commit loses its audio.
                self.error = self.error or _reason(error)
                # `insufficient_quota` (type and code), as in
                # https://platform.openai.com/docs/guides/error-codes; the
                # realtime `rate_limit_exceeded` is not credit.
                self.quota = self.quota or credit.error_lacks(error)
        return self._advance()

    def handle(self, event: dict) -> str:
        """The text to write for the event."""
        return "".join(text for text, _ in self.feed(event))

    def committing(self):
        """The last commit was sent; done() waits for its answer."""
        self.final_commit = "sent"

    def done(self) -> bool:
        """The last commit is answered and every turn is complete."""
        return self.final_commit == "answered" and self.written == len(self.order)

    def flush(self) -> str:
        """What is known of the turns not complete yet, in order; ends the transcript."""
        out = []
        while self.written < len(self.order):
            item = self.items[self.order[self.written]]
            text = item.final if item.final is not None else item.text
            if text.startswith(self.open_text):
                out.append(self._piece(text[len(self.open_text) :]))
            self.written += 1
            self.open_text = ""
        return "".join(out)

    def _advance(self) -> list[tuple[str, bool]]:
        out = []
        while self.written < len(self.order):
            item = self.items[self.order[self.written]]
            # The full text of this turn so far: the transcript once complete.
            text = item.final if item.final is not None else item.text
            piece = ""
            if text.startswith(self.open_text):
                piece = self._piece(text[len(self.open_text) :])
                self.open_text = text
            # else the transcript differs from the deltas written: those stay.
            if not item.done:
                if piece:
                    out.append((piece, False))
                break
            out.append((piece, True))
            self.written += 1
            self.turns += 1
            self.open_text = ""
        return out

    def _piece(self, text: str) -> str:
        """A space before each turn's first words."""
        if not text:
            return ""
        if not self.open_text.strip():
            text = " " + text.lstrip()
            if text == " ":
                return ""
        return text


def clean(text) -> str:
    """Text without line breaks or other control characters: in a terminal
    route a line break would run what was typed so far."""
    return _CONTROL.sub(" ", text) if isinstance(text, str) else ""


def _reason(error) -> str:
    """An error object's message, for the log, with anything that looks
    like a key (sk-..., even partly masked) cut out."""
    if not isinstance(error, dict):
        return "unknown error"
    message = str(error.get("message") or error.get("type") or "unknown error")
    code = error.get("code")
    text = f"{message} ({code})" if code else message
    # Control characters as spaces: the message goes to the terminal.
    return clean(_KEY_LIKE.sub("sk-[redacted]", text))  # the code too


def redacted(url: str) -> str:
    """The URL without user, password and query, for messages."""
    parts = urllib.parse.urlsplit(url or "")
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", "")
    )


class RealtimeError(Exception):
    """The connection failed; the message never holds the key.

    `refused`: the server refused the key (HTTP 401 or 403).
    `timeout`: recv(timeout) got nothing in time; the connection is fine.
    `quota`: the server said the credit is used up (HTTP 402, #153).
    """

    def __init__(
        self, message: str, refused: bool = False, timeout: bool = False, quota: bool = False
    ):
        super().__init__(message)
        self.refused = refused
        self.quota = quota
        self.timeout = timeout


class Connection:
    """A WebSocket to the Realtime API: JSON events in and out.

    send() and recv() may run in two threads at once (websockets' sync
    client allows it); recv() returns None once the socket is closed.
    """

    def __init__(self, socket, key: str | None = None):
        self._socket = socket
        self._key = key  # cut out of a close reason, whatever its form

    def send(self, event: dict | bytes | str):
        """A JSON event as a text message; bytes as a binary one; a str as
        a text message as it is (Soniox's end of stream is an empty one)."""
        message = event if isinstance(event, (bytes, str)) else json.dumps(event)
        try:
            self._socket.send(message)
        except Exception as e:
            raise RealtimeError(f"sending failed: {type(e).__name__}") from None

    def recv(self, timeout: float | None = None) -> dict | None:
        from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

        try:
            message = self._socket.recv(timeout)
        except ConnectionClosedOK:
            return None
        except TimeoutError:
            raise RealtimeError(f"no answer within {timeout:g} s", timeout=True) from None
        except ConnectionClosedError as e:
            # The server may say why in its close frame (Deepgram: "NET-0001 ...").
            raise RealtimeError(f"connection lost: {_closed(e, self._key)}") from None
        except Exception as e:
            raise RealtimeError(f"connection lost: {type(e).__name__}") from None
        # A garbled frame may have been the answer finish() waits for:
        # fail now, not at the deadline.
        try:
            event = json.loads(message)
        except (TypeError, ValueError):
            raise RealtimeError("malformed message from the server") from None
        if not isinstance(event, dict):
            raise RealtimeError("malformed message from the server")
        return event

    def close(self):
        """Close with the closing handshake (at most CLOSE_TIMEOUT_S)."""
        try:
            self._socket.close()
        except Exception:
            pass

    def abort(self):
        """Drop the connection without a handshake: a send or recv blocked
        on a stalled network returns (with an error) at once."""
        import socket

        try:
            self._socket.socket.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        self.close()


def _closed(error, key: str | None = None) -> str:
    """A lost connection's error type, with the close frame's code and
    reason if the server sent one: shortened, key-like runs and control
    characters cut (it goes to the log)."""
    name = type(error).__name__
    frame = getattr(error, "rcvd", None)
    if frame is None:
        return name
    reason = str(frame.reason or "")
    if key:
        reason = reason.replace(key, "[redacted]")  # the key sent, in any form
    reason = _KEY_LIKE.sub("sk-[redacted]", reason)  # OpenAI's form
    reason = clean(_LONG_RUN.sub("[redacted]", reason))[:120].strip()
    return f"{name} ({frame.code}{' ' + reason if reason else ''})"


def connect(
    url: str,
    key: str,
    timeout: float = 10,
    scheme: str = "Bearer",
    header: str | None = None,
    in_url: bool = False,
) -> Connection:
    """Open the WebSocket, with the key as `Authorization: <scheme> <key>`:
    Bearer, or Token for Deepgram; or, given `header`, as that header's
    value alone (ElevenLabs' `xi-api-key`); or, with `in_url`, in `url`'s
    query already (Gemini's `?key=`) and in no header. Errors name the URL
    without its query, so never the key either way."""
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect as ws_connect

    auth = {header: key} if header else {"Authorization": f"{scheme} {key}"}
    options = {
        "additional_headers": {} if in_url else auth,
        "open_timeout": timeout,
        "close_timeout": CLOSE_TIMEOUT_S,
        "max_size": None,
    }
    if urllib.parse.urlsplit(url).scheme == "ws":
        # Plain ws goes only to this machine (safe_for_key); a proxy from
        # the environment would see the key. websockets < 15 has no proxy
        # support and no `proxy` option.
        options["proxy"] = None
    try:
        try:
            socket = ws_connect(url, **options)
        except TypeError:
            options.pop("proxy", None)
            socket = ws_connect(url, **options)
        # Entered as `with connect(...)` would, as websockets 17 wants (else
        # a DeprecationWarning), for a socket that lives longer than one
        # block; Connection.close() ends it. Inside the try: a websockets
        # that shakes hands here still reports a refused key.
        socket = socket.__enter__()
    except InvalidStatus as e:
        status = e.response.status_code
        raise RealtimeError(
            f"{redacted(url)} answered HTTP {status}",
            refused=status in (401, 403),
            quota=credit.payment_required(status),
        ) from None
    except Exception as e:
        raise RealtimeError(
            f"could not connect to {redacted(url)}: {type(e).__name__}"
        ) from None
    return Connection(socket, key)
