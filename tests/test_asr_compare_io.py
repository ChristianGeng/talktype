"""bench/asr_compare.py around the scoring (#47): engines, WAVs, record, evaluate.

No models or microphone: engines and recording are replaced by fakes.
"""

import csv
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "asr_compare", ROOT / "bench" / "asr_compare.py"
)
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)


def test_engine_names_are_checked():
    assert ac.engine_names(" nemotron, parakeet ") == ["nemotron", "parakeet"]
    for bad in ("nemotron,parakeat", ""):
        with pytest.raises(SystemExit, match="unknown engine"):
            ac.engine_names(bad)


def test_read_wav_takes_16_bit_and_float_and_rejects_other_rates(tmp_path):
    wavfile.write(tmp_path / "a.wav", 16000, np.full(160, 16384, np.int16))
    audio, rate = ac.read_wav(tmp_path / "a.wav")
    assert rate == 16000 and audio[0] == pytest.approx(0.5)
    wavfile.write(tmp_path / "b.wav", 16000, np.full(160, 0.25, np.float32))
    assert ac.read_wav(tmp_path / "b.wav")[0][0] == pytest.approx(0.25)
    wavfile.write(tmp_path / "c.wav", 44100, np.zeros(441, np.int16))
    with pytest.raises(SystemExit, match="16 kHz"):
        ac.read_wav(tmp_path / "c.wav")


