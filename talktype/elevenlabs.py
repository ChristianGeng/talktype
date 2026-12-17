"""ElevenLabs Scribe v2 Realtime (#134), live and batch, without the network.

`stream_engine: elevenlabs-realtime` sends the recording while you speak
over a WebSocket and types each committed transcript as it arrives: the
server's voice activity detection (VAD) commits a segment after a pause.
Partial transcripts, which later ones revise, only go to the Emacs tail, as
Deepgram's interim results do. With `final_engine: api` and an `api_url` at
elevenlabs.io, the retry sends the recording to the batch Speech to Text
API. This module holds what can be tested without network, X11 or audio:
the URL (ElevenLabs takes its settings in the query), the messages sent
(base64 PCM in JSON, the last commit), `Transcript`, which turns the
server's messages into text to write, and the batch request's form and
answer. The connection itself is `realtime.connect` with
`header="xi-api-key"`.

As documented (December 2026):
https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime
(URL, `xi-api-key`, the query parameters, input_audio_chunk with
audio_base_64/commit/sample_rate, the server messages and error types)
https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/realtime/transcripts-and-commit-strategies
(manual commit is the default, VAD commits after `vad_silence_threshold_secs`;
"Send audio chunks of 0.1 - 1 second")
https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/realtime/event-reference
(`committed_transcript` "will not change", its "text can be empty";
"Later partials replace earlier ones"; "an error message will be returned
before the WebSocket connection is closed")
https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/batch/keyterm-prompting
(realtime: at most 100 keyterms, 1000 characters in all; batch: 1000
keyterms of at most 50 characters and 5 words)
https://elevenlabs.io/docs/api-reference/speech-to-text/convert (batch)

Checked live (2026-12-10, synthetic speech): partials come about once a
second while you speak, and a commit with nothing left to commit is
answered with an empty committed_transcript.
"""

import base64
import json
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
DEFAULT_MODEL = "scribe_v2_realtime"
BATCH_MODEL = "scribe_v2"  # the retry's model without transcription.api_model
RATE = 16000  # pcm_16000, the rate TalkType records at: no resampling
# "Send audio chunks of 0.1 - 1 second": a backlog after a slow connect
# goes out one second per message.
CHUNK_BYTES = RATE * 2
# Realtime keyterms: "Max keyterms 100", "Max characters in total 1000".
KEYTERMS = 100
KEYTERM_CHARS = 1000
# Batch keyterms: at most 1000, each at most 50 characters and 5 words.
BATCH_KEYTERMS = 1000
BATCH_KEYTERM_CHARS = 50
BATCH_KEYTERM_WORDS = 5
# Fixed by how TalkType sends the audio and reads the answer: a URL's own
# value for these is replaced.
# include_timestamps off: with it, committed transcripts come as another
# message type, committed_transcript_with_timestamps.
FIXED = {"audio_format": "pcm_16000", "commit_strategy": "vad", "include_timestamps": "false"}
# Defaults a URL may set otherwise (say, vad_silence_threshold_secs=0.5 in
# elevenlabs_realtime_url). A second without speech commits a segment, as
# long as the pause after which the other engines release a held number;
# the API's own default, written out so a change of default doesn't change
# TalkType.
DEFAULTS = {"vad_silence_threshold_secs": "1.0"}
# text.verbatim false (#188): "Whether filler words and disfluencies are
# removed", realtime and batch; off by default. A URL's own value is kept.
NO_VERBATIM = {"no_verbatim": "true"}
# The batch API also tags sounds ("(laughter)") unless told not to.
BATCH_NO_VERBATIM = [("no_verbatim", "true"), ("tag_audio_events", "false")]
# Set from the config (model, language, vocabulary): a URL's are replaced.
_SET = ("model_id", "language_code", "keyterms")
# The error messages, each followed by the server closing the connection.
ERRORS = (
    "error",
    "auth_error",
    "quota_exceeded",
    "transcriber_error",
    "input_error",
    "invalid_request",
    "commit_throttled",
    "unaccepted_terms",
    "rate_limited",
    "queue_overflow",
    "resource_exhausted",
    "session_time_limit_exceeded",
    "chunk_size_exceeded",
    "insufficient_audio_activity",
)
# Query parameters whose answer comes in messages TalkType doesn't read:
# it types the committed transcript, so with these it would type the text
# they were meant to change (entity_redaction) or bill for nothing.
UNSUPPORTED = ("entity_redaction", "transcript_edit")
# ElevenLabs keys are "sk_" and 48 hex digits; anything as long that looks
# like a key is cut.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])(?:sk_)?[A-Za-z0-9]{24,}(?![A-Za-z0-9])")


