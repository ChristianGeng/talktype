"""Compare the speech engines on your own voice (#47).

    uv run --extra local --extra parakeet --extra nemotron \
        bench/asr_compare.py record ~/talktype-bench
    uv run --extra local --extra parakeet --extra nemotron \
        bench/asr_compare.py evaluate ~/talktype-bench

`record` shows the sentences from bench/sentences.yaml one at a time and saves
each reading as NN.wav with its reference in NN.json. `evaluate` runs every
recording through Nemotron as TalkType streams it, Parakeet over the whole
recording and faster-whisper base and small, and prints word error rate,
vocabulary terms right and real-time factor, with and without the config's
replacements. Recordings stay where you put them, outside the repository.

The engines `api` and `api-vocab` (#86 step 3) send every recording to the
API in the config's transcription.api_url (with the profile on top, as
TalkType reads it), the second with the vocabulary as its prompt or
context_bias. They upload your recordings and cost money; ask for them
explicitly:

    uv run bench/asr_compare.py evaluate ~/talktype-bench --engines api,api-vocab
"""

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # the talktype package

from talktype import apiprompt  # noqa: E402
from talktype import profiles  # noqa: E402
from talktype import replacements  # noqa: E402

SAMPLE_RATE = 16000
SENTENCES = Path(__file__).with_name("sentences.yaml")
CONFIG = Path.home() / ".config" / "talktype" / "config.yaml"
PROFILE = CONFIG.with_name("profile.yaml")

# Words, keeping inner hyphens and apostrophes: "onnx-asr", "let's".
_WORD = re.compile(r"\w+(?:['’-]\w+)*")


def words(text: str) -> list[str]:
    """Normalised words for scoring: lower case, punctuation dropped."""
    return [w.replace("’", "'") for w in _WORD.findall(text.lower())]


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    """Word-level Levenshtein distance (substitutions, insertions, deletions)."""
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


def term_found(term: str, hyp: list[str]) -> bool:
    """Whether the term's words occur contiguously in the hypothesis."""
    t = words(term)
    return any(hyp[i : i + len(t)] == t for i in range(len(hyp) - len(t) + 1))


def load_sentences(path: Path = SENTENCES) -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sentences"]


def profile_path() -> tuple[Path | None, bool]:
    """The profile TalkType would read, and whether it was named:
    $TALKTYPE_PROFILE ('none' for none), else profile.yaml next to the config."""
    chosen = os.environ.get("TALKTYPE_PROFILE")
    if chosen is None:
        return PROFILE, False
    if chosen.strip().lower() in ("", "none"):
        return None, True
    return Path(chosen).expanduser(), True


def load_config(
    path: Path = CONFIG, profile: Path | None = None, named: bool = False
) -> dict:
    """config.yaml with the profile on top, as TalkType reads them; a named
    profile that doesn't exist stops, as in TalkType."""
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError:
        config = {}
    except (yaml.YAMLError, UnicodeError) as e:
        raise SystemExit(f"{path}: {e}") from None
    if not isinstance(config, dict):
        raise SystemExit(f"{path} must hold a mapping")
    try:
        chosen = profiles.read(profile) if profile else None
    except profiles.ProfileError as e:
        raise SystemExit(str(e)) from None
    if chosen is None and profile and named:
        raise SystemExit(f"profile {profile} does not exist")
    merged = profiles.merge(config, chosen.data) if chosen else config
    for section in ("transcription", "text"):
        if not isinstance(merged.get(section) or {}, dict):
            raise SystemExit(f"{section} must be a mapping, got {merged[section]!r}")
    return merged


