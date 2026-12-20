"""Which engines run, given the configured ones and the extras installed.

An engine whose extra is missing used to stop TalkType at start, and as a
systemd service it then restarted every 5 s. `choose` falls back to an
installed engine instead (stream: nemotron, else parakeet, else whisper;
final: whisper; nemotron streams only when the final engine is unset or
nemotron, as it runs no final pass of another engine) and words the install command for the missing extras. No
pynput, X11 or audio dependencies; the engines' modules are not imported.

openai-realtime (#126) streams through OpenAI's Realtime API,
mistral-realtime (#132) through Mistral's Voxtral Realtime,
deepgram-realtime (#135) through Deepgram and elevenlabs-realtime (#134)
through ElevenLabs Scribe v2 Realtime and gemini-realtime (#171) through
Google's Gemini Transcribe Live, speechmatics-realtime (#201) through
Speechmatics, soniox-realtime (#200) through Soniox,
assemblyai-realtime (#215) through AssemblyAI and gladia-realtime
(#216) through Gladia: the CLOUD engines.
They need the `realtime` extra and an API key, and like nemotron
their session finishes without a final pass. With final_engine api they
are the setups that need no local model, so no faster-whisper either.
"""

import importlib.util
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple

SOURCE = "git+https://github.com/ChristianGeng/talktype"

# The module each extra brings, in pyproject.toml's order.
EXTRA_MODULE = {
    "local": "faster_whisper",
    "parakeet": "onnx_asr",
    "nemotron": "onnxruntime_genai",
    "realtime": "websockets",
    "server": "fastapi",
}
ENGINE_EXTRA = {
    "whisper": "local",
    "parakeet": "parakeet",
    "nemotron": "nemotron",
    "openai-realtime": "realtime",
    "mistral-realtime": "realtime",
    "deepgram-realtime": "realtime",
    "elevenlabs-realtime": "realtime",
    "gemini-realtime": "realtime",
    "speechmatics-realtime": "realtime",
    "soniox-realtime": "realtime",
    "assemblyai-realtime": "realtime",
    "gladia-realtime": "realtime",
}
LOCAL_ENGINES = ("whisper", "parakeet", "nemotron")
ENGINES = tuple(ENGINE_EXTRA)  # stream_engine
# The final pass, retry and Nemotron's rescue can also go to the API (#91).
FINAL_ENGINES = LOCAL_ENGINES + ("api",)
# Their session's finish is the final pass: no final pass of another engine.
NATIVE = (
    "nemotron",
    "openai-realtime",
    "mistral-realtime",
    "deepgram-realtime",
    "elevenlabs-realtime",
    "gemini-realtime",
    "speechmatics-realtime",
    "soniox-realtime",
    "assemblyai-realtime",
    "gladia-realtime",
)
# Streaming from an API over a WebSocket: an API key, no local model.
CLOUD = (
    "openai-realtime",
    "mistral-realtime",
    "deepgram-realtime",
    "elevenlabs-realtime",
    "gemini-realtime",
    "speechmatics-realtime",
    "soniox-realtime",
    "assemblyai-realtime",
    "gladia-realtime",
)
STREAM_FALLBACK = ("nemotron", "parakeet", "whisper")


def installed(extra: str) -> bool:
    """Whether the extra's module can be imported, without importing it."""
    try:
        return importlib.util.find_spec(EXTRA_MODULE[extra]) is not None
    except ValueError:  # imported already, without a __spec__
        return True


def extras(
    engines: Iterable[str], installed: Callable[[str], bool] = installed, local: bool = True
) -> list[str]:
    """The extras the engines need plus those installed already.

    `local` is among them unless local=False: Whisper is loaded whatever
    the engines, except with a CLOUD engine and final_engine api.
    """
    # `api` (final_engine api, #91) needs no extra.
    needed = ({"local"} if local else set()) | {
        ENGINE_EXTRA[engine] for engine in engines if engine in ENGINE_EXTRA
    }
    return [extra for extra in EXTRA_MODULE if extra in needed or installed(extra)]


class ModelError(SystemExit):
    """An engine's extra imports, but its model can't be downloaded or loaded.

    Raised by the engines' loaders. Reinstalling the extra doesn't touch
    the model (#118), so the message says what does help, and `choose`
    gives no install command for it. As SystemExit, the start falls back
    to another engine like for a missing extra.
    """


class ModelFailure(str):
    """A reason in choose's `failed` that is the model's (ModelError), not the install's."""


def install_command(extras: Iterable[str]) -> str:
    return f"uv tool install --force 'talktype[{','.join(extras)}] @ {SOURCE}'"


def whisper_missing(command: str) -> str:
    """Why TalkType cannot run locally without faster-whisper."""
    return (
        "faster-whisper is not installed (the 'local' extra).\n"
        f"Install with: {command}\n"
        "Or use --api to connect to a Whisper API server."
    )


class Choice(NamedTuple):
    stream_engine: str
    final_engine: str
    warning: str | None  # an engine fell back
    error: str | None  # nothing usable is installed