def language(code: str | None) -> str | None:
    """ElevenLabs' `language_code`: ISO 639-1 or 639-3, so the language
    part of a regional code (`en` for `en-GB`); None detects."""
    if not isinstance(code, str) or not code.strip():
        return None
    return re.split(r"[-_]", code.strip(), maxsplit=1)[0].lower()


def keyterms_that_fit(terms: list[str]) -> list[str]:
    """Whole terms in their order, at most KEYTERMS and KEYTERM_CHARS in
    all: the first ones listed are the ones kept."""
    kept, chars = [], 0
    for term in terms[:KEYTERMS]:
        chars += len(term)
        if chars > KEYTERM_CHARS:
            break
        kept.append(term)
    return kept


def stream_url(
    base: str,
    model: str,
    code: str | None,
    keyterms: list[str] | None = None,
    verbatim: bool = True,
) -> str:
    """The WebSocket URL: model, audio format, VAD commits, language and
    keyterms in the query, the URL's other parameters kept; without
    `verbatim`, `no_verbatim=true` unless the URL sets it."""
    parts = urllib.parse.urlsplit(base)
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k not in FIXED and k not in _SET
    ]
    given = {k for k, _ in query}
    defaults = DEFAULTS if verbatim else {**DEFAULTS, **NO_VERBATIM}
    query += [(k, v) for k, v in defaults.items() if k not in given]
    query += [("model_id", model), *FIXED.items()]
    if language(code):
        query.append(("language_code", language(code)))
    query += [("keyterms", term) for term in keyterms_that_fit(keyterms or [])]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def unsupported(base: str) -> list[str]:
    """The UNSUPPORTED parameters in the query of `base`."""
    given = {k for k, _ in urllib.parse.parse_qsl(urllib.parse.urlsplit(base or "").query)}
    return [key for key in UNSUPPORTED if key in given]


def chunks(pcm: bytes) -> list[dict]:
    """The input_audio_chunk messages that send `pcm` (16-bit at RATE), at
    most CHUNK_BYTES each; none for no audio."""
    return [
        {
            "message_type": "input_audio_chunk",
            "audio_base_64": base64.b64encode(pcm[i : i + CHUNK_BYTES]).decode("ascii"),
            "commit": False,
            "sample_rate": RATE,
        }
        for i in range(0, len(pcm), CHUNK_BYTES)
    ]


def commit() -> dict:
    """No more audio: commit what is left. Answered by a committed_transcript,
    an empty one if the VAD committed everything already."""
    return {
        "message_type": "input_audio_chunk",
        "audio_base_64": "",
        "commit": True,
        "sample_rate": RATE,
    }


@dataclass
class Transcript:
    """ElevenLabs' messages as text to write.

    Committed transcripts are never revised and come in the order of the
    segments: each is written as it arrives, a space before it, and ends a
    turn (a pause of at least the VAD's silence threshold). The latest
    partial transcript is kept in `interim` for the Emacs tail.

    After the last commit (`committing`), the answer is the next committed
    transcript. A VAD commit may cross it, though: the server committed a
    segment just before the stop, and its transcript arrives after the
    commit was sent, followed by the one for the words after it. So a
    non-empty transcript after the commit is only `settling`: done() comes
    `grace` seconds later (as `now`, the session's clock, tells), unless a
    partial or another committed transcript comes first. An empty one is
    the answer itself: the VAD commits only after speech. An end by the
    grace is a guess, which `uncertain` says: the session then keeps the
    recording for the retry key. Same interface as `realtime.Transcript`.

    With `type_interim` (#186, outside Emacs) the words two partial
    transcripts agree on are written before their commit
    (`interim.Segment`), and a committed transcript writes only its words
    after them; one that contradicts them sets `uncertain` too.
    """

    grace: float = 0.0
    now: object = None  # () -> seconds; the session passes time.monotonic
    interim: str = ""  # the latest partial transcript, "" after a commit
    error: str | None = None  # the first error that ends the session
    refused: bool = False  # the error is auth_error: read the key again
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    # "no", "sent" (the last commit), "settling" (a transcript after it),
    # then "answered"
    final_commit: str = "no"
    settled_at: float = 0.0  # when the state became "settling"
    uncertain: bool = False  # done() by the grace, or a commit contradicted typed words
    type_interim: bool = False  # write agreed partial words (#186)
    log: object = None  # (text) -> None; counts only
    segment: Segment = field(default_factory=lambda: Segment(name="elevenlabs"))

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered":
            return []
        kind = event.get("message_type", "")
        if kind == "partial_transcript":
            self.interim = clean(event.get("text")).strip()
            if self.interim and self.final_commit == "settling":
                self.final_commit = "sent"  # more words: their commit comes next
            self._sync()
            words = self.interim.split()
            if words and words[-1].endswith("-"):
                words = words[:-1]  # a word still being spoken: never typed
            typed = self.segment.interim(" ".join(words))
            return [(" " + typed, False)] if typed else []
        if kind == "committed_transcript":
            text = clean(event.get("text")).strip()
            self.interim = ""
            self._sync()
            written = self.segment.final(text)
            self.uncertain = self.uncertain or self.segment.uncertain
            if self.final_commit in ("sent", "settling"):
                if text:
                    self.final_commit = "settling"
                    self.settled_at = self._now()
                else:
                    self.final_commit = "answered"
            return [(" " + written if written else "", True)]
        if kind in ERRORS:
            self.error = self.error or _reason(event)
            self.refused = self.refused or kind == "auth_error"
            # The realtime docs' own message type for a used-up quota:
            # https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime
            # (rate_limited, resource_exhausted, queue_overflow are not credit).
            self.quota = self.quota or kind == "quota_exceeded"
        return []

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
        """The last commit is sent next; done() waits for its answer."""
        if self.final_commit == "no":
            self.final_commit = "sent"

    def done(self) -> bool:
        if (
            self.final_commit == "settling"
            and self._now() - self.settled_at >= self.grace
        ):
            self.final_commit = "answered"
            self.uncertain = True
        return self.final_commit == "answered"

    def flush(self) -> str:
        """Nothing waits: committed transcripts were written as they
        arrived, and a partial one may still be wrong."""
        return ""

    def _now(self) -> float:
        return self.now() if self.now else 0.0