def redacted(url: str) -> str:
    """The URL without user, password and query, for messages."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def api_url(config: dict) -> str:
    """transcription.api_url; stops unless it is OpenAI-compatible."""
    url = (config.get("transcription") or {}).get("api_url")
    try:
        shown = redacted(url) if isinstance(url, str) else repr(url)
    except ValueError:  # urlsplit: e.g. an unclosed [ in the host
        raise SystemExit("transcription.api_url is not a valid URL") from None
    if not isinstance(url, str) or not apiprompt.is_openai(url):
        raise SystemExit(
            "the api engines need transcription.api_url, an OpenAI-compatible "
            f"URL such as .../v1/audio/transcriptions; got {shown}"
        )
    return url


def api_terms(config: dict) -> list[str]:
    """The vocabulary for api-vocab; stops if no term would reach the API,
    so no paid pass repeats the plain api one."""
    text = config.get("text") or {}
    try:
        terms, warnings = replacements.read_vocabulary(
            text.get("vocabulary"), text.get("vocabulary_files")
        )
    except ValueError as e:
        raise SystemExit(str(e)) from None
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if not apiprompt.fields(api_url(config), terms)[0]:
        raise SystemExit(
            "api-vocab would send no hint (empty vocabulary, or its first term "
            "too long), so it would only repeat the api engine; nothing sent"
        )
    return terms


def api_request(config: dict, lang: str, terms: list[str]) -> tuple[str, dict]:
    """The URL and form fields TalkType's API mode sends, for one recording."""
    url = api_url(config)
    model = (config.get("transcription") or {}).get("api_model")
    return url, apiprompt.form(url, model, lang, terms)


def api_key(config: dict):
    """The configured API key, read on first use; shared by api and api-vocab,
    so a key command (a password store) runs once."""
    from talktype import apikey

    trans = config.get("transcription") or {}
    return apikey.ApiKey(trans.get("api_key_env"), trans.get("api_key_command"))


def api_engine(config: dict, vocab: bool, key=None):
    """function(audio, lang) -> text through the configured API.

    Everything that can fail without an upload (URL, vocabulary, key) is
    checked here, before the first recording is sent or timed.
    """
    import io

    import requests
    from scipy.io import wavfile

    from talktype import apikey

    if key is None:
        key = api_key(config)
    url = api_url(config)
    terms = api_terms(config) if vocab else []
    parts = urllib.parse.urlsplit(url)
    if (
        key
        and parts.scheme != "https"
        and parts.hostname not in ("localhost", "127.0.0.1", "::1")
    ):
        raise SystemExit("refusing to send the API key over plain http; use https")
    try:
        auth = key.auth()  # read once, so no pass times a password store
    except apikey.ApiKeyError as e:
        raise SystemExit(f"API key: {e}") from None

    def transcribe(audio, lang):
        if not audio.any():
            return ""  # the warm-up: no upload, no cost
        wav = io.BytesIO()
        wavfile.write(
            wav, SAMPLE_RATE, (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        )
        wav.seek(0)
        url, data = api_request(config, lang, terms)
        # requests' messages carry the full URL; name it without credentials.
        try:
            resp = requests.post(
                url,
                files={"file": ("audio.wav", wav, "audio/wav")},
                data=data,
                auth=auth,
                timeout=240,
            )
        except requests.RequestException as e:
            raise SystemExit(
                f"API request to {redacted(url)} failed: {type(e).__name__}"
            ) from None
        if resp.status_code >= 400:
            raise SystemExit(f"API at {redacted(url)} answered HTTP {resp.status_code}")
        # As transcribe_api: {"text": ...}, else the body as plain text.
        try:
            return resp.json().get("text", "").strip()
        except (ValueError, AttributeError):
            return resp.text.strip()

    return transcribe


def load_replacer(path: Path = CONFIG) -> replacements.Replacer:
    """The replacement list of the config with the profile on top, as
    TalkType writes; an empty one without either."""
    config = load_config(path, *profile_path())
    try:
        return replacements.Replacer(replacements.parse(config.get("replacements")))
    except ValueError as e:
        raise SystemExit(str(e)) from None


# --- record ------------------------------------------------------------------


def record_one() -> np.ndarray:
    """Record from the default microphone between two presses of Enter."""
    import sounddevice as sd

    blocks = []
    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        callback=lambda data, frames, t, status: blocks.append(data.copy()),
    ):
        input("  recording... press Enter when done ")
    return np.concatenate(blocks).ravel() if blocks else np.zeros(0, np.float32)


