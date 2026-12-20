"""Translate speech to English (#262): `transcription.translate`."""

import argparse
import io
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from talktype import capabilities, comparison, translate

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

OPENAI = "https://api.openai.com/v1/audio/transcriptions"
GROQ = "https://api.groq.com/openai/v1/audio/transcriptions"
SERVER = "http://localhost:8002/transcribe"


# -- capabilities and the pure module ---------------------------------------


def test_only_whisper_engines_translate():
    names = {name for name, e in capabilities.ENTRIES.items() if e.translates}
    assert names == {"whisper", "openai-api", "server-api"}


def test_the_openai_api_translates_with_whisper_1_only():
    entry = capabilities.ENTRIES["openai-api"]
    assert translate.can(entry, None)
    assert translate.can(entry, "whisper-1")
    assert not translate.can(entry, "gpt-4o-transcribe")


def test_problem_names_the_engines_that_can():
    message = translate.problem(capabilities.ENTRIES["parakeet"])
    assert "Parakeet" in message and "Whisper" in message and "whisper-1" in message
    assert translate.problem(capabilities.ENTRIES["whisper"]) is None
    other = translate.problem(capabilities.ENTRIES["openai-api"], "gpt-4o-transcribe")
    assert "gpt-4o-transcribe" in other


def test_translations_url():
    assert translate.translations_url(OPENAI) == "https://api.openai.com/v1/audio/translations"
    assert translate.translations_url(SERVER) == SERVER


def test_the_line():
    assert translate.line(capabilities.ENTRIES["whisper"]) == "Translate: to English (Whisper)"


def test_the_comparison_table_has_the_column():
    assert "`translate`" in comparison.COLUMNS
    rows = {r[0]: r[comparison.COLUMNS.index("`translate`")] for r in map(
        comparison.row, capabilities.ENTRIES.values())}
    assert rows["Whisper"] == "yes" and rows["Parakeet"] == "no"
    assert rows["Deepgram API"] == "no"


# -- the config -------------------------------------------------------------


def parse(monkeypatch, file_config, argv=()):
    monkeypatch.setattr(t, "load_config_file", lambda: file_config)
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    return t.parse_args()


def test_translate_is_off_by_default(monkeypatch):
    assert parse(monkeypatch, {}).translate is False


def test_translate_comes_from_the_config_and_the_flag(monkeypatch):
    assert parse(monkeypatch, {"transcription": {"translate": True}}).translate is True
    assert parse(monkeypatch, {}, ["--translate"]).translate is True
    assert parse(
        monkeypatch, {"transcription": {"translate": True}}, ["--no-translate"]
    ).translate is False


def test_translate_must_be_true_or_false(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"transcription": {"translate": "yes"}})
    assert "transcription.translate must be true or false" in capsys.readouterr().err


def started(monkeypatch, **kw):
    values = dict(
        translate=True, stream=False, api=None, api_url=None, api_model=None,
        final_engine="whisper", stream_engine="whisper", language=None,
    )
    values.update(kw)
    monkeypatch.setattr(t, "config", argparse.Namespace(**values), raising=False)
    return t.config


def test_streaming_is_off_with_translate(monkeypatch):
    config = started(monkeypatch, stream=True)
    assert t.translate_without_streaming() is True
    assert config.stream is False


def test_streaming_stays_without_translate(monkeypatch):
    config = started(monkeypatch, stream=True, translate=False)
    assert t.translate_without_streaming() is False
    assert config.stream is True


@pytest.mark.parametrize("engine", ["parakeet", "nemotron"])
def test_an_engine_that_cannot_translate_is_a_config_error(monkeypatch, engine):
    started(monkeypatch, final_engine=engine)
    assert "can't translate" in t.translate_problem()


def test_whisper_can(monkeypatch):
    started(monkeypatch)
    assert t.translate_problem() is None


def test_a_provider_that_cannot_is_a_config_error(monkeypatch):
    started(monkeypatch, final_engine="api", api_url="https://api.deepgram.com/v1/listen")
    assert "Deepgram" in t.translate_problem()
    started(monkeypatch, api="https://api.deepgram.com/v1/listen", final_engine="whisper")
    assert "Deepgram" in t.translate_problem()


def test_openai_with_another_model_is_a_config_error(monkeypatch):
    started(monkeypatch, final_engine="api", api_url=OPENAI, api_model="gpt-4o-transcribe")
    assert "gpt-4o-transcribe" in t.translate_problem()
    started(monkeypatch, final_engine="api", api_url=OPENAI, api_model="whisper-1")
    assert t.translate_problem() is None


