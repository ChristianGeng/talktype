"""Scoring of bench/asr_compare.py (#47); no models or audio needed."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "asr_compare", ROOT / "bench" / "asr_compare.py"
)
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)


def test_words_drop_case_and_punctuation_but_keep_inner_hyphens():
    assert ac.words("Open the onnx-asr file, then let's go!") == [
        "open",
        "the",
        "onnx-asr",
        "file",
        "then",
        "let's",
        "go",
    ]
    assert ac.words("Grüße aus Köln.") == ["grüße", "aus", "köln"]


def test_edit_distance_counts_substitutions_insertions_deletions():
    ref = "the onnx model loads".split()
    assert ac.edit_distance(ref, ref) == 0
    assert ac.edit_distance(ref, "the onyx model loads".split()) == 1
    assert ac.edit_distance(ref, "the model loads".split()) == 1
    assert ac.edit_distance(ref, "the onnx model loads fast".split()) == 1
    assert ac.edit_distance(ref, []) == 4


def test_term_found_needs_the_whole_term_in_order():
    hyp = ac.words("Claude Code runs in kitty")
    assert ac.term_found("Claude Code", hyp)
    assert ac.term_found("kitty", hyp)
    assert not ac.term_found("Code Claude", hyp)
    assert not ac.term_found("byobu", hyp)


def test_every_sentence_has_a_language_and_its_terms_in_the_text():
    sentences = ac.load_sentences()
    assert {s["lang"] for s in sentences} == {"en", "de"}
    for s in sentences:
        for term in s["terms"]:
            assert ac.term_found(term, ac.words(s["text"])), (term, s["text"])


def test_replacer_comes_from_the_config_or_is_empty(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("replacements:\n  onyx: onnx\n", encoding="utf-8")
    assert ac.load_replacer(config).apply("the onyx model") == "the onnx model"
    assert (
        ac.load_replacer(tmp_path / "missing.yaml").apply("the onyx model")
        == "the onyx model"
    )


def test_score_totals_wer_terms_and_real_time_factor():
    rows = [
        {
            "edits": 1,
            "edits_replaced": 0,
            "ref_words": 4,
            "terms": 1,
            "terms_right": 0,
            "terms_right_replaced": 1,
            "seconds": 1.0,
            "audio_s": 4.0,
        },
        {
            "edits": 0,
            "edits_replaced": 0,
            "ref_words": 6,
            "terms": 0,
            "terms_right": 0,
            "terms_right_replaced": 0,
            "seconds": 1.0,
            "audio_s": 6.0,
        },
    ]
    assert ac.score(rows, "") == {"wer": 0.1, "terms": "0/1", "rtf": 0.2}
    assert ac.score(rows, "_replaced") == {"wer": 0.0, "terms": "1/1", "rtf": 0.2}


API = {
    "transcription": {
        "api_url": "https://api.openai.com/v1/audio/transcriptions",
        "api_model": "gpt-4o-transcribe",
    },
    "text": {"vocabulary": ["ONNX", "LiveKit"]},
}


def test_the_api_engines_send_what_talktype_sends():
    # #96: the same request with and without the vocabulary.
    url, data = ac.api_request(API, "de", [])
    assert url == API["transcription"]["api_url"]
    assert data == {
        "model": "gpt-4o-transcribe",
        "language": "de",
        "response_format": "json",
    }
    _, data = ac.api_request(API, "en", ac.api_terms(API))
    assert data["prompt"] == "Glossary: ONNX, LiveKit."


def test_the_api_engines_need_an_openai_compatible_url():
    with pytest.raises(SystemExit, match="api_url"):
        ac.api_request(
            {"transcription": {"api_url": "http://localhost:8002/transcribe"}},
            "en",
            [],
        )


def test_a_rejected_url_is_shown_without_credentials():
    url = "http://user:pw@localhost:8002/transcribe?key=s"
    with pytest.raises(SystemExit) as stop:
        ac.api_url({"transcription": {"api_url": url}})
    assert "pw" not in str(stop.value) and "key=s" not in str(stop.value)
    assert "localhost:8002/transcribe" in str(stop.value)


def test_api_vocab_without_a_hint_stops_before_any_upload(tmp_path):
    for text in (
        {},
        {"vocabulary_files": [str(tmp_path / "missing.txt")]},
        {"vocabulary": ["x" * 1000]},
    ):
        config = {"transcription": API["transcription"], "text": text}
        with pytest.raises(SystemExit, match="no hint"):
            ac.api_terms(config)


def test_the_api_engine_reads_the_key_before_the_first_upload(monkeypatch):
    monkeypatch.delenv("TT_BENCH_MISSING_KEY", raising=False)
    config = {
        "transcription": {
            "api_url": API["transcription"]["api_url"],
            "api_key_env": "TT_BENCH_MISSING_KEY",
        }
    }
    with pytest.raises(SystemExit, match="API key"):
        ac.api_engine(config, vocab=False)


def test_the_bench_reads_the_profile_on_top_of_the_config(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("transcription:\n  mode: local\n  api_model: whisper-1\n")
    profile = tmp_path / "work.yaml"
    profile.write_text("transcription:\n  api_model: gpt-4o-transcribe\n")
    merged = ac.load_config(config, profile)
    assert merged["transcription"] == {
        "mode": "local",
        "api_model": "gpt-4o-transcribe",
    }
    missing = ac.load_config(config, tmp_path / "missing.yaml")
    assert missing["transcription"]["api_model"] == "whisper-1"
    assert ac.load_config(config, None)["transcription"]["api_model"] == "whisper-1"


def test_a_named_profile_that_does_not_exist_stops(tmp_path):
    # As in TalkType: a typo in TALKTYPE_PROFILE must not send to the base provider.
    config = tmp_path / "config.yaml"
    config.write_text("transcription:\n  api_model: whisper-1\n")
    with pytest.raises(SystemExit, match="does not exist"):
        ac.load_config(config, tmp_path / "mistarl.yaml", named=True)


def test_the_bench_picks_the_profile_as_talktype_does(monkeypatch, tmp_path):
    monkeypatch.delenv("TALKTYPE_PROFILE", raising=False)
    assert ac.profile_path() == (ac.PROFILE, False)
    monkeypatch.setenv("TALKTYPE_PROFILE", "none")
    assert ac.profile_path() == (None, True)
    monkeypatch.setenv("TALKTYPE_PROFILE", str(tmp_path / "mistral.yaml"))
    assert ac.profile_path() == (tmp_path / "mistral.yaml", True)


def test_the_api_engines_are_known_names_but_not_run_by_default():
    assert ac.engine_names("api,api-vocab") == ["api", "api-vocab"]
    assert not {"api", "api-vocab"} & set(ac.engine_names(ac.DEFAULT_ENGINES))


def test_the_api_engine_uploads_nothing_for_silence_and_hides_the_url(monkeypatch):
    import requests

    posts = []

    class Answer:
        status_code = 500

    def post(url, **kwargs):
        posts.append(kwargs["data"])
        return Answer()

    monkeypatch.setattr(requests, "post", post)
    config = {
        "transcription": {
            "api_url": "https://user:pw@api.openai.com/v1/audio/transcriptions?k=s"
        }
    }
    transcribe = ac.api_engine(config, vocab=False)
    assert transcribe(np.zeros(16000, dtype=np.float32), "en") == ""
    assert posts == []
    with pytest.raises(SystemExit) as stop:
        transcribe(np.full(16000, 0.1, dtype=np.float32), "en")
    assert "HTTP 500" in str(stop.value)
    assert "pw" not in str(stop.value) and "k=s" not in str(stop.value)
    assert len(posts) == 1


@pytest.mark.parametrize(
    "body, text",
    [({"text": " hello "}, "hello"), (None, "plain words"), (["a list"], '["a list"]')],
)
def test_the_api_engine_reads_json_or_plain_text_as_talktype_does(
    monkeypatch, body, text
):
    import requests

    class Answer:
        status_code = 200

        def json(self):
            if body is None:
                raise ValueError("not JSON")
            return body

        @property
        def text(self):
            return " plain words " if body is None else '["a list"]'

    monkeypatch.setattr(requests, "post", lambda url, **kwargs: Answer())
    transcribe = ac.api_engine({"transcription": API["transcription"]}, vocab=False)
    assert transcribe(np.full(16000, 0.1, dtype=np.float32), "en") == text
