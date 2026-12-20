"""`talktype --file PATH`: transcribe an audio or video file and exit (#263).

It uses the final engine a dictation would (local Whisper, Parakeet or
Nemotron, or the batch API, as the retry key would; never a stream
engine), the config, profile, language, vocabulary, prompt, numbers and
replacements, and prints the text on stdout (or writes `--output`).
Everything else goes to stderr. It needs no hotkeys, display or
PortAudio and takes no instance lock, so it runs beside the service: this
module never imports `talktype.app` (`tests/test_transcribe_file.py`
checks that no pynput or sounddevice is loaded).

Reading: a PCM WAV is read with the standard library; every other format
(mp3, m4a, ogg, video) through PyAV, which faster-whisper brings (the
`local` extra). The audio is converted to 16 kHz mono, as the engines and
the APIs get a recording.
"""

import argparse
import io
import math
import os
import sys
import urllib.parse
import wave
from pathlib import Path
from typing import Callable, NamedTuple

import numpy as np
import requests
from scipy.signal import resample_poly

from talktype import apikey, apiprompt, capabilities, deepgram, elevenlabs, engines
from talktype import language as languages
from talktype import nemotron, numerals, parakeet, replacements, speechmatics, usage

SAMPLE_RATE = 16000
# A WAV is read this many frames at a time, with this many frames of its
# neighbours on each side for the resampling filter (a few tenths of a second).
CHUNK_FRAMES = 1 << 21
CONTEXT_FRAMES = 1 << 13
REQUEST_TIMEOUT_S = 240
# Providers whose request size is limited; the file is refused, not cut.
API_MAX_BYTES = {"openai-api": 25 * 1024 * 1024}

KIND = "file"
SPEECHMATICS_DELETE_TIMEOUT_S = 5


class FileError(Exception):
    """The file can't be transcribed; the message is for the user."""


# === Reading the audio ===