def test_no_problem_without_translate(monkeypatch):
    started(monkeypatch, translate=False, final_engine="parakeet")
    assert t.translate_problem() is None


# -- faster-whisper ---------------------------------------------------------


class RecordingWhisper:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        words = [argparse.Namespace(word=" hello", start=0.0)]
        return [argparse.Namespace(text=" hello", words=words)], argparse.Namespace(
            language="de"
        )


def speech(seconds=1.0):
    return np.full(int(t.SAMPLE_RATE * seconds), 0.1, np.float32)


@pytest.fixture
def whisper(monkeypatch):
    model = RecordingWhisper()
    monkeypatch.setattr(t, "whisper_model", model)
    monkeypatch.setattr(t, "hotwords", None)
    monkeypatch.setattr(t, "history", None)
    return model


@pytest.mark.parametrize("on", [True, False])
def test_the_final_pass_translates_only_when_asked(whisper, monkeypatch, on):
    started(monkeypatch, translate=on, language="de")
    t.transcribe(speech())
    call = whisper.calls[-1]
    assert call.get("task") == ("translate" if on else None)
    assert call["language"] == "de"  # the spoken language, still a hint


def test_transcribing_locally_translates(whisper, monkeypatch):
    started(monkeypatch)
    t.transcribe_locally(speech(), "whisper")
    assert whisper.calls[-1]["task"] == "translate"


def test_the_retry_translates(whisper, monkeypatch):
    # The retry key goes through transcribe(): one place sets the task.
    source = Path(t.__file__).read_text(encoding="utf-8")
    assert source.count("**whisper_task()") >= 3


def test_nemotron_does_not_take_over_a_translation(whisper, monkeypatch):
    started(monkeypatch)
    t.transcribe_locally(speech(), "nemotron")  # Whisper answers, not Nemotron
    assert whisper.calls[-1]["task"] == "translate"


# -- the API ----------------------------------------------------------------


class Response:
    status_code = 200
    answer = {"text": "hello", "task": "translate"}  # the bundled server says what it ran

    def json(self):
        return self.answer


@pytest.fixture
def posted(monkeypatch):
    sent = {}

    def post(url, files, data, timeout, auth=None):
        sent.update(url=url, data=data)
        return Response()

    monkeypatch.setattr(t.requests, "post", post)
    monkeypatch.setattr(t, "api_key", t.apikey.ApiKey(None, None))
    return sent


def test_openai_gets_the_translations_endpoint(posted, monkeypatch):
    started(monkeypatch, final_engine="api", api_url=OPENAI, language="de")
    assert t.transcribe_api(io.BytesIO(b"RIFF")) == "hello"
    assert posted["url"] == "https://api.openai.com/v1/audio/translations"
    assert posted["data"]["model"] == "whisper-1"
    assert "language" not in posted["data"]  # the endpoint takes none


def test_openai_without_translate_keeps_the_transcriptions_endpoint(posted, monkeypatch):
    started(monkeypatch, translate=False, final_engine="api", api_url=OPENAI, language="de")
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert posted["url"] == OPENAI
    assert posted["data"]["language"] == "de"


def test_the_whisper_server_gets_the_task(posted, monkeypatch):
    started(monkeypatch, final_engine="api", api_url=SERVER, language="de")
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert posted["url"] == SERVER
    assert posted["data"]["task"] == "translate"
    assert posted["data"]["language"] == "de"


