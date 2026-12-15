"""Used-up credit of a cloud engine (#153): what counts as one, and what to say.

A cloud stream engine that runs out of credit or quota fails every
dictation the same way until the account is topped up. TalkType then
transcribes the recording locally and streams with a local engine for the
rest of the run (`transcription.credit_fallback`, default on).

Each provider's own module says which of its errors that is (a `quota`
flag on its `Transcript`, with the doc page named); this module holds what
they share: the text rule, the choice of the local engine and the words.
A rate limit (HTTP 429 for too many requests, concurrent connections,
per-minute quotas) is never a used-up credit: it passes, the account is
fine.

No pynput, X11 or sounddevice dependencies.
"""

import re

# Words of an error that say the money or the quota is gone. Matched on the
# error's code, type, status and message, joined.
_LACK = re.compile(
    r"insufficient[\s_-]*(funds?|credits?|balance|quota)"
    r"|(out|ran out) of[\s_-]*(credits?|funds|quota)"
    r"|(credits?|balance|funds?)[\s_-]*(is |are |has been |have been )?(exhausted|used[\s_-]*up|depleted)"
    r"|payment[\s_-]*required"
    r"|exceeded your current quota"
    r"|quota[\s_-]*exceeded",
    re.IGNORECASE,
)
# Words of a rate limit: the same message may name a quota "per minute".
_RATE = re.compile(
    r"rate[\s_-]*limit|too many (requests|connections)|concurren|throttl"
    r"|per[\s_-]*(minute|second)|requests per|retry (in|after)|try again (in|later)",
    re.IGNORECASE,
)
PAYMENT_REQUIRED = 402  # HTTP "Payment Required": an empty balance


def lacks(*parts) -> bool:
    """Whether the error's parts (code, type, status, message ...) say the
    credit or quota is used up and not that requests come too fast."""
    text = " ".join(str(part) for part in parts if part not in (None, ""))
    return bool(_LACK.search(text)) and not _RATE.search(text)


def payment_required(code) -> bool:
    """Whether a status or error code is HTTP 402 (a number or its text)."""
    return str(code).strip() == str(PAYMENT_REQUIRED)


def error_lacks(error) -> bool:
    """`lacks` for an error object (dict) or a plain message: 402 as
    `code`/`status_code`/`status`, or the words of its text fields."""
    if not isinstance(error, dict):
        return lacks(error)
    codes = (error.get("code"), error.get("status_code"), error.get("status"))
    if any(payment_required(code) for code in codes):
        return True
    return lacks(*(error.get(key) for key in ("code", "type", "status", "message")))


def local_engine(nemotron_installed: bool) -> str:
    """The engine that takes over: Nemotron if its extra is installed,
    else Whisper (faster-whisper, which TalkType needs anyway)."""
    return "nemotron" if nemotron_installed else "whisper"


def provider(engine: str) -> str:
    """A cloud stream engine's name as the status shows it: `elevenlabs`
    for `elevenlabs-realtime`."""
    return engine.removesuffix("-realtime")


def status_detail(engine: str, local: str) -> str:
    """The detail of the `⚠️ CREDIT` status (50 characters fit)."""
    return f"{provider(engine)} credit used up; now {local}"


def log_line(engine: str, local: str, loading: bool) -> str:
    """One log line: names and engines only, never the key or any text."""
    delay = " (loading it first)" if loading else ""
    return (
        f"credit: {engine} has no credit left; local {local} transcribes this "
        f"recording and streams from now on{delay}"
    )
