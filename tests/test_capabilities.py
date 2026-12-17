"""Each engine's capabilities in one place (#137), checked against the code.

The entries state how text arrives, which languages go out, the price and
the vocabulary hint; these tests ask the modules that build the requests
(deepgram, realtime, mistral_realtime, nemotron, apiprompt, engines)
instead of repeating their constants, so the table can't drift from them.
The last tests compare `capabilities_for` with what the app itself decides.
"""

import datetime
import inspect
import os
import sys
import urllib.parse

import pytest

from talktype import (
    apiprompt,
    capabilities,
    deepgram,
    elevenlabs,
    engines,
    mistral_realtime,
    nemotron,
)
from talktype import balance, parakeet, realtime
from talktype.capabilities import ENTRIES, capabilities_for, for_api

OPENAI = "https://api.openai.com/v1/audio/transcriptions"
MISTRAL = "https://api.mistral.ai/v1/audio/transcriptions"
DEEPGRAM = "https://api.deepgram.com/v1/listen"
ELEVENLABS = "https://api.elevenlabs.io/v1/speech-to-text"
OPENROUTER = "https://openrouter.ai/api/v1/audio/transcriptions"
GROQ = "https://api.groq.com/openai/v1/audio/transcriptions"
SERVER = "http://localhost:8002/transcribe"
REMOTE_SERVER = "https://whisper.example.org/transcribe"
LOCAL_COMPATIBLE = "http://127.0.0.1:8000/v1/audio/transcriptions"
TERMS = ["Kubernetes", "TalkType"]


def query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


# --- the table ---


def test_every_engine_the_app_knows_has_an_entry():
    for engine in engines.ENGINES + engines.FINAL_ENGINES:
        if engine != "api":
            assert ENTRIES[engine].name == engine


def test_every_entry_uses_the_stated_values():
    for name, entry in ENTRIES.items():
        assert entry.name == name
        assert entry.output in capabilities.OUTPUTS
        assert entry.location in capabilities.LOCATIONS
        assert entry.vocabulary_hint in capabilities.HINTS + (None,)
        assert entry.cost_per_min is None or entry.cost_per_min >= 0
        # A balance query only for Deepgram and ElevenLabs, the providers
        # here whose API tells it (#138); OpenAI and Mistral show it in
        # their consoles.
        if name.startswith("deepgram-"):
            assert entry.balance is balance.deepgram
        elif name.startswith("elevenlabs-"):
            assert entry.balance is balance.elevenlabs
        elif name.startswith("soniox-"):
            assert entry.balance is balance.soniox
        else:
            assert entry.balance is None
        # A price of its own only where something is sent for no language.
        assert (entry.auto_cost_per_min is None) == (entry.auto_language is None)


def test_local_engines_are_local_and_free_and_cloud_engines_are_not():
    for engine in engines.LOCAL_ENGINES:
        assert ENTRIES[engine].location == "local" and ENTRIES[engine].cost_per_min == 0
    for engine in engines.CLOUD:
        assert ENTRIES[engine].location == "cloud" and ENTRIES[engine].cost_per_min > 0


def test_correcting_engines_are_those_that_stream_by_passes():
    # The NATIVE engines finish their own session: no passes to correct.
    correcting = {name for name, e in ENTRIES.items() if e.output == "correcting"}
    assert correcting == set(engines.ENGINES) - set(engines.NATIVE)


def test_api_entries_answer_after_the_stop():
    for name, entry in ENTRIES.items():
        assert (entry.output == "after-stop") == name.endswith("-api")


# --- output ---


def test_openai_realtime_types_per_turn_unless_the_model_has_no_turns():
    def turns(model):
        return realtime.session_update(model)["session"]["audio"]["input"][
            "turn_detection"
        ]

    assert turns(realtime.DEFAULT_MODEL) is not None
    assert ENTRIES["openai-realtime"].output == "phrase"
    for model in realtime.NO_VAD_MODELS:
        assert turns(model) is None
        setup = capabilities_for(
            {
                "transcription": {
                    "streaming": True,
                    "stream_engine": "openai-realtime",
                    "realtime_model": model,
                }
            }
        )
        assert setup.output == "word"