def _pcm(frames: bytes, width: int, channels: int) -> np.ndarray:
    """Whole frames of PCM as mono float32 at the file's rate."""
    if width == 1:
        data = (np.frombuffer(frames, np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        data = np.frombuffer(frames, np.int16).astype(np.float32) / 32768
    elif width == 4:
        data = np.frombuffer(frames, np.int32).astype(np.float32) / 2147483648
    else:  # 3
        raw = np.frombuffer(frames, np.uint8)
        raw = raw[: len(raw) // 3 * 3].reshape(-1, 3).astype(np.int32)
        value = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        value = np.where(value >= 1 << 23, value - (1 << 24), value)
        data = value.astype(np.float32) / (1 << 23)
    if channels > 1:
        data = data[: len(data) // channels * channels].reshape(-1, channels).mean(axis=1)
    return data


def wav_info(path: Path) -> tuple[int, int, int, int] | None:
    """(channels, sample width, rate, frames) of a PCM WAV from its header;
    None if it isn't one."""
    try:
        with wave.open(str(path), "rb") as w:
            info = (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes())
    except (wave.Error, EOFError):
        return None
    return info if info[1] in (1, 2, 3, 4) and info[0] >= 1 and info[2] >= 1 else None


def _ratio(rate: int) -> tuple[int, int]:
    g = math.gcd(SAMPLE_RATE, rate)
    return SAMPLE_RATE // g, rate // g


def _wav(path: Path) -> np.ndarray | None:
    """A PCM WAV as 16 kHz mono float32; None if it isn't one. Read and
    resampled `CHUNK_FRAMES` at a time with `CONTEXT_FRAMES` of the
    neighbours on each side for the filter, so the memory is the 16 kHz
    result plus one chunk, however long the file is."""
    info = wav_info(path)
    if info is None:
        return None
    channels, width, rate, total = info
    up, down = _ratio(rate)
    # Chunk and context are multiples of `down`: each chunk then maps to a
    # whole number of output samples and the chunks join exactly.
    chunk = max(down, CHUNK_FRAMES // down * down)
    context = -(-CONTEXT_FRAMES // down) * down
    pieces = []
    with wave.open(str(path), "rb") as w:
        for pos in range(0, total, chunk):
            low = max(0, pos - context)
            high = min(total, pos + chunk + context)
            w.setpos(low)
            data = _pcm(w.readframes(high - low), width, channels)
            pieces.append(_slice(data, pos - low, min(chunk, total - pos), up, down))
    return np.concatenate(pieces).astype(np.float32) if pieces else np.zeros(0, np.float32)


def _slice(data: np.ndarray, lead: int, count: int, up: int, down: int) -> np.ndarray:
    """The `count` frames after the first `lead` of `data`, at 16 kHz."""
    if up == down:
        return data[lead : lead + count]
    out = resample_poly(data, up, down)
    start = lead // down * up
    return out[start : start + -(-count * up // down)]


def resample(data: np.ndarray, rate: int) -> np.ndarray:
    """`data` at `rate` as float32 at 16 kHz (band-limited)."""
    if rate != SAMPLE_RATE and len(data):
        data = resample_poly(data, *_ratio(rate))
    return np.asarray(data, dtype=np.float32)


def _av(path: Path) -> np.ndarray:
    """Any format PyAV (FFmpeg) reads, as 16 kHz mono float32."""
    try:
        import av
    except ImportError:
        raise FileError(
            f"{path} can't be read: it is not a PCM WAV file, and other formats need PyAV "
            f"(installed with the 'local' extra): {engines.install_command(engines.extras(['whisper']))}"
        ) from None
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise FileError(f"{path} can't be read: it has no audio")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            pieces = []
            for frame in container.decode(audio=0):
                for out in resampler.resample(frame):
                    pieces.append(out.to_ndarray().reshape(-1))
            for out in resampler.resample(None):
                pieces.append(out.to_ndarray().reshape(-1))
    except FileError:
        raise
    except Exception as e:  # av.error.FFmpegError, OSError, ValueError
        raise FileError(f"{path} can't be read: {type(e).__name__}") from None
    if not pieces:
        raise FileError(f"{path} can't be read: no audio in it")
    return np.concatenate(pieces).astype(np.float32) / 32768


def decode(path: Path) -> np.ndarray:
    """The audio of `path` as 16 kHz mono float32; FileError if unreadable."""
    path = Path(path)
    if not path.is_file():
        raise FileError(f"{path} can't be read: no such file")
    try:
        audio = _wav(path)
    except OSError as e:
        raise FileError(f"{path} can't be read: {e.strerror or type(e).__name__}") from None
    if audio is None:
        audio = _av(path)
    if not len(audio):
        raise FileError(f"{path} can't be read: no audio in it")
    return audio


def to_wav(audio: np.ndarray) -> bytes:
    """16-bit mono WAV bytes, as the APIs get a recording."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buffer.getvalue()


# === Settings ===


class Settings(NamedTuple):
    engine: str  # whisper, parakeet, nemotron or api
    language: str | None
    url: str | None
    api_model: str | None
    key: apikey.ApiKey
    model: str
    parakeet_model: str
    nemotron_model: str
    cpu_threads: int
    prompt: str | None
    vocabulary: list[str]
    api_vocabulary: bool
    hotwords: bool
    verbatim: bool
    numbers: bool
    replacer: replacements.Replacer
    overrides: dict
    warnings: list[str]


def _section(config: dict, name: str) -> dict:
    value = config.get(name) or {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a mapping, got {value!r}")
    return value


def _flag(section: dict, name: str, default: bool, where: str) -> bool:
    value = section.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(f"{where}.{name} must be true or false, got {value!r}")
    return value


def settings_from(config: dict, args: argparse.Namespace) -> Settings:
    """The settings of a merged config (as `usage.load_config` returns it)
    and the command line; ValueError for one that is wrong."""
    trans = _section(config, "transcription")
    text = _section(config, "text")
    url = args.api or trans.get("api_url")
    if isinstance(url, str) and not url.strip():
        url = None
    if url is not None and not isinstance(url, str):
        raise ValueError(f"transcription.api_url must be text, got {url!r}")
    final = args.final_engine or trans.get("final_engine")
    if args.api or (trans.get("mode") == "api" and url):
        engine = "api"
    elif final in (None, ""):
        engine = "whisper"  # never the stream engine
    elif final in engines.FINAL_ENGINES:
        engine = final
    else:
        raise ValueError(
            f"transcription.final_engine must be one of {', '.join(engines.FINAL_ENGINES)}, got {final!r}"
        )
    if engine == "api" and not url:
        raise ValueError("final_engine api needs transcription.api_url (or --api)")
    language = args.language if args.language is not None else trans.get("language")
    if language is not None and not isinstance(language, str):
        raise ValueError(f"transcription.language must be text, got {language!r}")
    if isinstance(language, str) and language.strip().lower() in ("", "auto"):
        language = None
    prompt = text.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        raise ValueError(f"text.prompt must be text, got {type(prompt).__name__}")
    terms, warnings = replacements.read_vocabulary(text.get("vocabulary"), text.get("vocabulary_files"))
    spellings = replacements.vocabulary(terms)
    replaced = replacements.parse(config.get("replacements"))
    # As the app's provider_after_args: `--api` is an explicit URL, whose key
    # is the command line's own key flags (never the config's or the
    # provider's, which belong to another host); a key flag alone is the one
    # key source.
    flagged = args.api_key_env is not None or args.api_key_command is not None
    if args.api or flagged:
        key_sources = (args.api_key_env, args.api_key_command)
    else:
        key_sources = (trans.get("api_key_env"), trans.get("api_key_command"))
    for key, value in zip(("api_key_env", "api_key_command"), key_sources):
        if value is not None and not (isinstance(value, str) and value.strip()):
            raise ValueError(f"transcription.{key} must be text, got {value!r}")
    cpu = trans.get("cpu_threads", min(8, os.cpu_count() or 4))
    return Settings(
        engine=engine,
        language=language,
        url=url,
        api_model=trans.get("api_model"),
        key=apikey.ApiKey(*key_sources),
        model=args.model or trans.get("model") or "base",
        parakeet_model=trans.get("parakeet_model") or parakeet.DEFAULT_MODEL,
        nemotron_model=trans.get("nemotron_model") or nemotron.DEFAULT_MODEL,
        cpu_threads=cpu if isinstance(cpu, int) and not isinstance(cpu, bool) else 4,
        prompt=(prompt or "").strip() or None,
        vocabulary=terms,
        api_vocabulary=_flag(text, "api_vocabulary", False, "text"),
        hotwords=_flag(text, "hotwords", True, "text"),
        verbatim=_flag(text, "verbatim", True, "text"),
        numbers=_flag(text, "numbers", True, "text"),
        replacer=replacements.Replacer({**spellings, **replaced}),
        overrides=capabilities.cost_overrides(config),
        warnings=warnings,
    )


def entry_of(s: Settings) -> capabilities.Capability:
    return capabilities.for_api(s.url) if s.engine == "api" else capabilities.ENTRIES[s.engine]


def model_of(entry: capabilities.Capability, s: Settings, trans: dict) -> str | None:
    model = trans.get(entry.model_key) if entry.model_key else None
    return model if isinstance(model, str) and model.strip() else entry.default_model


# === Engines ===


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def load_whisper(s: Settings):
    """The faster-whisper model; FileError if the extra is missing."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise FileError(engines.whisper_missing(engines.install_command(engines.extras(["whisper"])))) from None
    say(f"Loading Whisper model '{s.model}'...")
    return WhisperModel(s.model, device="auto", compute_type="auto", cpu_threads=s.cpu_threads)


def whisper_hotwords(model, s: Settings) -> str | None:
    if not (s.hotwords and s.vocabulary):
        return None
    tokenizer = model.hf_tokenizer

    def count(text):
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    return engines.whisper_hotwords(s.vocabulary, count)[0]


def transcribe_locally(s: Settings, audio: np.ndarray) -> str:
    if s.engine == "parakeet":
        if not engines.installed("parakeet"):
            raise FileError(
                "The parakeet engine needs the 'parakeet' extra: "
                + engines.install_command(engines.extras(["parakeet"]))
            )
        say(f"Loading Parakeet model '{s.parakeet_model}'...")
        return parakeet.transcribe(parakeet.load(s.parakeet_model, cpu_threads=s.cpu_threads), audio)
    if s.engine == "nemotron":
        if not engines.installed("nemotron"):
            raise FileError(
                "The nemotron engine needs the 'nemotron' extra: "
                + engines.install_command(engines.extras(["nemotron"]))
            )
        say(f"Loading Nemotron model '{s.nemotron_model}'...")
        engine = nemotron.load(s.nemotron_model, cpu_threads=s.cpu_threads)
        return nemotron.transcribe(engine, audio, s.language)
    model = load_whisper(s)
    segments, _ = model.transcribe(
        audio, language=languages.whisper_code(s.language),
        hotwords=whisper_hotwords(model, s), initial_prompt=apiprompt.clipped(s.prompt) or None,
    )
    return " ".join(seg.text for seg in segments).strip()


# === The batch APIs ===


def redacted(url: str | None) -> str:
    """The URL without user, password and query, for messages."""
    parts = urllib.parse.urlsplit(url or "")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def safe_for_key(url: str | None) -> bool:
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")


def wav_bytes(seconds: float) -> int:
    """The size of `seconds` of audio as the 16 kHz mono WAV the APIs get."""
    return int(seconds * SAMPLE_RATE) * 2 + 44


def check_size(s: Settings, size: int, seconds: float) -> None:
    provider = capabilities.api_provider(s.url)
    limit = API_MAX_BYTES.get(provider)
    if limit and size > limit:
        raise FileError(
            f"the file is {seconds / 60:.1f} minutes ({size / 1e6:.1f} MB as 16 kHz WAV); "
            f"{provider} accepts at most {limit / 1e6:.0f} MB. Split the file, or use a local "
            "engine (transcription.final_engine) or an API without this limit"
        )


def transcribe_api(s: Settings, wav: bytes, seconds: float) -> str:
    """The WAV through the batch API at s.url, as app.transcribe_api sends a
    recording; FileError for a refusal, never naming the key."""
    url = s.url
    check_size(s, len(wav), seconds)
    kind = capabilities.api_provider(url)
    terms = s.vocabulary if s.api_vocabulary else []
    buffer = io.BytesIO(wav)
    needs_key = kind in ("deepgram-api", "elevenlabs-api", "speechmatics-api")
    if needs_key and not s.key:
        raise FileError(f"{kind} needs an API key (transcription.api_key_env or api_key_command)")
    if s.key and not safe_for_key(url):
        raise FileError(f"refusing to send the API key over plain http to {redacted(url)}; use https")
    kwargs: dict = {"timeout": REQUEST_TIMEOUT_S}
    try:
        if kind == "deepgram-api":
            kwargs["auth"] = s.key.auth(scheme="Token")
            request_url = deepgram.listen_url(url, s.api_model, s.language, terms, s.verbatim)
            kwargs.update(data=wav, headers={"Content-Type": "audio/wav"})
        elif kind == "elevenlabs-api":
            kwargs["auth"] = s.key.auth(header="xi-api-key")
            request_url = url
            kwargs.update(
                files={"file": ("audio.wav", buffer, "audio/wav")},
                data=elevenlabs.form(s.api_model, s.language, terms, s.verbatim),
                allow_redirects=False,
            )
        elif kind == "speechmatics-api":
            kwargs["auth"] = s.key.auth()
            request_url = speechmatics.batch_url(url)
            kwargs.update(
                files={"data_file": ("audio.wav", buffer, "audio/wav")},
                data={"config": speechmatics.job_config(s.api_model, s.language, terms, s.verbatim)},
                allow_redirects=False, timeout=speechmatics.BATCH_WAIT_S + 30,
            )
        else:
            kwargs["auth"] = s.key.auth()
            request_url = url
            files = {"file": ("audio.wav", buffer, "audio/wav")}
            if apiprompt.is_openai(url):
                data = apiprompt.form(url, s.api_model, s.language, terms, s.prompt)
            else:
                data = {"language": s.language}
                if apiprompt.clipped(s.prompt):
                    data["prompt"] = apiprompt.clipped(s.prompt)
            kwargs.update(files=files, data=data)
    except apikey.ApiKeyError as e:
        raise FileError(f"API key: {e}") from None
    try:
        resp = requests.post(request_url, **kwargs)
    except requests.RequestException as e:
        raise FileError(f"API request to {redacted(url)} failed: {type(e).__name__}") from None
    if s.key and resp.status_code in (401, 403):
        s.key.forget()
        raise FileError(f"API refused the key (HTTP {resp.status_code}) from {s.key.describe()}")
    if resp.status_code >= 400:
        raise FileError(f"API at {redacted(url)} answered HTTP {resp.status_code}")
    job = speechmatics.job_id(resp.text) if kind == "speechmatics-api" else ""
    try:
        if kind == "deepgram-api":
            return deepgram.transcript(resp.text)
        if kind == "elevenlabs-api":
            return elevenlabs.transcript(resp.text)
        if kind == "speechmatics-api":
            return speechmatics.batch_text(resp.text)[1]
    except ValueError as e:
        raise FileError(f"API at {redacted(url)}: {e}") from None
    finally:
        # Speechmatics keeps the recording with the job, also one not done
        # in time or rejected; a failed delete never costs the text.
        if job:
            try:
                requests.delete(
                    speechmatics.job_url(url, job), auth=kwargs["auth"],
                    timeout=SPEECHMATICS_DELETE_TIMEOUT_S, allow_redirects=False,
                )
            except requests.RequestException as e:
                say(f"speechmatics: the job was not deleted: {type(e).__name__}")
    try:
        return resp.json().get("text", "").strip()
    except Exception:
        return resp.text.strip()


# === The command ===


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="talktype --file",
        description="Transcribe an audio or video file with the configured final engine "
        "and print the text (see README: Transcribing a file).",
    )
    p.add_argument("--file", required=True, metavar="PATH", help="audio or video file to transcribe")
    p.add_argument("--output", "-o", metavar="FILE", help="write the text here instead of stdout")
    p.add_argument("--profile", help="profile path, or none (default: as the service)")
    p.add_argument("--language", help="language code (default: transcription.language)")
    p.add_argument("--api", metavar="URL", help="transcribe through this API")
    p.add_argument("--api-key-env", metavar="VAR", help="environment variable with the API key")
    p.add_argument("--api-key-command", metavar="CMD", help="command that prints the API key")
    p.add_argument("--final-engine", choices=engines.FINAL_ENGINES, help="whisper, parakeet, nemotron or api")
    p.add_argument("--model", help="Whisper model (default: transcription.model)")
    return p


def same_file(source: Path, output: Path) -> bool:
    """Whether `output` is `source` itself: the same path, a symlink to it or
    a hard link (an output not there yet is none of these)."""
    try:
        return output.exists() and os.path.samefile(source, output)
    except OSError:
        return False


def run(args: argparse.Namespace) -> int:
    try:
        config = usage.load_config(profile=args.profile, final_engine=args.final_engine)
        s = settings_from(config, args)
    except ValueError as e:
        say(f"Config error: {e}")
        return 1
    for warning in s.warnings:
        say(f"Warning: {warning}")
    try:
        source = Path(args.file)
        if args.output and same_file(source, Path(args.output)):
            raise FileError(f"--output {args.output} is the same file as the input; it would be overwritten")
        if s.engine == "api":
            info = wav_info(source) if source.is_file() else None
            if info:  # a PCM WAV's length is in its header: refuse before reading it
                seconds = info[3] / info[2]
                check_size(s, wav_bytes(seconds), seconds)
        audio = decode(source)
        seconds = len(audio) / SAMPLE_RATE
        if s.engine == "api":
            heard = transcribe_api(s, to_wav(audio), seconds)
        else:
            heard = transcribe_locally(s, audio)
    except FileError as e:
        say(f"Error: {e}")
        return 1
    except Exception as e:
        say(f"Error: transcription failed: {type(e).__name__}: {e}")
        return 1
    record(s, config, seconds)
    text = s.replacer.apply(numerals.Numerals(s.language, s.numbers).apply(heard)).strip()
    if not text:
        say("No speech heard.")
    try:
        if args.output:
            Path(args.output).write_text(text + "\n" if text else "", encoding="utf-8")
        else:
            sys.stdout.write(text + "\n" if text else "")
            sys.stdout.flush()
    except OSError as e:
        say(f"Error: {args.output or 'stdout'} can't be written: {e.strerror or type(e).__name__}")
        return 1
    return 0


def record(s: Settings, config: dict, seconds: float) -> None:
    """Count the file in the usage file as kind `file`; never fails the text."""
    try:
        entry = entry_of(s)
        trans = config.get("transcription") or {}
        usage.append(usage.record(KIND, entry, seconds, model_of(entry, s, trans), s.language, s.overrides))
    except Exception as e:
        say(f"usage not recorded: {type(e).__name__}: {e}")


def main(argv: list[str] | None = None) -> int:
    return run(parser().parse_args(sys.argv[1:] if argv is None else argv))