def choose(
    stream: bool,
    stream_engine: str,
    final_engine: str | None,
    installed: Callable[[str], bool] = installed,
    failed: Mapping[str, str] | None = None,
    api_url: str | None = None,
    api_key: bool = False,
    local_optional: bool = False,
) -> Choice:
    """The engines to run with and what to tell the user about them.

    final_engine None is the default: the engine that streams, else whisper.
    The streaming engine matters only with stream on. `failed` maps engines
    whose extra imports but that failed to load to the reason; they fall
    back like a missing extra. The warning names the install command for
    missing extras and failed engines, but not for a reason that is a
    ModelFailure (a broken or missing model). final_engine `api` needs
    `api_url` and no extra; without one it falls back to whisper. The CLOUD stream engines
    need `api_key` (api_key_env or api_key_command set). `local_optional`
    lets an api final engine run without the `local` extra (nothing streams).
    """
    failed = failed or {}
    present = {extra for extra in EXTRA_MODULE if installed(extra)}

    def usable(engine):
        if engine == "api":
            return bool(api_url)
        if engine in CLOUD and not api_key:
            return False
        return ENGINE_EXTRA[engine] in present and engine not in failed

    def why(engine):
        if engine == "api":
            return "needs transcription.api_url"
        if engine in failed:
            return f"failed to load ({failed[engine]})"
        key = "an API key (transcription.api_key_env set and not empty, or api_key_command)"
        if engine in CLOUD and not api_key:
            if ENGINE_EXTRA[engine] in present:
                return f"needs {key}"
            return f"needs the '{ENGINE_EXTRA[engine]}' extra, which is not installed, and {key}"
        return f"needs the '{ENGINE_EXTRA[engine]}' extra, which is not installed"

    def needs_install(engine):
        """Whether installing the extras would make the engine usable."""
        if engine == "api":
            return False
        if engine in failed:
            return not isinstance(failed[engine], ModelFailure)
        return ENGINE_EXTRA[engine] not in present

    notes, named = [], []  # named: the engines the notes are about
    if final_engine == "api" and not usable("api"):
        notes.append(f"final_engine api {why('api')}; final_engine whisper instead.")
        final_engine = "whisper"

    # NemotronSession.finish() is the final pass: final_engine does not apply,
    # except api, which retries and rescues what Nemotron heard nothing in.
    # The same for the CLOUD engines, which retry with Whisper otherwise.
    native = stream and stream_engine in NATIVE and usable(stream_engine)
    # Streaming from the cloud, retry by the API: no local model at all.
    cloud = native and stream_engine in CLOUD and final_engine == "api"
    # `local_optional` (a translation, #262): the API is the final engine and
    # nothing streams, so Whisper is not needed. Judged after a fallback: an
    # api final engine that was not usable became whisper.
    cloud = cloud or (local_optional and not stream and final_engine == "api")
    wanted = ([stream_engine] if stream else []) + ([] if native else [final_engine or "whisper"])
    command = install_command(extras([e for e in wanted if e != "api"], installed, local=not cloud))
    if "local" not in present and not cloud:
        error = whisper_missing(command)
        if stream and stream_engine in CLOUD and not native:
            error = f"stream_engine {stream_engine} {why(stream_engine)}.\n{error}"
        return Choice(stream_engine, final_engine or stream_engine, None, error)
    if native:
        warning = "\n".join(notes) if notes else None
        if stream_engine in CLOUD:
            # Retry goes to the API or to local Whisper; nothing else runs.
            final_engine = "api" if final_engine == "api" else "whisper"
        return Choice(stream_engine, final_engine or stream_engine, warning, None)

    if final_engine is not None and not usable(final_engine):
        notes.append(f"final_engine {final_engine} {why(final_engine)}; final_engine whisper instead.")
        named.append(final_engine)
        final_engine = "whisper"
    if stream and not usable(stream_engine):
        # NemotronSession has no final pass of another engine, so it only
        # stands in when the final engine is unset or nemotron itself.
        fallback = [
            e for e in STREAM_FALLBACK if final_engine in (None, "nemotron", "api") or e != "nemotron"
        ]
        used = next(e for e in fallback if usable(e))
        skipped = [e for e in fallback[: fallback.index(used)] if e in failed and e != stream_engine]
        also = "".join(f", {e} failed to load ({failed[e]})" for e in skipped)
        notes.append(f"stream_engine {stream_engine} {why(stream_engine)}{also}; streaming with {used} instead.")
        named += [stream_engine, *skipped]
        stream_engine = used
    if final_engine is None:
        final_engine = stream_engine if stream else "whisper"
    install = [f"Install with: {command}"] if any(map(needs_install, named)) else []
    warning = "\n".join([*notes, *install]) if notes else None
    return Choice(stream_engine, final_engine, warning, None)


# Whisper's decoder takes 448 tokens in all: the prompt and the text it
# writes. faster-whisper's prompt is <|startofprev|>, the hotwords, up to
# 223 tokens of the text before the current 30 s window (long recordings),
# and up to four task tokens; it cuts hotwords only at 223 tokens, mid-term,
# which with a full history overflows 448 ("No position encodings are
# defined for positions >= 448", CodeRabbit on #79). So the hotwords get
# what is left after the history, the task tokens and room for a window's
# text: 30 s of fast speech (about 100 words) is about 140 tokens, plus
# timestamps.
WHISPER_MAX_TOKENS = 448
WHISPER_HISTORY_TOKENS = 223
WHISPER_TASK_TOKENS = 5
WHISPER_TEXT_TOKENS = 160
WHISPER_HOTWORD_TOKENS = (
    WHISPER_MAX_TOKENS - WHISPER_HISTORY_TOKENS - WHISPER_TASK_TOKENS - WHISPER_TEXT_TOKENS
)  # 60: about 20 terms


def whisper_hotwords(
    terms: list[str], count_tokens: Callable[[str], int]
) -> tuple[str | None, int]:
    """The vocabulary as Whisper hotwords: whole terms, as many as fit.

    count_tokens(text) is the number of tokens Whisper's tokenizer makes of
    text. Returns the hotwords (None without terms) and how many terms fit.
    """
    kept: list[str] = []
    for term in terms:
        if count_tokens(" " + " ".join(kept + [term])) > WHISPER_HOTWORD_TOKENS:
            break
        kept.append(term)
    return (" ".join(kept) or None), len(kept)
