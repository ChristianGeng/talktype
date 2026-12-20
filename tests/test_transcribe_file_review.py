"""Findings of the review of `talktype --file` (#265): the output is never
the input, Speechmatics jobs are deleted, a long WAV is read in bounded
chunks and band-limited, `--api` drops the config's keys, and the file
options never start a dictation."""

import json
import os
import sys
import wave

import numpy as np
import pytest

from talktype import cli
from talktype import transcribe_file as tf

# The fixtures of the main test module.
from test_transcribe_file import home, posted, run, whisper, write_wav  # noqa: F401


def test_output_may_not_be_the_input_file(tmp_path, home, whisper, capsys):
    home({})
    wav = write_wav(tmp_path / "a.wav")
    before = wav.read_bytes()
    alias = tmp_path / "alias.wav"
    alias.symlink_to(wav)
    hard = tmp_path / "hard.wav"
    os.link(wav, hard)
    for target in (wav, tmp_path / "." / "a.wav", alias, hard):
        code, out, err = run(["--file", str(wav), "--output", str(target)], capsys)
        assert code == 1 and "same file" in err
        assert wav.read_bytes() == before
    assert whisper.calls == []


class SpeechmaticsFake:
    def __init__(self, monkeypatch, body, delete_fails=False):
        self.deleted = []
        self.delete_fails = delete_fails

        def post(url, **kwargs):
            resp = type("Resp", (), {})()
            resp.status_code = 200
            resp.text = json.dumps(body)
            return resp

        def delete(url, **kwargs):
            self.deleted.append((url, kwargs))
            if self.delete_fails:
                raise tf.requests.ConnectionError("down")

        monkeypatch.setattr(tf.requests, "post", post)
        monkeypatch.setattr(tf.requests, "delete", delete)


SPEECHMATICS = {"transcription": {"mode": "api", "api_url": "https://asr.api.speechmatics.com/v2",
                                  "api_key_env": "FILE_KEY"}}


def test_speechmatics_job_is_deleted_after_the_text(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sm-key")
    fake = SpeechmaticsFake(monkeypatch, {"id": "job1"})
    monkeypatch.setattr(tf.speechmatics, "batch_text", lambda body: ("done", "sm text"))
    home(SPEECHMATICS)
    code, out, _ = run(["--file", str(write_wav(tmp_path / "a.wav"))], capsys)
    assert (code, out) == (0, "sm text\n")
    [(url, kwargs)] = fake.deleted
    assert url.endswith("/job1") and kwargs["allow_redirects"] is False and kwargs["timeout"]


def test_speechmatics_job_is_deleted_when_rejected(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sm-key")
    fake = SpeechmaticsFake(monkeypatch, {"id": "job2"})

    def rejected(body):
        raise ValueError("job rejected")

    monkeypatch.setattr(tf.speechmatics, "batch_text", rejected)
    home(SPEECHMATICS)
    code, _, _ = run(["--file", str(write_wav(tmp_path / "a.wav"))], capsys)
    assert code == 1 and fake.deleted[0][0].endswith("/job2")


def test_a_failed_job_delete_keeps_the_text(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sm-key")
    fake = SpeechmaticsFake(monkeypatch, {"id": "job3"}, delete_fails=True)
    monkeypatch.setattr(tf.speechmatics, "batch_text", lambda body: ("done", "kept"))
    home(SPEECHMATICS)
    code, out, _ = run(["--file", str(write_wav(tmp_path / "a.wav"))], capsys)
    assert (code, out) == (0, "kept\n") and fake.deleted


def test_a_long_wav_over_the_limit_is_refused_before_decoding(tmp_path, home, posted, monkeypatch, capsys):
    monkeypatch.setattr(tf, "API_MAX_BYTES", {"openai-api": 1000})
    monkeypatch.setattr(tf, "decode", lambda path: pytest.fail("decoded"))
    home({"transcription": {"mode": "api", "api_url": "https://api.openai.com/v1/audio/transcriptions"}})
    wav = write_wav(tmp_path / "a.wav", seconds=1, rate=48000, channels=2)
    code, _, err = run(["--file", str(wav)], capsys)
    assert code == 1 and "at most" in err and posted.calls == []


def write_tone(path, freq, rate, seconds):
    t = np.arange(int(rate * seconds)) / rate
    samples = (np.sin(2 * np.pi * freq * t) * 16000).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return path, samples


def test_wav_read_in_chunks_matches_the_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(tf, "CHUNK_FRAMES", 44100)
    path, samples = write_tone(tmp_path / "t.wav", 440, 44100, 7)
    from scipy.signal import resample_poly

    whole = resample_poly(samples.astype(np.float32) / 32768, 160, 441)
    audio = tf.decode(path)
    assert abs(len(audio) - len(whole)) <= 1
    n = min(len(audio), len(whole))
    assert float(np.abs(audio[:n] - whole[:n]).max()) < 0.01


def test_wav_chunks_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(tf, "CHUNK_FRAMES", 4410)
    seen = []
    real = wave.Wave_read.readframes
    monkeypatch.setattr(wave.Wave_read, "readframes", lambda self, n: seen.append(n) or real(self, n))
    tf.decode(write_wav(tmp_path / "a.wav", seconds=2, rate=44100))
    assert seen and max(seen) <= 4410 + 2 * (tf.CONTEXT_FRAMES + 441)  # context rounds up to whole 441s


def test_downsampling_removes_what_is_above_8khz(tmp_path):
    def level(freq):
        path, _ = write_tone(tmp_path / f"{freq}.wav", freq, 48000, 2)
        audio = tf.decode(path)
        assert abs(len(audio) - 32000) <= 1
        return float(np.abs(audio[4000:-4000]).max())

    assert level(12000) < 0.05  # aliased to 4 kHz before
    assert level(1000) > 0.4


def test_api_flag_drops_the_keys_of_the_config(tmp_path, home, posted, monkeypatch, capsys):
    monkeypatch.setenv("FILE_KEY", "sk-provider")
    home({"transcription": {"api_key_env": "FILE_KEY", "final_engine": "api",
                            "api_url": "https://api.example.com/v1/audio/transcriptions"}})
    wav = write_wav(tmp_path / "a.wav")
    code, _, _ = run(["--file", str(wav), "--api", "https://other.example.org/t"], capsys)
    assert code == 0 and posted.calls[0]["auth"] is None
    posted.calls.clear()
    monkeypatch.setenv("OTHER_KEY", "sk-other")
    code, _, _ = run(["--file", str(wav), "--api", "https://other.example.org/t",
                      "--api-key-env", "OTHER_KEY"], capsys)
    assert code == 0 and posted.calls[0]["auth"] is not None


def test_cli_routes_file_abbreviations():
    assert cli.wants_file(["--fil", "a.wav"])
    assert cli.wants_file(["--fil=a.wav"])
    assert not cli.wants_file(["--fi", "a.wav"])  # ambiguous in the parser too


def test_the_app_refuses_file_options_it_does_not_run(monkeypatch):
    import talktype.app as t

    for argv in (["talktype", "--output", "x.txt"], ["talktype", "--file", "a.wav"]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as e:
            t.parse_args()
        assert e.value.code == 2