def test_a_server_that_does_not_say_it_translated_is_an_error(posted, monkeypatch):
    # An older server ignores `task` and answers in the spoken language.
    started(monkeypatch, final_engine="api", api_url=SERVER)
    monkeypatch.setattr(Response, "answer", {"text": "hallo"})
    with pytest.raises(RuntimeError, match="did not translate"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


def test_a_plain_text_server_answer_is_an_error_with_translate(posted, monkeypatch):
    started(monkeypatch, final_engine="api", api_url=SERVER)

    class Plain(Response):
        def json(self):
            raise ValueError

        text = "hallo"

    monkeypatch.setattr(t.requests, "post", lambda *a, **k: Plain())
    with pytest.raises(RuntimeError, match="did not translate"):
        t.transcribe_api(io.BytesIO(b"RIFF"))


def test_the_server_answer_is_not_checked_without_translate(posted, monkeypatch):
    started(monkeypatch, translate=False, final_engine="api", api_url=SERVER)
    monkeypatch.setattr(Response, "answer", {"text": "hallo"})
    assert t.transcribe_api(io.BytesIO(b"RIFF")) == "hallo"


def test_the_server_says_which_task_it_ran():
    source = (Path(t.__file__).parent / "whisper_server.py").read_text(encoding="utf-8")
    assert '"task": task,' in source


def test_the_server_gets_no_task_without_translate(posted, monkeypatch):
    started(monkeypatch, translate=False, final_engine="api", api_url=SERVER)
    t.transcribe_api(io.BytesIO(b"RIFF"))
    assert "task" not in posted["data"]


def test_the_whisper_server_passes_the_task_to_whisper():
    source = (Path(t.__file__).parent / "whisper_server.py").read_text(encoding="utf-8")
    assert "task: str = Form(None)" in source
    assert source.count("task=task") == 2  # with and without VAD


# -- numbers and replacements run on the English output ---------------------


def test_numbers_use_english_with_translate():
    assert t.numbers_language("de", True) == "en"
    assert t.numbers_language("de", False) == "de"
    assert t.numbers_language(None, True) == "en"


# -- a translation is not a hallucination (#262 review) ---------------------


def test_a_translated_thank_you_is_kept_for_loud_speech(monkeypatch):
    started(monkeypatch)  # "Vielen Dank" comes back as "Thank you."
    assert t.made_up("Thank you.", False, speech()) is False
    assert t.dropped("Thank you.", "whisper", speech()) is False


def test_a_thank_you_is_still_dropped_without_translate(monkeypatch):
    started(monkeypatch, translate=False)
    assert t.made_up("Thank you.", False, speech()) is True


def test_a_thank_you_on_quiet_audio_is_dropped_with_translate(monkeypatch):
    started(monkeypatch)
    quiet = np.full(t.SAMPLE_RATE, 0.001, np.float32)
    assert t.made_up("Thank you.", False, quiet) is True
    assert t.made_up("Thank you.", False) is True  # no audio: the old rule


def test_a_loud_bump_is_not_speech_evidence_with_translate(monkeypatch):
    """One microphone bump passes transcribe()'s peak gate, but speech holds
    loud audio for a while: the phrase list still applies to the bump."""
    started(monkeypatch)
    bump = np.zeros(t.SAMPLE_RATE * 2, np.float32)
    bump[8000:8800] = 0.5  # 50 ms
    assert t.has_speech(bump)
    assert t.made_up("Thank you.", False, bump) is True
    short_word = np.zeros(t.SAMPLE_RATE * 2, np.float32)
    short_word[8000:8000 + int(t.SAMPLE_RATE * 0.4)] = 0.1  # "Danke", 400 ms
    assert t.made_up("Thank you.", False, short_word) is False


def short_word(seconds=0.2, total=1.5):
    audio = np.zeros(int(t.SAMPLE_RATE * total), np.float32)
    start = int(t.SAMPLE_RATE * 0.6)
    audio[start:start + int(t.SAMPLE_RATE * seconds)] = 0.1
    return audio


class StopHistory:
    def __init__(self):
        self.added, self.cleared, self.saved = [], 0, 0

    def add(self, text, raw=None):
        self.added.append(text)

    def clear_pending_audio(self):
        self.cleared += 1

    def save_pending_audio(self, wav):
        self.saved += 1

    def get_last(self):
        return None


@pytest.fixture
def stop(monkeypatch):
    """transcribe_and_paste without a stream: what the final pass wrote."""
    history = StopHistory()
    pasted = []
    monkeypatch.setattr(t, "history", history)
    monkeypatch.setattr(t, "write_text", lambda text: pasted.append(text) or "paste")
    monkeypatch.setattr(t, "report_done", lambda *a, **k: None)
    monkeypatch.setattr(t, "record_prompt", lambda *a, **k: "")
    monkeypatch.setattr(t, "show_status", lambda *a, **k: None)
    monkeypatch.setattr(t, "beep_error", lambda *a, **k: None)
    monkeypatch.setattr(t, "set_terminal_title", lambda *a, **k: None)
    monkeypatch.setattr(t, "record_usage", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(t, "record_dictation", lambda *a, **k: None, raising=False)
    history.pasted = pasted
    return history


class Says:
    def __init__(self, text):
        self.text = text

    def transcribe(self, audio, **kw):
        words = [argparse.Namespace(word=" " + w, start=0.0) for w in self.text.split()]
        return [argparse.Namespace(text=" " + self.text, words=words)], argparse.Namespace(
            language="de"
        )


@pytest.mark.parametrize("text", ["Thank you.", "Thanks."])
def test_a_short_spoken_translation_is_written(stop, monkeypatch, text):
    """A quick "Danke" (200 ms of voice in a second and a half) comes back
    as "Thank you.": it is what was said, so it is written (#262 review)."""
    started(monkeypatch)
    monkeypatch.setattr(t, "whisper_model", Says(text))
    monkeypatch.setattr(t, "hotwords", None)
    audio = short_word()
    assert t.has_speech(audio)
    t.transcribe_and_paste(audio, None)
    assert [p.strip() for p in stop.pasted] == [text]


def test_a_rejected_translation_keeps_the_recording(stop, monkeypatch):
    """Nothing is written for a "Thank you." the filter judged made up, but
    the recording stays for the retry key: a false positive is recoverable."""
    started(monkeypatch)
    monkeypatch.setattr(t, "whisper_model", Says("Thank you."))
    monkeypatch.setattr(t, "hotwords", None)
    bump = np.zeros(t.SAMPLE_RATE * 2, np.float32)
    bump[8000:8800] = 0.5
    t.transcribe_and_paste(bump, None)
    assert stop.pasted == []
    assert stop.cleared == 0


def test_silence_without_translate_is_still_cleared(stop, monkeypatch):
    started(monkeypatch, translate=False)
    monkeypatch.setattr(t, "whisper_model", Says("Thank you."))
    monkeypatch.setattr(t, "hotwords", None)
    bump = np.zeros(t.SAMPLE_RATE * 2, np.float32)
    bump[8000:8800] = 0.5
    t.transcribe_and_paste(bump, None)
    assert stop.pasted == [] and stop.cleared == 1


def test_the_prompt_echo_is_dropped_with_translate(monkeypatch):
    started(monkeypatch)
    monkeypatch.setattr(t, "api_prompt", lambda: "alpha beta gamma delta")
    assert t.made_up("alpha beta gamma", False, speech()) is True


def test_every_made_up_check_gets_the_audio():
    source = Path(t.__file__).read_text(encoding="utf-8")
    assert "dropped(heard, local, audio)" in source
    assert "dropped(heard, answered, audio)" in source
    assert "dropped(text, local, audio)" in source
    assert "made_up(text, hosted, audio)" in source


# -- no local Whisper: the API translates (#262 review) ---------------------


def only(*present):
    return lambda extra: extra in present


def test_an_api_final_engine_translates_without_the_local_extra():
    from talktype import engines

    choice = engines.choose(
        False, "whisper", "api", installed=only("realtime"), api_url=SERVER, local_optional=True
    )
    assert choice.error is None and choice.final_engine == "api"


def test_the_local_extra_stays_required_without_the_exemption():
    from talktype import engines

    choice = engines.choose(False, "whisper", "api", installed=only("realtime"), api_url=SERVER)
    assert choice.error and "faster-whisper" in choice.error


def test_the_exemption_does_not_cover_a_final_engine_that_fell_back():
    from talktype import engines

    # No api_url: final_engine api falls back to whisper, which needs the extra.
    choice = engines.choose(
        False, "whisper", "api", installed=only("realtime"), api_url=None, local_optional=True
    )
    assert choice.error


def test_no_local_model_loads_for_an_api_translation_without_the_extra(monkeypatch):
    started(monkeypatch, stream=False, final_engine="api", api_url=SERVER)
    monkeypatch.setattr(t.engines, "installed", only("realtime"))
    assert t.needs_local_model() is False
    monkeypatch.setattr(t.engines, "installed", only("local"))
    assert t.needs_local_model() is True


# -- an unused stream provider does not block a translation (#262 review) ----


def provider_config(translate_on):
    transcription = {
        "provider": "openai", "final_engine": "api",
        "streaming": True, "stream_engine": "deepgram-realtime",
    }
    if translate_on:
        transcription["translate"] = True
    return {
        "providers": {"openai": {"api_url": OPENAI, "api_key_env": "K", "api_model": "whisper-1"}},
        "transcription": transcription,
    }


def parse_with_provider(monkeypatch, raw):
    monkeypatch.setenv("K", "x")
    monkeypatch.setattr(t, "load_config_file", lambda: t.with_providers(raw, None, False))
    monkeypatch.setattr(sys, "argv", ["talktype"])
    return t.parse_args()


def test_a_stream_engine_the_provider_does_not_name_is_not_checked(monkeypatch):
    assert parse_with_provider(monkeypatch, provider_config(True)).translate is True


def test_the_host_check_stays_without_translate(monkeypatch):
    with pytest.raises(SystemExit):
        parse_with_provider(monkeypatch, provider_config(False))