def test_mistral_writes_each_delta_as_it_arrives():
    transcript = mistral_realtime.Transcript()
    assert (
        transcript.handle({"type": "transcription.text.delta", "text": " Hello"})
        == " Hello"
    )
    assert ENTRIES["mistral-realtime"].output == "word"


def test_deepgram_writes_final_results_only():
    transcript = deepgram.Transcript()
    interim = {
        "type": "Results",
        "is_final": False,
        "channel": {"alternatives": [{"transcript": "hello wor"}]},
    }
    final = dict(
        interim,
        is_final=True,
        channel={"alternatives": [{"transcript": "hello world"}]},
    )
    assert transcript.handle(interim) == "" and transcript.interim == "hello wor"
    assert transcript.handle(final) == " hello world"
    assert ENTRIES["deepgram-realtime"].output == "phrase"


def test_elevenlabs_writes_committed_transcripts_only():
    transcript = elevenlabs.Transcript()
    partial = {"message_type": "partial_transcript", "text": "hello wor"}
    committed = {"message_type": "committed_transcript", "text": "hello world"}
    assert transcript.handle(partial) == "" and transcript.interim == "hello wor"
    assert transcript.handle(committed) == " hello world"
    assert ENTRIES["elevenlabs-realtime"].output == "phrase"
    # The server's VAD commits: phrase by phrase.
    assert query(elevenlabs.stream_url(elevenlabs.DEFAULT_URL, "m", None))[
        "commit_strategy"
    ] == ["vad"]


# --- languages ---


def test_deepgram_sends_multi_without_a_language():
    for entry in (ENTRIES["deepgram-realtime"], ENTRIES["deepgram-api"]):
        assert entry.auto_language == deepgram.language(None) == "multi"
        assert entry.detects_language and entry.languages is None
    assert query(deepgram.stream_url(deepgram.DEFAULT_URL, "nova-3", None))[
        "language"
    ] == ["multi"]
    assert query(deepgram.listen_url(DEEPGRAM, None, None))["language"] == ["multi"]
    assert query(deepgram.stream_url(deepgram.DEFAULT_URL, "nova-3", "de"))[
        "language"
    ] == ["de"]


def test_openai_and_mistral_realtime_leave_an_unset_language_out():
    for model in (realtime.DEFAULT_MODEL, *realtime.NO_VAD_MODELS):
        sent = realtime.session_update(model, None)["session"]["audio"]["input"][
            "transcription"
        ]
        assert not {"language", "languages"} & set(sent)
        sent = realtime.session_update(model, "de")["session"]["audio"]["input"][
            "transcription"
        ]
        if model in realtime.NO_VAD_MODELS:  # these take a list
            assert sent["languages"] == ["de"] and "language" not in sent
        else:
            assert sent["language"] == "de" and "languages" not in sent
    assert "language" not in mistral_realtime.session_update(language=None)["session"]
    assert mistral_realtime.session_update(language="de")["session"]["language"] == "de"
    for name in ("openai-realtime", "mistral-realtime"):
        entry = ENTRIES[name]
        assert (
            entry.detects_language
            and entry.auto_language is None
            and entry.languages is None
        )


def test_elevenlabs_leaves_an_unset_language_out():
    for entry in (ENTRIES["elevenlabs-realtime"], ENTRIES["elevenlabs-api"]):
        assert entry.detects_language and entry.auto_language is None
        assert entry.languages is None
    url = elevenlabs.stream_url(elevenlabs.DEFAULT_URL, "m", None)
    assert "language_code" not in query(url)
    assert "language_code" not in dict(elevenlabs.form(None, None))
    assert query(elevenlabs.stream_url(elevenlabs.DEFAULT_URL, "m", "de"))[
        "language_code"
    ] == ["de"]
    assert dict(elevenlabs.form(None, "de"))["language_code"] == "de"


def test_the_openai_form_leaves_an_unset_language_out():
    # requests leaves a None field out of the form.
    assert apiprompt.form(OPENAI, None, None, [])["language"] is None
    assert apiprompt.form(OPENAI, None, "de", [])["language"] == "de"


