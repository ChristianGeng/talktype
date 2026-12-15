"""Speechmatics real-time (#201) and its batch API, without the network.

`stream_engine: speechmatics-realtime` sends the recording while you speak
over a WebSocket and types each final transcript as it arrives; partial
transcripts (which Speechmatics may still revise) go to the Emacs tail, or
with `type_interim` the words two of them agree on are typed ahead
(`interim.Segment`). With `final_engine: api` and an `api_url` at
speechmatics.com, the retry sends the recording to the batch jobs API
and waits for the text in the same request. This module holds what can be
tested without network, X11 or audio: the messages sent (StartRecognition,
binary audio, EndOfStream), `Transcript`, which turns the server's
messages into text to write, and the batch request and answer. The
connection itself is `realtime.connect` with the key as Bearer.

As documented (December 2026):
https://docs.speechmatics.com/api-ref/realtime-transcription-websocket
(StartRecognition, AddAudio as binary messages answered by AudioAdded
{seq_no}, EndOfStream {last_seq_no}, AddPartialTranscript, AddTranscript,
EndOfUtterance, EndOfTranscript, Info, Warning, Error {type, reason},
"the connection is closed after any error")
https://docs.speechmatics.com/get-started/authentication (Bearer)
https://docs.speechmatics.com/administration/regions
(eu.rt.speechmatics.com for EU1; eu1.asr.api.speechmatics.com for batch)
https://docs.speechmatics.com/speech-to-text/models (`model` replaces the
deprecated `operating_point`; melia-1 and oak-1 take `language: multi`
and no max_delay, custom dictionary or disfluency removal)
https://docs.speechmatics.com/speech-to-text/features/custom-dictionary
(no more than 1000 entries recommended, an entry of more than 6 words dropped)
https://docs.speechmatics.com/speech-to-text/formatting (remove_disfluencies)
https://docs.speechmatics.com/speech-to-text/batch/synchronous (`wait`)
"""

import json
import math
import re
import urllib.parse
from dataclasses import dataclass, field

from talktype import credit
from talktype.interim import Segment
from talktype.realtime import clean

DEFAULT_URL = "wss://eu.rt.speechmatics.com/v2"  # EU1: the audio stays in the EU
# The real-time regions' hosts: a provider may name any of them.
REGION_HOSTS = (
    "eu.rt.speechmatics.com",
    "us.rt.speechmatics.com",
    "au.rt.speechmatics.com",
    "global.rt.speechmatics.com",
)
BATCH_URL = "https://eu1.asr.api.speechmatics.com/v2/jobs"
DEFAULT_MODEL = "enhanced"  # the most accurate single-language model
# Multilingual: they take `multi` as the language and refuse max_delay,
# the custom dictionary and disfluency removal.
MULTI_MODELS = ("melia-1", "oak-1")
MULTI = "multi"
# The bilingual packs of enhanced and standard: sent as they are, while
# another `xx_YY` is a locale whose language part is sent.
BILINGUAL_PACKS = ("ar_en", "cmn_en", "en_ms", "en_ta")
AUTO_MODEL = "melia-1"  # what detects the language when none is set
RATE = 16000  # pcm_s16le at the rate TalkType records: no resampling
AUDIO_BYTES = RATE * 2  # at most a second per message
# How late a final may come (0.7 to 4 s, the API's default 4): low, so
# words are typed soon after they are said.
DEFAULT_MAX_DELAY = 1.0
MAX_DELAY_RANGE = (0.7, 4.0)
# EndOfUtterance after this much silence (0 to 2 s; 0, the default, sends
# none): as long as the pause after which the other engines release a
# held number.
END_OF_UTTERANCE_S = 1.0
VOCAB_TERMS = 1000  # "no more than 1000 words or phrases" for performance
VOCAB_WORDS = 6  # a longer entry is dropped by the server
BATCH_WAIT_S = 60  # seconds the job request waits for the text
# A final whose end_time is within this of the audio sent covers it all.
END_MARGIN_S = 0.25
# Punctuation that belongs to the word before it.
_ATTACHED = ".,;:!?…)]}»”"
# Speechmatics keys are 32 characters; anything as long that looks like one is cut.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{24,}(?![A-Za-z0-9])")


def multilingual(model: str | None) -> bool:
    return model in MULTI_MODELS