def record(out: Path):
    from scipy.io import wavfile

    out.mkdir(parents=True, exist_ok=True)
    sentences = load_sentences()
    print(f"{len(sentences)} sentences. Read each one at your normal pace.")
    print("Enter starts and stops; 'r' + Enter repeats the last; 'q' quits.\n")

    # Resume after the recordings already there instead of overwriting them;
    # only 'r' replaces one, on purpose. A take counts once both files exist.
    def done(i):
        return all((out / f"{i + 1:02d}{ext}").exists() for ext in (".wav", ".json"))

    n = next((i for i in range(len(sentences)) if not done(i)), len(sentences))
    if n:
        print(f"{n} recordings already in {out}; continuing with number {n + 1}.\n")
    while n < len(sentences):
        s = sentences[n]
        name = out / f"{n + 1:02d}"
        print(f"[{n + 1}/{len(sentences)}] ({s['lang']})  {s['text']}")
        answer = input("  press Enter to start ").strip().lower()
        if answer == "q":
            break
        if answer == "r" and n:
            n -= 1
            continue
        audio = record_one()
        # The reference first: evaluate only looks at WAVs, so a JSON left
        # without its WAV by an interruption is ignored and rewritten.
        Path(f"{name}.json").write_text(
            json.dumps(s, ensure_ascii=False), encoding="utf-8"
        )
        wavfile.write(
            f"{name}.wav", SAMPLE_RATE, (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        )
        print(f"  saved {name.name}.wav ({len(audio) / SAMPLE_RATE:.1f} s)\n")
        n += 1


# --- evaluate ----------------------------------------------------------------


def engines(names: list[str]):
    """name -> function(audio, lang) -> text, loading only what is asked for."""
    found = {}
    if "nemotron" in names:
        from talktype import nemotron

        engine = nemotron.load(cpu_threads=4)

        def stream(audio, lang):
            # As TalkType streams it: fixed chunks as they arrive, then flush.
            s = nemotron.Stream(engine, lang)
            step = int(SAMPLE_RATE * 0.05)
            text = "".join(
                s.feed(audio[i : i + step]) for i in range(0, len(audio), step)
            )
            return (text + s.flush()).strip()

        found["nemotron"] = stream
    if "parakeet" in names:
        from talktype import parakeet

        model = parakeet.load(cpu_threads=8)
        # model=model binds now: the whisper loop below reuses the name
        found["parakeet"] = lambda audio, lang, model=model: parakeet.transcribe(
            model, audio
        )
    for size in ("base", "small"):
        if f"whisper-{size}" in names:
            from faster_whisper import WhisperModel

            model = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=8)

            def whisper(audio, lang, model=model):
                segments, _ = model.transcribe(audio, language=lang, beam_size=5)
                return " ".join(seg.text.strip() for seg in segments).strip()

            found[f"whisper-{size}"] = whisper
    if {"api", "api-vocab"} & set(names):
        config = load_config(CONFIG, *profile_path())
        key = api_key(config)
        for name, vocab in (("api", False), ("api-vocab", True)):
            if name in names:
                found[name] = api_engine(config, vocab, key)
        # Where the recordings go, before the first one does.
        model = (config.get("transcription") or {}).get("api_model") or "whisper-1"
        print(f"api engines: {model} at {redacted(api_url(config))}", flush=True)
    return found


ENGINES = ("nemotron", "parakeet", "whisper-base", "whisper-small", "api", "api-vocab")
# The api engines upload the recordings: only when named in --engines.
DEFAULT_ENGINES = "nemotron,parakeet,whisper-base,whisper-small"


def engine_names(value: str) -> list[str]:
    """The --engines list, checked; stops on an unknown or empty name."""
    names = [n.strip() for n in value.split(",")]
    unknown = [n for n in names if n not in ENGINES]
    if unknown or not names:
        raise SystemExit(
            f"unknown engine {', '.join(unknown) or '(none)'}; use {', '.join(ENGINES)}"
        )
    return names


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """16 kHz mono audio as float32 in [-1, 1]; stops on anything else."""
    from scipy.io import wavfile

    rate, data = wavfile.read(path)
    if rate != SAMPLE_RATE or data.ndim != 1:
        raise SystemExit(
            f"{path}: need 16 kHz mono, got {rate} Hz with shape {data.shape}"
        )
    if data.dtype == np.int16:
        return data.astype(np.float32) / 32768.0, rate
    if data.dtype.kind == "f":
        return data.astype(np.float32), rate
    raise SystemExit(f"{path}: need 16-bit PCM or float samples, got {data.dtype}")