def test_nemotron_takes_the_languages_of_its_prompt_slots_and_detects_otherwise():
    entry = ENTRIES["nemotron"]
    assert entry.languages and all(
        nemotron.lang_id(code) != nemotron.AUTO for code in entry.languages
    )
    assert nemotron.lang_id(None) == nemotron.AUTO and entry.detects_language
    assert nemotron.lang_id("tlh") == nemotron.AUTO and "tlh" not in entry.languages


def test_parakeet_takes_no_language():
    for function in (parakeet.transcribe, parakeet.transcribe_words):
        assert "language" not in inspect.signature(function).parameters
    assert ENTRIES["parakeet"].languages == () and ENTRIES["parakeet"].detects_language


# --- vocabulary ---


@pytest.mark.parametrize("url", [OPENAI, MISTRAL, OPENROUTER, GROQ, LOCAL_COMPATIBLE])
def test_the_openai_form_carries_the_hint_the_entry_names(url):
    sent, _ = apiprompt.fields(url, TERMS)
    assert list(sent) == [for_api(url).vocabulary_hint]


def test_deepgram_takes_the_vocabulary_as_keyterm():
    assert query(deepgram.listen_url(DEEPGRAM, None, None, TERMS))["keyterm"] == TERMS
    assert (
        query(deepgram.stream_url(deepgram.DEFAULT_URL, "nova-3", None, TERMS))[
            "keyterm"
        ]
        == TERMS
    )
    assert ENTRIES["deepgram-api"].vocabulary_hint == "keyterm"
    assert ENTRIES["deepgram-realtime"].vocabulary_hint == "keyterm"


def test_elevenlabs_takes_the_vocabulary_as_keyterms():
    url = elevenlabs.stream_url(elevenlabs.DEFAULT_URL, "m", None, TERMS)
    assert query(url)["keyterms"] == TERMS
    assert [v for k, v in elevenlabs.form(None, None, TERMS) if k == "keyterms"] == TERMS
    assert ENTRIES["elevenlabs-realtime"].vocabulary_hint == "keyterms"
    assert ENTRIES["elevenlabs-api"].vocabulary_hint == "keyterms"


def test_realtime_hints():
    def sent(model):
        return realtime.session_update(model, None, "Glossary: Kubernetes.")["session"][
            "audio"
        ]["input"]["transcription"]

    assert sent(realtime.DEFAULT_MODEL)["prompt"] == "Glossary: Kubernetes."
    assert ENTRIES["openai-realtime"].vocabulary_hint == "prompt"
    assert "prompt" not in sent("gpt-realtime-whisper")
    setup = capabilities_for(
        {
            "transcription": {
                "streaming": True,
                "stream_engine": "openai-realtime",
                "realtime_model": "gpt-realtime-whisper",
            }
        }
    )
    assert setup.stream.vocabulary_hint is None
    assert (
        mistral_realtime.session_update(context_bias=TERMS)["session"]["context_bias"]
        == TERMS
    )
    assert ENTRIES["mistral-realtime"].vocabulary_hint == "context_bias"


# --- providers ---


@pytest.mark.parametrize(
    "url, name, location",
    [
        (OPENAI, "openai-api", "cloud"),
        (MISTRAL, "mistral-api", "cloud"),
        (DEEPGRAM, "deepgram-api", "cloud"),
        (ELEVENLABS, "elevenlabs-api", "cloud"),
        ("https://api.eu.residency.elevenlabs.io/v1/speech-to-text", "elevenlabs-api", "cloud"),
        ("https://elevenlabs.io.example.org/v1/speech-to-text", "server-api", "cloud"),
        (OPENROUTER, "openrouter-api", "cloud"),
        (GROQ, "compatible-api", "cloud"),
        (LOCAL_COMPATIBLE, "compatible-api", "local"),
        (SERVER, "server-api", "local"),
        (REMOTE_SERVER, "server-api", "cloud"),
        (
            "https://evil-openai.com.example.org/v1/audio/transcriptions",
            "compatible-api",
            "cloud",
        ),
        ("http://[::1", "server-api", "cloud"),
    ],
)
def test_the_provider_comes_from_the_url(url, name, location):
    entry = for_api(url)
    assert (entry.name, entry.location) == (name, location)
    # The form the app sends: Deepgram's, the OpenAI form, or the server's.
    if name == "deepgram-api":
        assert deepgram.is_deepgram(url)
    elif name == "elevenlabs-api":
        assert elevenlabs.is_elevenlabs(url) and not deepgram.is_deepgram(url)
    elif name == "server-api":
        assert not apiprompt.is_openai(url)
    else:
        assert apiprompt.is_openai(url) and not deepgram.is_deepgram(url)