def effective_model(model: str | None, code: str | None) -> str:
    """The model real-time runs: without a language (or with `multi`) an
    enhanced or standard one becomes AUTO_MODEL, which detects it, so a
    language override `auto` never stops TalkType at start."""
    model = model or DEFAULT_MODEL
    if multilingual(model) or (code and code != MULTI):
        return model
    return AUTO_MODEL


def _language(code: str | None) -> str | None:
    """A code as Speechmatics takes it: the language part (`en` for `en-GB`
    or `de_DE`); a bilingual pack (`cmn_en`) as it is."""
    if not code:
        return None
    code = code.lower()
    if code in BILINGUAL_PACKS:
        return code
    return code.replace("_", "-").split("-")[0]


def valid_max_delay(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    low, high = MAX_DELAY_RANGE
    return math.isfinite(value) and low <= value <= high


def vocab_that_fit(terms: list[str]) -> list[str]:
    """The terms that go as additional_vocab, in their order: at most
    VOCAB_TERMS, none of more than VOCAB_WORDS words, none empty."""
    kept = [t for t in terms if t.strip() and len(t.split()) <= VOCAB_WORDS]
    return kept[:VOCAB_TERMS]


def _options(model: str, code: str | None, vocab: list[str], verbatim: bool) -> dict:
    """The transcription_config fields real-time and batch share."""
    if multilingual(model):
        return {"model": model, "language": MULTI}
    config = {"model": model, "language": _language(code)}
    vocab = vocab_that_fit(vocab)
    if vocab:
        config["additional_vocab"] = [{"content": term} for term in vocab]
    if not verbatim:
        config["transcript_filtering_config"] = {"remove_disfluencies": True}
    return config


def start_recognition(
    model: str,
    code: str | None,
    vocab: list[str],
    verbatim: bool = True,
    max_delay: float = DEFAULT_MAX_DELAY,
) -> dict:
    """The first message: the audio format and the transcription settings.
    Without `verbatim` disfluencies are removed (#188)."""
    config = {**_options(model, code, vocab, verbatim), "enable_partials": True}
    if not multilingual(model):
        config["max_delay"] = max_delay
        config["conversation_config"] = {
            "end_of_utterance_silence_trigger": END_OF_UTTERANCE_S
        }
    return {
        "message": "StartRecognition",
        "audio_format": {"type": "raw", "encoding": "pcm_s16le", "sample_rate": RATE},
        "transcription_config": config,
    }


def chunks(pcm: bytes) -> list[bytes]:
    """The binary messages that send `pcm`, at most a second each; the
    server counts them, from 1, as their sequence numbers."""
    return [pcm[i : i + AUDIO_BYTES] for i in range(0, len(pcm), AUDIO_BYTES)]


def end_of_stream(last_seq_no: int) -> dict:
    """No more audio after the `last_seq_no` messages sent."""
    return {"message": "EndOfStream", "last_seq_no": last_seq_no}


def _text(event: dict) -> str:
    metadata = event.get("metadata")
    text = metadata.get("transcript") if isinstance(metadata, dict) else None
    return clean(text).strip()


def _reason(event: dict) -> str:
    """An Error message's reason and type, for the log, with anything that
    looks like a key cut out and control characters as spaces."""
    message = str(event.get("reason") or "unknown error")
    kind = event.get("type")
    text = f"{message} ({kind})" if kind else message
    return clean(_KEY_LIKE.sub("[redacted]", text))


@dataclass
class Transcript:
    """Speechmatics' messages as text to write.

    Final transcripts (AddTranscript) are never revised and come in order:
    each is written as it arrives, a space before it unless it starts with
    punctuation. An empty final (a stretch without words) writes nothing
    and ends no stretch. Partial transcripts cover the audio after the last
    final and are kept in `interim` for the Emacs tail. EndOfUtterance (a
    second of silence) ends a turn; EndOfTranscript, after EndOfStream,
    ends the transcript. Same interface as `deepgram.Transcript`.

    EndOfTranscript may not come (1 in 7 live runs, 2026-12): once
    EndOfStream is sent (`end_sent`) and some final arrived, `done()` also
    answers `covered_grace` after a final whose end_time reaches the audio
    sent, else `grace` after the last final (or EndOfStream). Such an end
    sets `uncertain` (the recording stays for the retry key) and logs one
    line of counts. Without any final only EndOfTranscript answers.

    With `type_interim` (#186, outside Emacs) the words two partials agree
    on are written before their final (`interim.Segment`), and a final
    writes only its words after them; one that contradicts them sets
    `uncertain`.
    """

    interim: str = ""  # the latest partial, "" after a final
    error: str | None = None  # the first error, which ends the session
    quota: bool = False  # the error is a used-up credit or quota (#153), not a rate limit
    refused: bool = False  # not_authorised: the key was refused
    acked: int = 0  # the last sequence number the server acknowledged
    # "no", "sent" (EndOfStream), then "answered" (EndOfTranscript)
    final_commit: str = "no"
    type_interim: bool = False
    uncertain: bool = False
    log: object = None  # (text) -> None; never the text
    grace: float = 1.5  # seconds after the last final without EndOfTranscript
    covered_grace: float = 0.3  # the same after a final reaching the audio's end
    now: object = None  # the clock; None: only EndOfTranscript answers
    finals: int = 0  # non-empty finals
    final_end: float = 0.0  # the latest final's end_time
    final_at: float | None = None  # when the latest final arrived
    end_at: float | None = None  # when EndOfStream went out
    audio_s: float = 0.0  # seconds of audio sent
    segment: Segment = field(default_factory=lambda: Segment(name="speechmatics"))
    _metadata: object = None

    def feed(self, event: dict) -> list[tuple[str, bool]]:
        if self.final_commit == "answered":
            return []
        kind = event.get("message", "")
        if kind == "AddPartialTranscript":
            self._sync()
            self.interim = _text(event)
            typed = self.segment.interim(self.interim)
            return [(" " + typed, False)] if typed else []
        if kind == "AddTranscript":
            self._metadata = event.get("metadata")
            return self._final(_text(event))
        if kind == "EndOfUtterance":
            return [("", True)]
        if kind == "AudioAdded":
            seq = event.get("seq_no")
            if isinstance(seq, int) and not isinstance(seq, bool):
                self.acked = max(self.acked, seq)
        elif kind == "EndOfTranscript" and self.final_commit == "sent":
            # Before EndOfStream it ends nothing: a server that stops early
            # closes the connection, which fails the stream.
            self.final_commit = "answered"
            # Words typed from a partial that no final confirmed stay on
            # screen: the recording is kept for the retry key.
            self.uncertain = self.uncertain or self.segment.typed_ahead
        elif kind == "Error":
            self.refused = self.refused or event.get("type") == "not_authorised"
            # `insufficient_funds`, one of the Error types of
            # https://docs.speechmatics.com/api-ref/realtime-transcription-websocket
            # (`quota_exceeded` there is the concurrent-connection limit: not credit).
            self.quota = self.quota or event.get("type") == "insufficient_funds"
            self.error = self.error or _reason(event)
        elif kind == "Warning" and self.log:
            # The type only: a reason may quote what was said.
            self.log(
                f"speechmatics warning: {clean(str(event.get('type') or 'unknown'))}"
            )
        return []

    def _final(self, text: str) -> list[tuple[str, bool]]:
        if not text:
            # Nothing settled in this stretch of audio: words typed from a
            # partial are still pending, not unheard; the partial after it
            # shows what is open.
            self.interim = ""
            return []
        self._sync()
        self.interim = ""
        self.finals += 1
        if self.now is not None:
            self.final_at = self.now()
        metadata = self._metadata
        end = metadata.get("end_time") if isinstance(metadata, dict) else None
        if isinstance(end, (int, float)) and not isinstance(end, bool):
            self.final_end = max(self.final_end, float(end))
        attached = text[: len(text) - len(text.lstrip(_ATTACHED))]
        rest = text[len(attached) :].strip()
        out = attached
        if rest:
            rest = self.segment.final(rest)
            self.uncertain = self.uncertain or self.segment.uncertain
            out += " " + rest if rest else ""
        return [(out, False)] if out else []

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
        """EndOfStream is sent next; done() waits for EndOfTranscript."""
        if self.final_commit != "answered":
            self.final_commit = "sent"

    def end_sent(self, audio_s: float) -> None:
        """EndOfStream went out after `audio_s` seconds of audio."""
        self.audio_s = audio_s
        if self.now is not None:
            self.end_at = self.now()

    def done(self) -> bool:
        if self.final_commit == "answered":
            return True
        if self.final_commit != "sent" or self.end_at is None or not self.finals:
            return False
        since = max(self.end_at, self.final_at or self.end_at)
        covered = self.final_end >= self.audio_s - END_MARGIN_S
        wait = self.covered_grace if covered else self.grace
        if self.now() - since < wait:
            return False
        self.final_commit = "answered"
        self.uncertain = True
        if self.log:
            reach = ", which reaches the audio's end" if covered else ""
            self.log(
                f"speechmatics: no EndOfTranscript {wait:g} s after the last final{reach}; "
                f"ended with {self.finals} finals"
            )
        return True

    def flush(self) -> str:
        """Nothing waits: finals were written as they arrived, and a
        partial may still be wrong."""
        return ""


# --- the batch jobs API, for the retry with final_engine api ---


def _host(url: str | None) -> str:
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def is_speechmatics(url: str | None) -> bool:
    """Whether `url` is Speechmatics' API."""
    host = _host(url)
    return host == "speechmatics.com" or host.endswith(".speechmatics.com")


def batch_url(base: str) -> str:
    """The job request's URL: `/v2/jobs/`, waiting for the text as `txt`;
    the URL's own `wait` and other parameters kept."""
    parts = urllib.parse.urlsplit(base)
    query = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k != "format"
    ]
    # At most BATCH_WAIT_S: the request's timeout is counted from it.
    waits = [v for k, v in query if k == "wait"]
    query = [(k, v) for k, v in query if k != "wait"]
    wait = waits[-1] if waits else ""
    wait = wait if wait.isdigit() and int(wait) <= BATCH_WAIT_S else str(BATCH_WAIT_S)
    query.insert(0, ("wait", wait))
    query.append(("format", "txt"))
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    return urllib.parse.urlunsplit(
        parts._replace(path=path, query=urllib.parse.urlencode(query))
    )


