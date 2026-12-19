"""`talktype --file PATH` transcribes an audio file and exits (#263).

It runs beside the service: no hotkeys, no display, no PortAudio, no
instance lock, so none of this imports talktype.app.
"""

import io
import json
import os
import subprocess
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pytest
import yaml

from talktype import cli, usage
from talktype import transcribe_file as tf

ROOT = Path(__file__).resolve().parent.parent


def write_wav(path: Path, seconds: float = 1.0, rate: int = 16000, channels: int = 1):
    n = int(rate * seconds)
    samples = (np.sin(np.arange(n) / 20) * 8000).astype(np.int16)
    if channels == 2:
        samples = np.repeat(samples, 2)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return path


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A config directory of the test; returns a writer for config.yaml."""
    directory = tmp_path / "cfg"
    directory.mkdir()
    monkeypatch.setattr(usage, "config_dir", lambda: directory)

    def write(config: dict):
        (directory / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")

    return write


class FakeWhisper:
    def __init__(self, text="hello world"):
        self.text = text
        self.calls = []

    class hf_tokenizer:  # one token per character is enough for the budget
        @staticmethod
        def encode(text, add_special_tokens=False):
            return type("Encoded", (), {"ids": list(text)})()

    def transcribe(self, audio, **kwargs):
        self.calls.append((audio, kwargs))
        seg = type("Segment", (), {"text": f" {self.text}"})()
        return [seg], None


@pytest.fixture
def whisper(monkeypatch):
    fake = FakeWhisper()
    monkeypatch.setattr(tf, "load_whisper", lambda settings: fake)
    return fake


def run(argv, capsys):
    code = tf.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_prints_the_text_of_a_wav_with_the_final_engine(tmp_path, home, whisper, capsys):
    home({"transcription": {"language": "en"}})
    wav = write_wav(tmp_path / "a.wav", seconds=2)
    code, out, err = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "hello world\n")
    audio, kwargs = whisper.calls[0]
    assert audio.dtype == np.float32 and len(audio) == 32000
    assert kwargs["language"] == "en"


def test_stereo_44k_is_converted_to_16k_mono(tmp_path, home, whisper, capsys):
    home({})
    wav = write_wav(tmp_path / "s.wav", seconds=1, rate=44100, channels=2)
    code, _, _ = run(["--file", str(wav)], capsys)
    assert code == 0
    assert len(whisper.calls[0][0]) == 16000


def test_output_writes_the_file_and_prints_nothing(tmp_path, home, whisper, capsys):
    home({})
    wav = write_wav(tmp_path / "a.wav")
    target = tmp_path / "out.txt"
    code, out, _ = run(["--file", str(wav), "--output", str(target)], capsys)
    assert (code, out) == (0, "")
    assert target.read_text(encoding="utf-8") == "hello world\n"


def test_replacements_vocabulary_and_numbers_apply(tmp_path, home, monkeypatch, capsys):
    home({
        "transcription": {"language": "en"},
        "replacements": {"hello": "goodbye"},
        "text": {"vocabulary": ["TalkType"]},
    })
    fake = FakeWhisper("hello ninety nine talktype")
    monkeypatch.setattr(tf, "load_whisper", lambda settings: fake)
    wav = write_wav(tmp_path / "a.wav")
    code, out, _ = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "goodbye 99 TalkType\n")
    assert "TalkType" in fake.calls[0][1]["hotwords"]


def test_the_prompt_goes_to_whisper(tmp_path, home, whisper, capsys):
    home({"text": {"prompt": "A talk about Emacs."}})
    wav = write_wav(tmp_path / "a.wav")
    run(["--file", str(wav)], capsys)
    assert whisper.calls[0][1]["initial_prompt"] == "A talk about Emacs."


def test_language_flag_overrides_the_config(tmp_path, home, whisper, capsys):
    home({"transcription": {"language": "en"}})
    wav = write_wav(tmp_path / "a.wav")
    run(["--file", str(wav), "--language", "de"], capsys)
    assert whisper.calls[0][1]["language"] == "de"


def test_a_missing_file_is_an_error(tmp_path, home, whisper, capsys):
    home({})
    code, out, err = run(["--file", str(tmp_path / "nope.wav")], capsys)
    assert code == 1 and out == ""
    assert "nope.wav" in err and "can't be read" in err
    assert whisper.calls == []


def test_an_unreadable_file_is_an_error(tmp_path, home, whisper, capsys):
    home({})
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"this is not audio" * 100)
    code, out, err = run(["--file", str(junk)], capsys)
    assert code == 1 and out == ""
    assert "junk.mp3" in err and "can't be read" in err


def test_a_config_error_is_an_error(tmp_path, home, whisper, capsys):
    (tmp_path / "cfg" / "config.yaml").write_text("- not a mapping\n")
    wav = write_wav(tmp_path / "a.wav")
    code, _, err = run(["--file", str(wav)], capsys)
    assert code == 1 and "Config error" in err


def test_the_usage_is_recorded_as_kind_file(tmp_path, home, whisper, usage_file_of_the_test, capsys):
    home({"transcription": {"language": "en"}})
    wav = write_wav(tmp_path / "a.wav", seconds=3)
    run(["--file", str(wav)], capsys)
    [line] = usage_file_of_the_test.read_text().splitlines()
    record = json.loads(line)
    assert record["kind"] == "file" and record["engine"] == "whisper"
    assert record["seconds"] == 3.0 and record["language"] == "en"
    assert "hello" not in line and "a.wav" not in line  # no text, no name


def test_a_usage_failure_does_not_lose_the_text(tmp_path, home, whisper, monkeypatch, capsys):
    home({})
    monkeypatch.setattr(usage, "append", lambda entry: (_ for _ in ()).throw(OSError("full")))
    wav = write_wav(tmp_path / "a.wav")
    code, out, err = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "hello world\n")
    assert "usage not recorded" in err


def test_a_stream_engine_is_never_used(tmp_path, home, whisper, capsys):
    home({"transcription": {"streaming": True, "stream_engine": "deepgram-realtime"}})
    wav = write_wav(tmp_path / "a.wav")
    code, out, _ = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "hello world\n")


# --- the API ---


class Posted:
    def __init__(self, text="from the api", status=200):
        self.calls = []
        self.text = text
        self.status = status

    def __call__(self, url, **kwargs):
        files = kwargs.get("files")
        data = kwargs.get("data")
        body = None
        if files:
            name, content, _ = next(iter(files.values()))
            body = content.read() if hasattr(content, "read") else content
        elif isinstance(data, bytes):
            body = data
        self.calls.append({"url": url, "body": body, **kwargs})
        resp = type("Resp", (), {})()
        resp.status_code = self.status
        resp.text = json.dumps({"text": self.text})
        resp.json = lambda: {"text": self.text}
        return resp


@pytest.fixture
def posted(monkeypatch):
    fake = Posted()
    monkeypatch.setattr(tf.requests, "post", fake)
    return fake


def test_the_api_gets_the_file_as_a_wav(tmp_path, home, posted, usage_file_of_the_test, capsys):
    home({"transcription": {"mode": "api", "api_url": "http://localhost:8002/transcribe",
                            "language": "en"}})
    wav = write_wav(tmp_path / "a.wav", seconds=2, rate=44100, channels=2)
    code, out, _ = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "from the api\n")
    [call] = posted.calls
    assert call["url"] == "http://localhost:8002/transcribe"
    assert call["data"]["language"] == "en"
    with wave.open(io.BytesIO(call["body"])) as w:
        assert (w.getframerate(), w.getnchannels()) == (16000, 1)
        assert w.getnframes() == 32000
    record = json.loads(usage_file_of_the_test.read_text().splitlines()[0])
    assert record["kind"] == "file" and record["engine"] == "server-api"


def test_final_engine_api_uses_the_api_url(tmp_path, home, posted, capsys):
    home({"transcription": {"final_engine": "api", "api_url": "http://localhost:8002/transcribe",
                            "streaming": True, "stream_engine": "nemotron"}})
    wav = write_wav(tmp_path / "a.wav")
    code, out, _ = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "from the api\n")


def test_api_flag_overrides(tmp_path, home, posted, capsys):
    home({})
    wav = write_wav(tmp_path / "a.wav")
    code, _, _ = run(["--file", str(wav), "--api", "http://localhost:9/t"], capsys)
    assert code == 0 and posted.calls[0]["url"] == "http://localhost:9/t"


def test_the_api_key_is_sent_and_never_printed(tmp_path, home, posted, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sk-secret-123")
    home({"transcription": {"mode": "api", "api_url": "https://api.openai.com/v1/audio/transcriptions",
                            "api_key_env": "FILE_KEY"}})
    wav = write_wav(tmp_path / "a.wav")
    code, out, err = run(["--file", str(wav)], capsys)
    assert code == 0
    [call] = posted.calls
    assert call["auth"] is not None
    assert "sk-secret-123" not in out + err
    assert call["data"]["model"]


def test_an_api_error_names_the_status_not_the_key(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sk-secret-123")
    monkeypatch.setattr(tf.requests, "post", Posted(status=401))
    home({"transcription": {"mode": "api", "api_url": "https://api.openai.com/v1/audio/transcriptions",
                            "api_key_env": "FILE_KEY"}})
    wav = write_wav(tmp_path / "a.wav")
    code, out, err = run(["--file", str(wav)], capsys)
    assert code == 1 and "401" in err and "sk-secret-123" not in out + err


def test_a_file_over_the_apis_limit_is_refused_not_truncated(
    tmp_path, home, posted, monkeypatch, capsys
):
    monkeypatch.setattr(tf, "API_MAX_BYTES", {"openai-api": 1000})
    home({"transcription": {"mode": "api", "api_url": "https://api.openai.com/v1/audio/transcriptions"}})
    wav = write_wav(tmp_path / "a.wav", seconds=1)
    code, out, err = run(["--file", str(wav)], capsys)
    assert code == 1 and out == "" and posted.calls == []
    assert "at most" in err and "openai-api" in err


def test_deepgram_posts_the_wav_as_the_body(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "dg-key")
    fake = Posted()

    def post(url, **kwargs):
        resp = fake(url, **kwargs)
        resp.text = json.dumps({"results": {"channels": [{"alternatives": [{"transcript": "dg text"}]}]}})
        return resp

    monkeypatch.setattr(tf.requests, "post", post)
    home({"transcription": {"mode": "api", "api_url": "https://api.deepgram.com/v1/listen",
                            "api_key_env": "FILE_KEY"}})
    wav = write_wav(tmp_path / "a.wav")
    code, out, _ = run(["--file", str(wav)], capsys)
    assert (code, out) == (0, "dg text\n")
    assert fake.calls[0]["body"][:4] == b"RIFF"


# --- reading audio ---


def test_decode_reads_wav_without_av(tmp_path):
    audio = tf.decode(write_wav(tmp_path / "a.wav", seconds=0.5))
    assert audio.dtype == np.float32 and len(audio) == 8000
    assert float(np.abs(audio).max()) <= 1.0


def test_decode_with_av_reads_other_formats(tmp_path):
    av = pytest.importorskip("av")
    path = tmp_path / "a.flac"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("flac", rate=16000)
        stream.layout = "mono"
        samples = (np.sin(np.arange(16000) / 20) * 8000).astype(np.int16).reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
        frame.sample_rate = 16000
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    audio = tf.decode(path)
    assert abs(len(audio) - 16000) < 1600


# --- no desktop ---


def test_cli_picks_the_file_mode_only_for_file():
    assert cli.wants_file(["--file", "a.wav"])
    assert cli.wants_file(["--file=a.wav", "--output", "x"])
    assert not cli.wants_file(["--model", "base"])
    assert not cli.wants_file(["--hotkey", "f8", "--", "--file"])
    assert not cli.wants_file([])


class Answer(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.dumps({"text": "via the server"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_the_command_loads_no_desktop_modules(tmp_path):
    """talktype --file on a machine without a display: no pynput, no
    sounddevice, no instance lock, and the real HTTP request."""
    server = HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        home = tmp_path / "home"
        (home / ".config" / "talktype").mkdir(parents=True)
        (home / ".config" / "talktype" / "config.yaml").write_text(yaml.safe_dump({
            "transcription": {"mode": "api",
                              "api_url": f"http://127.0.0.1:{server.server_port}/transcribe"},
        }))
        wav = write_wav(tmp_path / "a.wav")
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env.update(HOME=str(home), TALKTYPE_PROFILE="none", XDG_RUNTIME_DIR=str(tmp_path))
        code = (
            "import sys\n"
            "from talktype import cli\n"
            f"status = cli.main(['--file', {str(wav)!r}])\n"
            "desktop = ('pynput', 'sounddevice', 'Xlib', 'pyautogui', 'talktype.app')\n"
            "bad = sorted(d for d in desktop for m in sys.modules if m == d or m.startswith(d + '.'))\n"
            "print('LOADED', bad, file=sys.stderr)\n"
            "sys.exit(status)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], env=env, capture_output=True, text=True,
            cwd=ROOT, timeout=60,
        )
    finally:
        server.shutdown()
    assert done.returncode == 0, done.stderr
    assert done.stdout == "via the server\n"
    assert "LOADED []" in done.stderr
    assert not list(tmp_path.glob("**/*.lock"))  # no instance lock