def test_a_local_server_is_free():
    assert for_api(SERVER).cost_per_min == 0
    assert for_api(LOCAL_COMPATIBLE).cost_per_min == 0
    assert for_api(GROQ).cost_per_min is None  # unknown
    assert for_api(REMOTE_SERVER).cost_per_min is None


# --- capabilities_for ---


def setup_of(**transcription):
    return capabilities_for({"transcription": transcription})


def names(setup):
    """The names of stream, final and retry."""
    return tuple(e.name if e else None for e in (setup.stream, setup.final, setup.retry))


def test_the_default_is_whisper_after_the_stop():
    setup = capabilities_for({})
    assert names(setup) == (None, "whisper", "whisper") and setup.output == "after-stop"
    assert setup.primary.name == "whisper"


def test_the_api_mode_does_not_stream():
    setup = setup_of(
        mode="api", api_url=MISTRAL, streaming=True, stream_engine="nemotron"
    )
    assert names(setup) == (None, "mistral-api", "mistral-api") and setup.output == "after-stop"


def test_the_api_mode_without_a_url_is_local():
    assert names(setup_of(mode="api")) == (None, "whisper", "whisper")


def test_nemotron_streams_and_the_api_retries():
    setup = setup_of(
        streaming=True,
        stream_engine="nemotron",
        final_engine="api",
        api_url=OPENAI,
        language="de",
    )
    # Nemotron's session is the final pass; the API retries and rescues.
    assert names(setup) == ("nemotron", None, "openai-api")
    assert (
        setup.output == "word"
        and setup.primary.name == "nemotron"
        and setup.language == "de"
    )


def test_a_cloud_engine_without_final_engine_retries_with_whisper():
    setup = setup_of(streaming=True, stream_engine="deepgram-realtime")
    assert names(setup) == ("deepgram-realtime", None, "whisper") and setup.output == "phrase"


def test_final_engine_api_without_a_url_is_whisper():
    assert names(
        setup_of(streaming=True, stream_engine="parakeet", final_engine="api")
    ) == ("parakeet", "whisper", "whisper")


def test_an_engine_not_installed_falls_back_when_asked():
    setup = capabilities_for(
        {"transcription": {"streaming": True, "stream_engine": "parakeet"}},
        installed=lambda extra: extra == "local",
    )
    assert names(setup) == ("whisper", "whisper", "whisper")


def test_the_retry_key_uses_whisper_unless_the_api_transcribes_after_the_stop():
    # Nemotron alone: its own finish, and the retry key's local Whisper.
    assert names(setup_of(streaming=True, stream_engine="nemotron")) == (
        "nemotron", None, "whisper")
    assert names(setup_of(final_engine="parakeet")) == (None, "parakeet", "whisper")
    assert names(
        setup_of(streaming=True, stream_engine="parakeet", final_engine="api", api_url=OPENAI)
    ) == ("parakeet", "openai-api", "openai-api")


@pytest.mark.parametrize(
    "transcription",
    [{"stream_engine": "bogus"}, {"stream_engine": "api", "api_url": OPENAI},
     {"stream_engine": ""}, {"final_engine": ""}, {"final_engine": "deepgram-realtime"}],
)
def test_an_engine_the_app_refuses_is_an_error(transcription):
    with pytest.raises(ValueError, match="must be one of"):
        capabilities_for({"transcription": transcription})


def test_an_engine_that_failed_to_load_falls_back():
    setup = capabilities_for(
        {"transcription": {"streaming": True, "stream_engine": "nemotron"}},
        failed={"nemotron": "broken"},
    )
    assert names(setup) == ("parakeet", "parakeet", "whisper")