def job_url(base: str, job: str) -> str:
    """The URL of one job (to delete it once its text is in)."""
    parts = urllib.parse.urlsplit(base)
    path = parts.path.rstrip("/") + "/" + urllib.parse.quote(job, safe="")
    return urllib.parse.urlunsplit(parts._replace(path=path, query=""))


def job_config(
    model: str | None, code: str | None, vocab: list[str], verbatim: bool = True
) -> str:
    """The job's `config` form field. Without a language, batch detects it
    (`auto`), which real-time cannot."""
    model = model or DEFAULT_MODEL
    config = _options(model, code, vocab, verbatim)
    if not multilingual(model) and config["language"] in (None, MULTI):
        # Enhanced and standard detect it in batch; melia-1 and oak-1 take multi.
        config["language"] = "auto"
    return json.dumps({"type": "transcription", "transcription_config": config})


def job_id(body: str) -> str:
    """The job id of a job request's answer, whatever its status; "" if none."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return ""
    job = answer.get("id") if isinstance(answer, dict) else None
    return job if isinstance(job, str) else ""


def batch_text(body: str) -> tuple[str, str]:
    """The job id and text of a job request's answer. ValueError if the job
    is not done or the answer holds no transcript."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        answer = None
    if not isinstance(answer, dict):
        raise ValueError("the answer holds no transcript")
    status = answer.get("status")
    if status == "created":
        raise ValueError(f"the job was not done within {BATCH_WAIT_S} s")
    if status in ("rejected", "deleted"):
        raise ValueError(f"the job was {status}")
    text = answer.get("txt")
    if status != "done" or not isinstance(text, str):
        raise ValueError("the answer holds no transcript")
    return str(answer.get("id") or ""), clean(text).strip()


def error_message(body: str) -> str:
    """The error and detail of a refused job request, for the log:
    shortened, key-like runs and control characters cut; "" if none."""
    try:
        answer = json.loads(body)
    except (TypeError, ValueError):
        return ""
    if not isinstance(answer, dict):
        return ""
    parts = [answer.get(k) for k in ("error", "detail")]
    message = ": ".join(p for p in parts if isinstance(p, str) and p)
    return clean(_KEY_LIKE.sub("[redacted]", message))[:120].strip()