def test_a_take_without_its_reference_is_recorded_again(tmp_path, monkeypatch):
    (tmp_path / "01.wav").write_bytes(b"interrupted")  # no 01.json
    answers = iter(["", "q"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(ac, "record_one", lambda: np.zeros(1600, np.float32))
    ac.record(tmp_path)
    assert (tmp_path / "01.json").exists()
    assert (tmp_path / "01.wav").read_bytes() != b"interrupted"


def test_record_resumes_instead_of_overwriting(tmp_path, monkeypatch):
    (tmp_path / "01.wav").write_bytes(b"keep")
    (tmp_path / "01.json").write_text("{}")
    answers = iter(["", "q"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(ac, "record_one", lambda: np.zeros(1600, np.float32))
    ac.record(tmp_path)
    assert (tmp_path / "01.wav").read_bytes() == b"keep"
    assert (tmp_path / "02.wav").exists() and (tmp_path / "02.json").exists()
    assert not (tmp_path / "03.wav").exists()


def test_evaluate_scores_and_writes_the_csv(tmp_path, monkeypatch, capsys):
    wavfile.write(tmp_path / "01.wav", 16000, np.zeros(16000, np.int16))
    (tmp_path / "01.json").write_text(
        json.dumps({"lang": "en", "text": "The onnx model loads.", "terms": ["onnx"]})
    )
    monkeypatch.setattr(
        ac,
        "engines",
        lambda names: {"fake": lambda audio, lang: "the onyx model loads"},
    )
    monkeypatch.setattr(
        ac,
        "load_replacer",
        lambda: ac.replacements.Replacer(ac.replacements.parse({"onyx": "onnx"})),
    )
    ac.evaluate(tmp_path, ["nemotron"])
    with open(tmp_path / "results.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["hyp_replaced"] == "the onnx model loads"
    assert (rows[0]["edits"], rows[0]["edits_replaced"]) == ("1", "0")
    out = capsys.readouterr().out
    assert "fake" in out and "25.0%" in out and "0.0%" in out and "1/1" in out


def two_recordings(tmp_path):
    for stem in ("01", "02"):
        wavfile.write(tmp_path / f"{stem}.wav", 16000, np.full(16000, 100, np.int16))
        (tmp_path / f"{stem}.json").write_text(
            json.dumps({"lang": "en", "text": "hello", "terms": []})
        )


@pytest.mark.parametrize(
    "stop",
    [SystemExit("API answered HTTP 500"), KeyboardInterrupt(), ValueError("bad WAV")],
)
def test_evaluate_keeps_the_results_when_an_engine_stops_halfway(
    tmp_path, monkeypatch, stop
):
    # #99: an API failing, or Ctrl+C, on a later recording must not lose the paid ones.
    two_recordings(tmp_path)
    calls = []

    def flaky(audio, lang):
        calls.append(lang)
        if len(calls) == 3:  # warm-up, 01, then 02 fails
            raise stop
        return "hello"

    monkeypatch.setattr(ac, "engines", lambda names: {"api": flaky})
    monkeypatch.setattr(ac, "load_replacer", lambda: ac.replacements.Replacer({}))
    (tmp_path / "results.csv").write_text("the last complete run\n")
    with pytest.raises(type(stop)):
        ac.evaluate(tmp_path, ["api"])
    with open(tmp_path / "results.partial.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["id"] for r in rows] == ["01"]
    # the complete run stays
    assert (tmp_path / "results.csv").read_text() == "the last complete run\n"


def test_a_complete_run_keeps_an_older_partial_one(tmp_path, monkeypatch):
    # The stopped run may hold paid api rows; a later whisper-only run doesn't repeat them.
    two_recordings(tmp_path)
    (tmp_path / "results.partial.csv").write_text("an older stopped api run\n")
    monkeypatch.setattr(
        ac, "engines", lambda names: {"whisper-base": lambda audio, lang: "hello"}
    )
    monkeypatch.setattr(ac, "load_replacer", lambda: ac.replacements.Replacer({}))
    ac.evaluate(tmp_path, ["whisper-base"])
    assert (tmp_path / "results.csv").exists()
    assert (
        tmp_path / "results.partial.csv"
    ).read_text() == "an older stopped api run\n"


def test_the_api_engine_clips_before_it_converts(monkeypatch):
    import io

    import requests

    sent = []

    class Answer:
        status_code = 200

        def json(self):
            return {"text": "ok"}

    def post(url, files, **kwargs):
        sent.append(wavfile.read(io.BytesIO(files["file"][1].getvalue()))[1])
        return Answer()

    monkeypatch.setattr(requests, "post", post)
    config = {
        "transcription": {"api_url": "https://api.openai.com/v1/audio/transcriptions"}
    }
    ac.api_engine(config, vocab=False)(np.array([1.5, -1.5, 0.5], np.float32), "en")
    assert list(sent[0]) == [32767, -32767, 16383]


def test_a_broken_config_stops_the_bench_cleanly(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("transcription: [unclosed\n")
    for load in (ac.load_config, ac.load_replacer):  # evaluate reads both
        with pytest.raises(SystemExit, match="config.yaml"):
            load(config)
    config.write_bytes(b"text: {vocabulary: [caf\xe9]}\n")  # Latin-1, not UTF-8
    with pytest.raises(SystemExit, match="config.yaml"):
        ac.load_config(config)
    config.write_text("- a list\n")
    for load in (ac.load_config, ac.load_replacer):
        with pytest.raises(SystemExit, match="mapping"):
            load(config)
    for section in ("transcription", "text"):
        config.write_text(f"{section}: foo\n")
        with pytest.raises(SystemExit, match=f"{section} must be a mapping"):
            ac.load_config(config)


def test_broken_replacements_stop_the_bench_cleanly(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("replacements: foo\n")
    with pytest.raises(SystemExit, match="replacements"):
        ac.load_replacer(config)


def test_an_unparseable_api_url_stops_cleanly():
    with pytest.raises(SystemExit, match="not a valid URL"):
        ac.api_url(
            {"transcription": {"api_url": "http://[::1/v1/audio/transcriptions"}}
        )


def test_the_replacements_come_with_the_profile_on_top(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text("replacements: {}\n")
    profile = tmp_path / "work.yaml"
    profile.write_text("replacements:\n  onyx: onnx\n")
    monkeypatch.setenv("TALKTYPE_PROFILE", str(profile))
    assert ac.load_replacer(config).apply("the onyx model") == "the onnx model"


def test_api_and_api_vocab_read_the_key_once(tmp_path, monkeypatch, capsys):
    from talktype import apikey

    config = tmp_path / "config.yaml"
    config.write_text(
        "transcription:\n"
        "  api_url: https://api.openai.com/v1/audio/transcriptions\n"
        "  api_key_command: fake-store show key\n"
        "text:\n"
        "  vocabulary: [ONNX]\n"
    )
    monkeypatch.setattr(ac, "CONFIG", config)
    runs = []
    monkeypatch.setattr(apikey.ApiKey, "_run", lambda self: runs.append(1) or "k")
    found = ac.engines(["api", "api-vocab"])
    assert set(found) == {"api", "api-vocab"} and len(runs) == 1
    # and say where the recordings will go, before any is sent
    assert (
        "api engines: whisper-1 at https://api.openai.com/v1/audio/transcriptions"
        in capsys.readouterr().out
    )