def test_a_key_is_set_as_the_app_asks():
    def config(**transcription):
        return {"transcription": transcription}

    assert capabilities.key_set(config(api_key_command="gopass show -o x"), {})
    assert not capabilities.key_set(config(api_key_command="  "), {})
    assert capabilities.key_set(config(api_key_env="K"), {"K": "secret"})
    assert not capabilities.key_set(config(api_key_env="K"), {"K": " "})
    assert not capabilities.key_set(config(api_key_env="K"), {})
    assert not capabilities.key_set(config(), {"K": "secret"})
    # Without a key the cloud engine falls back, as at start.
    live = config(streaming=True, stream_engine="mistral-realtime", api_key_env="K")
    setup = capabilities_for(live, api_key=capabilities.key_set(live, {}))
    assert names(setup)[0] == "nemotron"


def test_nothing_installed_is_an_error():
    with pytest.raises(ValueError, match="faster-whisper is not installed"):
        capabilities_for({}, installed=lambda extra: False)


# --- cost ---


def test_the_price_comes_from_the_config_else_the_default():
    deepgram_live = ENTRIES["deepgram-realtime"]
    assert (
        capabilities.cost_per_min(deepgram_live, {}, "en") == deepgram_live.cost_per_min
    )
    # Without a language Deepgram is sent `multi`, priced as multilingual.
    assert (
        capabilities.cost_per_min(deepgram_live, {}, None)
        == deepgram_live.auto_cost_per_min
    )
    config = {"cost_per_min": {"deepgram-realtime": 0.0077, "openai-api": 0}}
    assert capabilities.cost_per_min(deepgram_live, config, None) == 0.0077
    assert capabilities.cost_per_min(ENTRIES["openai-api"], config) == 0.0
    assert capabilities.cost_per_min(ENTRIES["whisper"], config) == 0.0


def test_the_price_date_is_a_day():
    """PRICE_DATE is the day the prices were read (#207), as YYYY-MM-DD."""
    day = datetime.date.fromisoformat(capabilities.PRICE_DATE)
    assert capabilities.PRICE_DATE == day.isoformat()


def priced(entry):
    return bool(entry.cost_per_min) or bool(entry.model_prices)


def https(url):
    parts = urllib.parse.urlsplit(url or "")
    return parts.scheme == "https" and bool(parts.hostname) and "." in parts.hostname


# The cloud entries without one vendor: the API URL decides who answers.
NO_VENDOR = {"compatible-api", "server-api"}


@pytest.mark.parametrize("name", [n for n, e in ENTRIES.items() if priced(e)])
def test_every_price_names_its_page(name):
    """provider-watch.yml reads each price_url monthly (#207)."""
    assert https(ENTRIES[name].price_url), ENTRIES[name].price_url


@pytest.mark.parametrize(
    "name", [n for n, e in ENTRIES.items() if e.location == "cloud" and n not in NO_VENDOR]
)
def test_every_cloud_entry_names_its_changelog(name):
    """provider-watch.yml reads each api_docs_url for API changes (#207)."""
    assert https(ENTRIES[name].api_docs_url), ENTRIES[name].api_docs_url


def test_unpriced_and_vendorless_entries_name_no_page():
    for entry in ENTRIES.values():
        if not priced(entry):
            assert entry.price_url is None, entry.name
        if entry.location == "local" or entry.name in NO_VENDOR:
            assert entry.api_docs_url is None, entry.name


def test_a_vendors_stream_and_api_share_their_pages():
    """deepgram-realtime and deepgram-api are one vendor, one page each."""
    for name, entry in ENTRIES.items():
        if name.endswith("-realtime") and name.replace("-realtime", "-api") in ENTRIES:
            api = ENTRIES[name.replace("-realtime", "-api")]
            assert (entry.price_url, entry.api_docs_url) == (api.price_url, api.api_docs_url)


@pytest.mark.parametrize(
    "given, message",
    [
        ([0.1], "must be a mapping"),
        ({"deepgram": 0.1}, "unknown engine 'deepgram'"),
        ({"openai-api": "cheap"}, "must be a finite number >= 0"),
        ({"openai-api": -1}, "must be a finite number >= 0"),
        ({"openai-api": True}, "must be a finite number >= 0"),
        ({"openai-api": float("nan")}, "must be a finite number >= 0"),
        ({"openai-api": float("inf")}, "must be a finite number >= 0"),
        ({"openai-api": 10**400}, "must be a finite number >= 0"),
        ({"openai-api": None}, "must be a finite number >= 0"),
        ({"openai-api": "0.5"}, "must be a finite number >= 0"),
    ],
)
def test_a_bad_price_is_a_config_error(given, message):
    with pytest.raises(ValueError, match=message):
        capabilities.cost_overrides({"cost_per_min": given})