def score(rows: list[dict], key: str) -> dict:
    """Totals for a list of result rows: WER, terms right, real-time factor."""
    edits = sum(r[f"edits{key}"] for r in rows)
    ref_words = sum(r["ref_words"] for r in rows)
    terms = sum(r["terms"] for r in rows)
    right = sum(r[f"terms_right{key}"] for r in rows)
    return {
        "wer": edits / ref_words if ref_words else 0.0,
        "terms": f"{right}/{terms}",
        "rtf": sum(r["seconds"] for r in rows)
        / max(sum(r["audio_s"] for r in rows), 1e-9),
    }


def evaluate(directory: Path, names: list[str]):
    from scipy.io import wavfile

    replacer = load_replacer()
    recordings = sorted(directory.glob("*.wav"))
    if not recordings:
        raise SystemExit(f"no recordings in {directory}")
    rows: list[dict] = []
    try:
        run_engines(engines(names), recordings, replacer, rows)
    except BaseException:
        # An API failing halfway, Ctrl+C or any error: keep the rows already paid for.
        # Beside results.csv, which keeps the last complete run.
        if rows:
            partial = write_results(directory / "results.partial.csv", rows)
            print(
                f"stopped; the {len(rows)} results so far are in {partial}",
                file=sys.stderr,
            )
        raise
    write_results(directory / "results.csv", rows)
    # results.partial.csv of an older stopped run stays: it may hold paid API
    # rows this run, with other engines, doesn't repeat.
    print(
        f"\n{'engine':14} {'lang':4} {'WER':>6} {'WER+repl':>9} {'terms':>7} {'terms+repl':>11} {'RTF':>5}"
    )
    for name in dict.fromkeys(r["engine"] for r in rows):
        for lang in sorted({r["lang"] for r in rows}):
            sel = [r for r in rows if r["engine"] == name and r["lang"] == lang]
            plain, repl = score(sel, ""), score(sel, "_replaced")
            print(
                f"{name:14} {lang:4} {plain['wer']:6.1%} {repl['wer']:9.1%} "
                f"{plain['terms']:>7} {repl['terms']:>11} {plain['rtf']:5.2f}"
            )
    print(f"\nhypotheses: {directory / 'results.csv'}")


def write_results(path: Path, rows: list[dict]) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def run_engines(found: dict, recordings: list[Path], replacer, rows: list[dict]):
    """Every recording through every engine; each result is appended to `rows`."""
    for name, transcribe in found.items():
        # Warm up once, so the first recording does not carry the start-up cost.
        transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), "en")
        for wav in recordings:
            meta = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
            audio, rate = read_wav(wav)
            started = time.monotonic()
            hyp = transcribe(audio, meta["lang"])
            seconds = time.monotonic() - started
            row = {
                "id": wav.stem,
                "lang": meta["lang"],
                "engine": name,
                "ref": meta["text"],
                "hyp": hyp,
                "hyp_replaced": replacer.apply(hyp),
                "seconds": seconds,
                "audio_s": len(audio) / rate,
                "ref_words": len(words(meta["text"])),
                "terms": len(meta["terms"]),
            }
            for key, text in (("", hyp), ("_replaced", row["hyp_replaced"])):
                w = words(text)
                row[f"edits{key}"] = edit_distance(words(meta["text"]), w)
                row[f"terms_right{key}"] = sum(term_found(t, w) for t in meta["terms"])
            rows.append(row)
            print(f"  {name:14} {wav.stem} {hyp}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", help="read the sentences aloud and save them")
    rec.add_argument("directory", type=Path)
    ev = sub.add_parser("evaluate", help="score every engine on the recordings")
    ev.add_argument("directory", type=Path)
    ev.add_argument("--engines", default=DEFAULT_ENGINES)
    args = parser.parse_args()
    if args.command == "record":
        record(args.directory.expanduser())
    else:
        evaluate(args.directory.expanduser(), engine_names(args.engines))


if __name__ == "__main__":
    main()
