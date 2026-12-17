"""Used-up credit of a cloud engine (#153): what counts as one, and what to say.

A cloud stream engine that runs out of credit or quota fails every
dictation the same way until the account is topped up. TalkType then
transcribes the recording locally and streams with a local engine for the
rest of the run (`transcription.credit_fallback: local`, the default). With
`error` it is refused with a clear status instead (#238), with `off` it is
an ordinary stream failure.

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


MODES = ("local", "error", "off")  # transcription.credit_fallback
DEFAULT_PROFILE = "local/nemotron"  # transcription.credit_fallback_profile (#246)
PROFILE_NONE = ("none", "off")
STATUS_CHARS = 50  # what the status detail shows
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{24,}(?![A-Za-z0-9_\-])")
_URL = re.compile(r"\b(?:https?|wss?)://\S+", re.IGNORECASE)
_SECRET_PARAM = re.compile(r"\b(?:api[_-]?key|key|token|secret)=\S+", re.IGNORECASE)


def mode(value) -> str:
    """`credit_fallback`'s value: local, error or off; the older true is
    local and false is off. Anything else is a config error naming the
    three values (ValueError)."""
    if value is None or value is True:
        return "local"
    if value is False:
        return "off"
    if isinstance(value, str) and value in MODES:
        return value
    raise ValueError(
        f"transcription.credit_fallback must be local, error or off "
        f"(true is local, false is off), got {value!r}"
    )


def profile_setting(value) -> str | None:
    """`credit_fallback_profile`'s value (#246): the profile's name, None for
    no profile switch (`none`, `off`, false or empty), the default for an
    unset one. Anything but text is a ValueError."""
    if value is None:
        return DEFAULT_PROFILE
    if value is False:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"transcription.credit_fallback_profile must be a profile name or none, got {value!r}"
        )
    name = value.strip()
    return None if name.lower() in ("", *PROFILE_NONE) else name


# The command-line key options: a key given there is another account than
# the profile's.
KEY_FLAGS = ("api_key_env", "api_key_command")


def profile_selected(kind: str, keys, linked: bool, given, base=()) -> bool:
    """Whether the profile profile.yaml links to is what chose the account
    that ran out (#246): `kind` is `stream` or `batch`, `keys` what the
    profile sets under `transcription`, `base` what config.yaml sets there,
    `linked` that it came from the link (not `--profile` or
    `$TALKTYPE_PROFILE`), `given` the options the command line gave. An
    engine from config.yaml or a flag is not, nor an endpoint or key the
    command line took over. The batch account is the profile's only where
    its `api_url` or `provider` wins: its `api_url` always, its `provider`
    unless config.yaml sets an explicit `api_url` (`providers.resolve`).
    `mode` and `final_engine` pick how an endpoint is used, not which
    account it is."""
    if not linked:
        return False
    if kind == "stream":
        return "stream_engine" in keys and "stream_engine" not in given
    if "api" in given or any(k in given for k in KEY_FLAGS):
        return False
    return "api_url" in keys or ("provider" in keys and "api_url" not in base)


def profile_line(engine: str, profile: str) -> str:
    """The log line after the profile link changed: names only."""
    return f"credit: {engine} has no credit left; profile now {profile}"


def reason(text, *secrets) -> str:
    """The provider's error text for the status: the given secrets (the key,
    of any length), URLs, `key=` queries and key-like runs cut out, line
    breaks and the code's trailing full stop gone. Never the key."""
    out = str(text or "")
    for secret in secrets:
        for one in (secret,) if isinstance(secret, str) else tuple(secret or ()):
            if one:
                out = out.replace(one, "")
    out = _URL.sub("", out)
    out = _SECRET_PARAM.sub("", out)
    out = _KEY_LIKE.sub("", out)
    return " ".join(out.split()).strip(" .;:,")


def _fit(text: str, room: int) -> str:
    """`text` cut to `room` characters at a word, with an ellipsis."""
    if len(text) <= room:
        return text
    # A trailing "(code)" repeats the message: it goes first.
    bare = re.sub(r"\s*\([^)]*\)$", "", text).rstrip(" .;:,")
    if bare and len(bare) <= room:
        return bare
    if room < 2:
        return ""
    cut = text[: room - 1]
    if " " in cut and text[room - 1] != " ":
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" .;:,(") + "…"


def vendor_name(host: str) -> str:
    """A batch API's host as the status names it: `elevenlabs` for
    `api.elevenlabs.io`, `deepgram` for `api.eu.deepgram.com`."""
    labels = [label for label in (host or "").split(".") if label]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "api")


def status_detail(engine: str, local: str, why: str = "", profile: str | None = None) -> str:
    """The detail of the `⚠️ CREDIT` status (50 characters fit): the
    provider's reason, shortened first, and always `now <engine>`; when the
    profile link changed (#246) the tail names the profile instead (the
    engine is in the log line). A tail leaving no room drops the reason."""
    name = provider(engine)
    why = reason(why)
    tail = f"; profile {profile}" if profile else f"; now {local}"
    room = STATUS_CHARS - len(name) - 2 - len(tail)
    if not why or (profile and room < 12):
        return f"{name} credit used up{tail}"
    return f"{name}: {_fit(why, room)}{tail}"


def error_detail(engine: str, why: str = "") -> str:
    """The detail of the `❌ CREDIT` status under `credit_fallback: error`."""
    name = provider(engine)
    why = reason(why)
    if not why:
        return f"{name} credit used up"
    return f"{name}: {_fit(why, STATUS_CHARS - len(name) - 2)}"


def log_line(engine: str, local: str, loading: bool) -> str:
    """One log line: names and engines only, never the key or any text."""
    delay = " (loading it first)" if loading else ""
    return (
        f"credit: {engine} has no credit left; local {local} transcribes this "
        f"recording and streams from now on{delay}"
    )