def test_each_model_has_its_own_price():
    live = ENTRIES["openai-realtime"]
    assert capabilities.cost_per_min(live, {}) == live.cost_per_min == 0.003
    assert capabilities.cost_per_min(live, {}, model="gpt-live-transcribe") == 0.017
    assert capabilities.cost_per_min(live, {}, model="some-new-model") is None
    # The config's price holds for whatever model.
    config = {"cost_per_min": {"openai-realtime": 0.02}}
    assert capabilities.cost_per_min(live, config, model="some-new-model") == 0.02
    # README's Mistral retry model; without api_model whisper-1 is asked for.
    mistral = ENTRIES["mistral-api"]
    assert capabilities.cost_per_min(mistral, {}, model="voxtral-mini-transcribe-3") == 0.0035
    assert capabilities.cost_per_min(mistral, {}) is None
    assert capabilities.cost_per_min(mistral, {}, model="voxtral-mini-latest") is None
    # Deepgram's multilingual price is for nova-3 with `multi`, set or not.
    dg = ENTRIES["deepgram-api"]
    assert capabilities.cost_per_min(dg, {}, "multi") == dg.auto_cost_per_min
    assert capabilities.cost_per_min(dg, {}, "multi", "nova-3") == dg.auto_cost_per_min
    assert capabilities.cost_per_min(dg, {}, "de", "nova-3") == dg.cost_per_min
    assert capabilities.cost_per_min(dg, {}, None, "nova-2") is None


def test_cost_per_min_is_the_default_models_price():
    for entry in ENTRIES.values():
        if entry.model_prices:
            assert entry.cost_per_min == entry.model_prices.get(entry.default_model)
            assert entry.cost_per_min == capabilities.cost_per_min(entry, {}, "en")
        if entry.location == "local":
            assert not entry.model_prices


def test_the_default_models_are_the_ones_the_code_asks_for():
    assert ENTRIES["openai-realtime"].default_model == realtime.DEFAULT_MODEL
    assert ENTRIES["mistral-realtime"].default_model == mistral_realtime.DEFAULT_MODEL
    assert ENTRIES["deepgram-realtime"].default_model == deepgram.DEFAULT_MODEL
    assert ENTRIES["elevenlabs-realtime"].default_model == elevenlabs.DEFAULT_MODEL
    assert query(elevenlabs.stream_url(elevenlabs.DEFAULT_URL, elevenlabs.DEFAULT_MODEL, None))[
        "model_id"
    ] == [ENTRIES["elevenlabs-realtime"].default_model]
    assert dict(elevenlabs.form(None, None))["model_id"] == ENTRIES["elevenlabs-api"].default_model
    assert query(deepgram.listen_url(DEEPGRAM, None, "en"))["model"] == [
        ENTRIES["deepgram-api"].default_model]
    for url in (OPENAI, MISTRAL, OPENROUTER, GROQ):
        assert apiprompt.form(url, None, None, [])["model"] == for_api(url).default_model


# --- against the app ---

needs_display = pytest.mark.skipif(
    not os.environ.get("DISPLAY"),
    reason="talktype imports pynput, which needs an X display",
)

CONFIGS = [
    {},
    {"mode": "api", "api_url": DEEPGRAM, "streaming": True},
    {"mode": "api", "api_url": SERVER},
    {"streaming": True},
    {
        "streaming": True,
        "stream_engine": "parakeet",
        "final_engine": "api",
        "api_url": OPENAI,
    },
    {
        "streaming": True,
        "stream_engine": "nemotron",
        "final_engine": "api",
        "api_url": OPENAI,
    },
    {"streaming": True, "stream_engine": "nemotron"},
    {
        "streaming": True,
        "stream_engine": "mistral-realtime",
        "final_engine": "api",
        "api_url": MISTRAL,
        "api_key_command": "true",
    },
    {
        "streaming": True,
        "stream_engine": "deepgram-realtime",
        "api_key_command": "true",
    },
    {
        "streaming": True,
        "stream_engine": "elevenlabs-realtime",
        "final_engine": "api",
        "api_url": ELEVENLABS,
        "api_key_command": "true",
    },
    {"streaming": False, "final_engine": "api"},
    {"streaming": False, "final_engine": "parakeet"},
    # No key: the cloud engine falls back.
    {"streaming": True, "stream_engine": "mistral-realtime", "api_key_env": "TT_UNSET_KEY"},
]