def _reason(event: dict) -> str:
    """An error message's text and type, for the log, with anything that
    looks like a key cut out and control characters as spaces."""
    kind = event.get("message_type")
    message = event.get("error")
    text = str(message) if message else "unknown error"
    if kind and kind != "error":
        text = f"{text} ({kind})"
    return clean(_KEY_LIKE.sub("[redacted]", text))[:200].strip()


# --- the batch API, for the retry with final_engine api ---


def is_elevenlabs(url: str | None) -> bool:
    """Whether `url` is ElevenLabs' API (its own form, its own key header)."""
    try:
        host = urllib.parse.urlsplit(url or "").hostname or ""
    except ValueError:
        return False
    return host == "elevenlabs.io" or host.endswith(".elevenlabs.io")


def batch_keyterms(terms: list[str]) -> list[str]:
    """The terms the batch API takes: at most BATCH_KEYTERMS, each of at
    most BATCH_KEYTERM_CHARS characters and BATCH_KEYTERM_WORDS words, and
    none with the characters it refuses."""
    kept = [
        term
        for term in terms
        if len(term) <= BATCH_KEYTERM_CHARS
        and len(term.split()) <= BATCH_KEYTERM_WORDS
        and not set(term) & set("<>{}[]\\")
    ]
    return kept[:BATCH_KEYTERMS]


def form(
    model: str | None,
    code: str | None,
    keyterms: list[str] | None = None,
    verbatim: bool = True,
) -> list:
    """The batch request's form fields besides the file, as requests takes
    them (a list, as keyterms repeat); without `verbatim`, no fillers and
    no sound tags."""
    fields = [("model_id", model or BATCH_MODEL)]
    if language(code):
        fields.append(("language_code", language(code)))
    fields += [("keyterms", term) for term in batch_keyterms(keyterms or [])]
    if not verbatim:
        fields += BATCH_NO_VERBATIM
    return fields


def error_message(body: str) -> str:
    """Why a batch request was refused, for the log: `detail` (text, or
    an object with `message`), shortened, key-like runs and control
    characters cut; "" if the answer says nothing."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return ""
    detail = answer.get("detail") if isinstance(answer, dict) else None
    if isinstance(detail, dict):
        detail = detail.get("message")
    if not isinstance(detail, str):
        return ""
    return clean(_KEY_LIKE.sub("[redacted]", detail))[:120].strip()


def batch_quota(status: int, body: str) -> bool:
    """Whether a refused batch request says the quota is used up (#153):
    `detail.status` is `quota_exceeded` (ElevenLabs answers it with HTTP
    401, which is not a refused key), or HTTP 402. Docs:
    https://elevenlabs.io/docs/api-reference/speech-to-text/convert
    and https://elevenlabs.io/docs/api-reference/errors. A 429 is a rate
    or concurrency limit and never counts."""
    if credit.payment_required(status):
        return True
    try:
        detail = json.loads(body).get("detail")
    except (TypeError, ValueError, AttributeError):
        return False
    return isinstance(detail, dict) and detail.get("status") == "quota_exceeded"


def transcript(body: str) -> str:
    """The text of a batch answer. ValueError if it has none: that is not
    "nothing said"."""
    try:
        text = json.loads(body)["text"]
    except (ValueError, KeyError, TypeError):
        text = None
    if not isinstance(text, str):
        raise ValueError("the answer holds no transcript")
    return clean(text).strip()