@needs_display
@pytest.mark.parametrize("transcription", CONFIGS)
def test_the_app_starts_with_the_engines_capabilities_for_names(
    monkeypatch, transcription
):
    import talktype.app as t

    monkeypatch.setattr(
        t, "load_config_file", lambda: {"transcription": dict(transcription)}
    )
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.delenv("TT_UNSET_KEY", raising=False)
    config = t.parse_args()
    monkeypatch.setattr(t, "config", config, raising=False)
    if config.stream and config.api:  # as main() does
        config.stream = False
    try:
        t.resolve_engines()
    except SystemExit:  # not even faster-whisper here
        with pytest.raises(ValueError, match="faster-whisper is not installed"):
            capabilities_for(
                {"transcription": transcription},
                installed=engines.installed,
                api_key=capabilities.key_set({"transcription": transcription}),
            )
        return
    merged = {"transcription": transcription}
    setup = capabilities_for(merged, installed=engines.installed, api_key=capabilities.key_set(merged))
    assert (setup.stream is not None) == bool(config.stream)
    if config.stream:
        assert setup.stream.name == config.stream_engine
    api = t.uses_api_after_stop()
    # create_retry_handler: the API, else local Whisper.
    assert setup.retry == (for_api(t.api_endpoint()) if api else ENTRIES["whisper"])
    if config.stream and config.stream_engine in engines.NATIVE:
        assert setup.final is None  # the session's finish is the final pass
    elif api:  # transcribe(): the API, else config.final_engine
        assert setup.final == for_api(t.api_endpoint())
    else:
        assert setup.final.name == config.final_engine


def test_a_cloud_engine_on_this_machine_is_local_and_free():
    for engine, (key, _) in capabilities.STREAM_URLS.items():
        # Gladia's URL is the http(s) init request, the others' a WebSocket.
        here, there = ("http", "ws") if engine == "gladia-realtime" else ("ws", "http")
        config = {"transcription": {"streaming": True, "stream_engine": engine,
                                    key: f"{here}://127.0.0.1:9000/v1"}}
        setup = capabilities_for(config)
        assert setup.stream.location == "local"
        assert capabilities.cost_per_min(setup.stream, config) == 0
        assert setup.stream.auto_cost_per_min is None and not setup.stream.model_prices
        # parse_args refuses a URL that isn't text; here it is the default.
        odd = {"transcription": {"streaming": True, "stream_engine": engine, key: 5}}
        assert capabilities_for(odd).stream.location == "cloud"
        default = {"transcription": {"streaming": True, "stream_engine": engine}}
        assert capabilities_for(default).stream.location == "cloud"
        # Not a WebSocket URL: the app refuses it; nothing local about it.
        other = {"transcription": {"streaming": True, "stream_engine": engine,
                                   key: f"{there}://127.0.0.1:9000/v1"}}
        assert capabilities_for(other).stream.location == "cloud"


def test_the_model_and_language_come_from_the_config():
    config = {"transcription": {"streaming": True, "stream_engine": "openai-realtime",
                                "realtime_model": "gpt-4o-transcribe"}}
    assert capabilities.cost_per_min(capabilities_for(config).stream, config) == 0.006
    config = {"transcription": {"mode": "api", "api_url": MISTRAL,
                                "api_model": "voxtral-mini-transcribe-3"}}
    assert capabilities.cost_per_min(capabilities_for(config).final, config) == 0.0035
    dg = ENTRIES["deepgram-realtime"]
    assert capabilities.cost_per_min(dg, {"transcription": {"language": "de"}}) == dg.cost_per_min
    assert capabilities.cost_per_min(dg, {"transcription": {}}) == dg.auto_cost_per_min
    nova2 = {"transcription": {"deepgram_realtime_model": "nova-2"}}
    assert capabilities.cost_per_min(dg, nova2) is None


def test_openai_realtime_sends_no_prompt_to_a_url_that_takes_none():
    config = {"transcription": {"streaming": True, "stream_engine": "openai-realtime",
                                "realtime_url": "wss://api.mistral.ai/v1/realtime"}}
    assert capabilities_for(config).stream.vocabulary_hint is None


@needs_display
def test_the_config_keys_and_local_hosts_are_the_apps(monkeypatch):
    import talktype.app as t

    keys = {e.model_key for e in ENTRIES.values() if e.model_key}
    keys |= {key for key, _ in capabilities.STREAM_URLS.values()}
    values = {key: f"wss://localhost/{key}" for key in keys}
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": dict(values)})
    monkeypatch.setattr(sys, "argv", ["talktype"])
    config = t.parse_args()
    for key in keys:
        assert getattr(config, key) == values[key]
    monkeypatch.setattr(t, "load_config_file", lambda: {})
    defaults = t.parse_args()
    for key, default in capabilities.STREAM_URLS.values():
        assert getattr(defaults, key) == default
    for host in capabilities.LOCAL_HOSTS:
        url = f"http://[{host}]/" if ":" in host else f"http://{host}/"
        assert t.safe_for_key(url)
    assert not t.safe_for_key("http://192.168.1.5/")


@pytest.mark.parametrize(
    "url, model, hosted",
    [
        ("https://api.openai.com/v1/audio/transcriptions", "gpt-4o-mini-transcribe", True),
        ("https://api.openai.com/v1/audio/transcriptions", "gpt-4o-transcribe", True),
        ("https://api.openai.com/v1/audio/transcriptions", "whisper-1", False),
        ("https://api.openai.com/v1/audio/transcriptions", None, False),  # asks for whisper-1
        ("https://openrouter.ai/api/v1/audio/transcriptions", "openai/gpt-4o-mini-transcribe", True),
        ("https://openrouter.ai/api/v1/audio/transcriptions", "openai/whisper-1", False),
        ("https://openrouter.ai/api/v1/audio/transcriptions", None, False),
        ("https://api.mistral.ai/v1/audio/transcriptions", None, True),
        ("https://api.mistral.ai/v1/audio/transcriptions", "voxtral-mini-latest", True),
        ("https://api.deepgram.com/v1/listen", None, True),
        ("https://api.deepgram.com/v1/listen", "nova-3", True),
        ("https://api.elevenlabs.io/v1/speech-to-text", None, True),
        ("https://api.elevenlabs.io/v1/speech-to-text", "scribe_v2", True),
        ("http://localhost:8002/transcribe", None, False),
        ("https://whisper.example.org/transcribe", None, False),
        ("https://api.groq.com/openai/v1/audio/transcriptions", "whisper-large-v3", False),
        ("https://api.groq.com/openai/v1/audio/transcriptions", "gpt-4o-mini-transcribe", False),
        ("http://localhost:8000/v1/audio/transcriptions", None, False),
        (None, None, False),  # no api_url: the bundled server's default
    ],
)
def test_hosted_providers_are_told_from_whisper(url, model, hosted):
    # #155: only Whisper's short answers go through the hallucination check.
    assert capabilities.hosted_provider(url, model) is hosted


def test_no_api_url_is_not_a_hosted_provider():
    assert capabilities.hosted_provider(None) is False


def test_gemini_models_price_with_or_without_the_models_prefix():
    gem = ENTRIES["gemini-realtime"]
    plain = capabilities.cost_per_min(gem, {}, "en", "gemini-transcribe-live-1")
    assert plain == 0.0064
    assert capabilities.cost_per_min(gem, {}, "en", "models/gemini-transcribe-live-1") == plain
    cfg = {"transcription": {"gemini_realtime_model": "models/gemini-transcribe-live-1"}}
    assert capabilities.cost_per_min(gem, cfg) == plain
    assert capabilities.cost_per_min(gem, {}, "en", "models/other") is None
    over = {"cost_per_min": {"gemini-realtime": 1.5}}
    assert capabilities.cost_per_min(gem, over, "en", "models/gemini-transcribe-live-1") == 1.5
