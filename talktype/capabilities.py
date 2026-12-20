"""What each engine and API provider can do, in one place (#137).

TalkType has ten engine paths: Whisper, Parakeet and Nemotron run
locally; openai-realtime, mistral-realtime, deepgram-realtime,
elevenlabs-realtime, gemini-realtime and speechmatics-realtime stream from the cloud; and an API transcribes after you stop (mode api, or
final_engine api), its provider told by its URL. They differ in how text
arrives, where the audio goes, which languages they take, what they cost
and whether they take the vocabulary as a hint. Features that depend on
that (cost tracking #138, language switching #139, the engine overview in
the docs #140) read it from `ENTRIES`, and `capabilities_for(config)` says
which entries a config (the profile merged) uses.

No X11, audio or network here, and the engines' extras are not imported;
tests/test_capabilities.py checks the entries against the code that sends
the requests.

The config key `cost_per_min` overrides the dated default prices, in USD
per minute of audio, by entry name:

    cost_per_min:
      deepgram-realtime: 0.0077
      openai-api: 0.006

TalkType reads it at start and prices each dictation's usage record with
it (usage.py, #138).
"""

import dataclasses
import math
import os
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

from talktype import (
    apiprompt,
    assemblyai,
    balance,
    deepgram,
    elevenlabs,
    engines,
    gemini,
    gladia,
    mistral_realtime,
    nemotron,
    realtime,
    speechmatics,
    soniox,
)

# How text arrives:
# word: each piece typed once, as it is decoded, never revised;
# phrase: typed per stretch of speech, after a pause;
# correcting: passes over the growing recording; a word is typed once two
#   agree, the unsettled rest is shown (Emacs tail) and may change;
# after-stop: all at once, after you stop.
OUTPUTS = ("word", "phrase", "correcting", "after-stop")
# local: the audio stays on this machine; cloud: it leaves it.
LOCATIONS = ("local", "cloud")
# The vocabulary as a hint (text.hotwords for Whisper, text.api_vocabulary
# for the rest): Whisper's hotwords, OpenAI's prompt, Mistral's
# context_bias, Deepgram's keyterm, ElevenLabs' keyterms, Gemini's
# customVocabulary, Speechmatics' additional_vocab, Soniox's context
# terms, AssemblyAI's keyterms_prompt, Gladia's custom_vocabulary; None: no
# hint.
HINTS = (
    "hotwords",
    "prompt",
    "context_bias",
    "keyterm",
    "keyterms",
    "customVocabulary",
    "additional_vocab",
    "context",
    "keyterms_prompt",
    "custom_vocabulary",
)
# The provider's own switch for filler words and disfluencies, which
# text.verbatim false turns on (#188): ElevenLabs' no_verbatim, Deepgram's
# filler_words, Speechmatics' remove_disfluencies; None: the provider has
# none TalkType sends.
VERBATIM_SWITCHES = ("no_verbatim", "filler_words", "remove_disfluencies")

# The list prices below, in USD per minute of audio, as of this day (read
# from each entry's price_url); .github/workflows/provider-watch.yml checks
# them monthly and proposes a new date with any change.
PRICE_DATE = "2026-12-14"
CONFIG_KEY = "cost_per_min"

# A provider's remaining credit, given a key that may read it (balance.py;
# Deepgram's needs the billing:read scope, so usage.py reads a key of its own).
Balance = Callable[..., balance.Credit]


@dataclass(frozen=True)
class Capability:
    name: str  # the entry's name: the engine, or <provider>-api
    label: str
    output: str  # OUTPUTS
    location: str  # LOCATIONS
    # The language codes it can be set to; None: any code, passed on as
    # written (the model or provider decides); (): it can't be set.
    languages: tuple[str, ...] | None
    detects_language: bool  # without transcription.language
    # What is sent instead of a language when none is set, if anything
    # (Deepgram's `multi`) that the config could set as a language too;
    # None: the language is left out, or (Nemotron) the model's own
    # auto-detect slot is used.
    auto_language: str | None
    # USD per minute of audio as of PRICE_DATE with the default model;
    # 0 for local, None if unknown.
    cost_per_min: float | None
    # The default model's price with auto_language sent, where it differs.
    auto_cost_per_min: float | None = None
    # USD per minute by model, as of PRICE_DATE; a model not listed has no
    # known price unless the config gives it. Empty: every model (local).
    model_prices: Mapping[str, float] = field(default_factory=dict)
    # The model the code asks for when none is configured.
    default_model: str | None = None
    # The transcription key that sets the model.
    model_key: str | None = None
    balance: Balance | None = None
    vocabulary_hint: str | None = None  # HINTS
    verbatim_switch: str | None = None  # VERBATIM_SWITCHES
    # Whether text.prompt (#192) is sent: a real prompt, not a term list.
    takes_prompt: bool = False
    # Whether it translates speech to English (transcription.translate,
    # #262); the OpenAI API only with whisper-1 (translate.can).
    translates: bool = False
    # The vendor's pricing page the prices come from (every priced entry).
    price_url: str | None = None
    # The vendor's changelog for its API (every cloud entry with a vendor),
    # where provider-watch.yml looks for changes to what TalkType uses.
    api_docs_url: str | None = None


def _local(
    name, label, output, languages, hint=None, prompt=False, translates=False
) -> Capability:
    return Capability(
        name,
        label,
        output,
        "local",
        languages,
        True,
        None,
        0.0,
        vocabulary_hint=hint,
        takes_prompt=prompt,
        translates=translates,
    )


# What apiprompt.form asks an OpenAI-form API for without transcription.api_model.
OPENAI_FORM_MODEL = "whisper-1"

# Each vendor's pricing page and API changelog (price_url, api_docs_url).
OPENAI_PRICES = "https://developers.openai.com/api/docs/pricing"
OPENAI_CHANGES = "https://developers.openai.com/api/docs/changelog"
MISTRAL_PRICES = "https://docs.mistral.ai/inference/pricing"
MISTRAL_CHANGES = "https://docs.mistral.ai/resources/release-notes"
DEEPGRAM_PRICES = "https://deepgram.com/pricing"
DEEPGRAM_CHANGES = "https://developers.deepgram.com/changelog"
ELEVENLABS_PRICES = "https://elevenlabs.io/pricing/api"
ELEVENLABS_CHANGES = "https://elevenlabs.io/docs/changelog"
GEMINI_PRICES = "https://aistudio.google.com/docs/pricing"
GEMINI_CHANGES = "https://aistudio.google.com/docs/changelog"
SPEECHMATICS_PRICES = "https://www.speechmatics.com/pricing.md"  # the page as Markdown
SPEECHMATICS_CHANGES = "https://speechmatics.featurebase.app/en/changelog"
SONIOX_PRICES = "https://soniox.com/pricing"
SONIOX_CHANGES = "https://docs.soniox.com/stt/models"  # models, changelog, deprecations
ASSEMBLYAI_PRICES = "https://www.assemblyai.com/pricing"
ASSEMBLYAI_CHANGES = "https://www.assemblyai.com/docs/streaming/select-the-speech-model"  # models and deprecations
GLADIA_PRICES = "https://www.gladia.io/pricing"
GLADIA_CHANGES = "https://docs.gladia.io/changelog"
OPENROUTER_CHANGES = "https://openrouter.ai/docs/changelog"

# How the prices are read: OpenAI bills realtime transcription at the
# transcription model's rate (the defaults are gpt-4o-mini-transcribe live
# and whisper-1 for the API); Mistral's are Voxtral Mini Transcribe
# Realtime 3 and Voxtral Mini Transcribe 3; Deepgram's Nova-3 pay as you go
# (streaming at a promotional price, monolingual, multilingual for
# `multi`); ElevenLabs' Scribe v2 Realtime and v3 Live $0.22 an hour, Scribe
# v2 and v3 $0.20 an hour (keyterms cost extra, which these prices leave
# out); Speechmatics' self-serve list rates per hour, billed per second,
# without the opt-in model-training discount (33% off): real-time Enhanced
# $0.80, Standard $0.45, Melia 1 $0.40, Oak 1 $0.46; pre-recorded $0.75,
# $0.45, $0.24, $0.30; Soniox's real-time $0.12 an
# hour, billed for the stream's whole duration; AssemblyAI's
# AssemblyAI-STT-3.7-Realtime $0.30 an hour, billed per session duration
# (the connection open, not the audio sent); Gladia's real-time Solaria-1
# EUR 0.43 an hour (0-100 hours; Solaria-3 EUR 0.35), taken as the number
# in dollars: the page lists euros, and no conversion is made.
ENTRIES: dict[str, Capability] = {
    c.name: c
    for c in (
        # Whisper takes any of its ~100 codes and detects without one.
        _local(
            "whisper", "Whisper", "correcting", None, "hotwords", prompt=True, translates=True
        ),
        # parakeet.py takes no language: the model detects it.
        _local("parakeet", "Parakeet", "correcting", ()),
        # The codes with a prompt slot; a regional one (en-GB) takes its
        # base's. Another code, or none, is lang_id AUTO: detection.
        _local("nemotron", "Nemotron", "word", tuple(nemotron.LANG_IDS)),
        # Text per turn: server VAD commits a turn after a 0.5 s pause, its
        # transcript follows; the models without VAD are "word" (_entry).
        Capability(
            "openai-realtime",
            "OpenAI Realtime",
            "phrase",
            "cloud",
            None,
            True,
            None,
            0.003,
            model_prices={
                "gpt-4o-mini-transcribe": 0.003,
                "gpt-4o-transcribe": 0.006,
                "gpt-live-transcribe": 0.017,
                "gpt-realtime-whisper": 0.017,
            },
            default_model=realtime.DEFAULT_MODEL,
            model_key="realtime_model",
            vocabulary_hint="prompt",
            takes_prompt=True,
            price_url=OPENAI_PRICES,
            api_docs_url=OPENAI_CHANGES,
        ),
        # Deltas, never corrected.
        Capability(
            "mistral-realtime",
            "Mistral Voxtral Realtime",
            "word",
            "cloud",
            None,
            True,
            None,
            0.008,
            model_prices={"voxtral-mini-transcribe-realtime-3": 0.008},
            default_model=mistral_realtime.DEFAULT_MODEL,
            model_key="mistral_realtime_model",
            vocabulary_hint="context_bias",
            price_url=MISTRAL_PRICES,
            api_docs_url=MISTRAL_CHANGES,
        ),
        # Final results per stretch of speech; interim ones only to the Emacs tail.
        Capability(
            "deepgram-realtime",
            "Deepgram Nova-3",
            "phrase",
            "cloud",
            None,
            True,
            "multi",
            0.0048,
            auto_cost_per_min=0.0058,
            model_prices={"nova-3": 0.0048},
            default_model=deepgram.DEFAULT_MODEL,
            model_key="deepgram_realtime_model",
            balance=balance.deepgram,
            vocabulary_hint="keyterm",
            verbatim_switch="filler_words",
            price_url=DEEPGRAM_PRICES,
            api_docs_url=DEEPGRAM_CHANGES,
        ),
        # Committed transcripts per stretch of speech (VAD); partial ones
        # only to the Emacs tail.
        Capability(
            "elevenlabs-realtime",
            "ElevenLabs Scribe Realtime",
            "phrase",
            "cloud",
            None,
            True,
            None,
            0.00367,
            model_prices={"scribe_v2_realtime": 0.00367, "scribe_v3_live": 0.00367},
            default_model=elevenlabs.DEFAULT_MODEL,
            model_key="elevenlabs_realtime_model",
            balance=balance.elevenlabs,
            vocabulary_hint="keyterms",
            verbatim_switch="no_verbatim",
            price_url=ELEVENLABS_PRICES,
            api_docs_url=ELEVENLABS_CHANGES,
        ),
        # Final pieces per stretch of speech; interim hypotheses only to the
        # Emacs tail. $0.0038 audio in plus $0.0026 text out a minute.
        Capability(
            "gemini-realtime",
            "Gemini Transcribe Live",
            "phrase",
            "cloud",
            None,
            True,
            None,
            0.0064,
            model_prices={"gemini-transcribe-live-1": 0.0064},
            default_model=gemini.DEFAULT_MODEL,
            model_key="gemini_realtime_model",
            vocabulary_hint="customVocabulary",
            price_url=GEMINI_PRICES,
            api_docs_url=GEMINI_CHANGES,
        ),
        # Final transcripts within max_delay (1 s by default); partials only
        # to the Emacs tail. Enhanced and standard take a language; without
        # one (or with `multi`) melia-1 runs, which detects it (_entry).
        Capability(
            "speechmatics-realtime",
            "Speechmatics Realtime",
            "phrase",
            "cloud",
            None,
            True,
            "multi",
            0.0133,
            auto_cost_per_min=0.00667,
            model_prices={
                "enhanced": 0.0133,
                "standard": 0.0075,
                "melia-1": 0.00667,
                "oak-1": 0.00767,
            },
            default_model=speechmatics.DEFAULT_MODEL,
            model_key="speechmatics_realtime_model",
            vocabulary_hint="additional_vocab",
            verbatim_switch="remove_disfluencies",
            price_url=SPEECHMATICS_PRICES,
            api_docs_url=SPEECHMATICS_CHANGES,
        ),
        # Final tokens typed as whole words, an endpoint after a pause ends
        # a turn; provisional tokens only to the Emacs tail.
        Capability(
            "soniox-realtime",
            "Soniox Real-time",
            "phrase",
            "cloud",
            None,
            True,
            None,
            0.002,
            model_prices={"stt-rt-v6": 0.002},
            default_model=soniox.DEFAULT_MODEL,
            model_key="soniox_realtime_model",
            vocabulary_hint="context",
            price_url=SONIOX_PRICES,
            api_docs_url=SONIOX_CHANGES,
            balance=balance.soniox,
        ),
        # A turn's final text typed whole when the turn ends; the open
        # turn's partial text to the Emacs tail. German is one of the 32
        # languages the real-time models share; language_codes only biases.
        Capability(
            "assemblyai-realtime",
            "AssemblyAI Realtime",
            "phrase",
            "cloud",
            None,
            True,
            None,
            0.005,
            model_prices={"assemblyai-stt-3-7-realtime": 0.005},
            default_model=assemblyai.DEFAULT_MODEL,
            model_key="assemblyai_realtime_model",
            vocabulary_hint="keyterms_prompt",
            price_url=ASSEMBLYAI_PRICES,
            api_docs_url=ASSEMBLYAI_CHANGES,
        ),
        # Final utterances typed as they end (an endpoint after 0.3 s of
        # silence); partial utterances only to the Emacs tail. Gladia has
        # no filler-word switch.
        Capability(
            "gladia-realtime",
            "Gladia Real-time",
            "phrase",
            "cloud",
            gladia.LANGUAGES,
            True,
            None,
            0.00717,
            model_prices={"solaria-1": 0.00717, "solaria-3": 0.00583},
            default_model=gladia.DEFAULT_MODEL,
            model_key="gladia_realtime_model",
            vocabulary_hint="custom_vocabulary",
            price_url=GLADIA_PRICES,
            api_docs_url=GLADIA_CHANGES,
        ),
        Capability(
            "openai-api",
            "OpenAI API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            0.006,
            model_prices={
                "whisper-1": 0.006,
                "gpt-4o-transcribe": 0.006,
                "gpt-4o-mini-transcribe": 0.003,
            },
            default_model=OPENAI_FORM_MODEL,
            model_key="api_model",
            vocabulary_hint="prompt",
            takes_prompt=True,
            translates=True,
            price_url=OPENAI_PRICES,
            api_docs_url=OPENAI_CHANGES,
        ),
        Capability(
            "mistral-api",
            "Mistral API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            # Asked for whisper-1 without api_model, which Mistral doesn't price.
            None,
            # Mistral's batch models; voxtral-mini-latest is an alias whose
            # target may change, so it has no price of its own.
            model_prices={
                "voxtral-mini-transcribe-3": 0.0035,
                "voxtral-small-transcribe-3": 0.004,
            },
            default_model=OPENAI_FORM_MODEL,
            model_key="api_model",
            vocabulary_hint="context_bias",
            price_url=MISTRAL_PRICES,
            api_docs_url=MISTRAL_CHANGES,
        ),
        Capability(
            "deepgram-api",
            "Deepgram API",
            "after-stop",
            "cloud",
            None,
            True,
            "multi",
            0.0043,
            auto_cost_per_min=0.0052,
            model_prices={"nova-3": 0.0043},
            default_model=deepgram.DEFAULT_MODEL,
            model_key="api_model",
            balance=balance.deepgram,
            vocabulary_hint="keyterm",
            verbatim_switch="filler_words",
            price_url=DEEPGRAM_PRICES,
            api_docs_url=DEEPGRAM_CHANGES,
        ),
        Capability(
            "elevenlabs-api",
            "ElevenLabs API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            0.00333,
            model_prices={"scribe_v2": 0.00333, "scribe_v3": 0.00333},
            default_model=elevenlabs.BATCH_MODEL,
            model_key="api_model",
            balance=balance.elevenlabs,
            vocabulary_hint="keyterms",
            verbatim_switch="no_verbatim",
            price_url=ELEVENLABS_PRICES,
            api_docs_url=ELEVENLABS_CHANGES,
        ),
        # Batch detects the language without one (`auto`).
        Capability(
            "speechmatics-api",
            "Speechmatics API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            0.0125,
            model_prices={
                "enhanced": 0.0125,
                "standard": 0.0075,
                "melia-1": 0.004,
                "oak-1": 0.005,
            },
            default_model=speechmatics.DEFAULT_MODEL,
            model_key="api_model",
            vocabulary_hint="additional_vocab",
            verbatim_switch="remove_disfluencies",
            price_url=SPEECHMATICS_PRICES,
            api_docs_url=SPEECHMATICS_CHANGES,
        ),
        # The price depends on the model routed to.
        Capability(
            "openrouter-api",
            "OpenRouter API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            None,
            default_model=OPENAI_FORM_MODEL,
            model_key="api_model",
            vocabulary_hint="prompt",
            takes_prompt=True,
            api_docs_url=OPENROUTER_CHANGES,
        ),
        # Another OpenAI-compatible API (Groq, a local server with that form);
        # local when its host is this machine (capabilities_for).
        Capability(
            "compatible-api",
            "OpenAI-compatible API",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            None,
            default_model=OPENAI_FORM_MODEL,
            model_key="api_model",
            vocabulary_hint="prompt",
            takes_prompt=True,
        ),
        # A custom server such as whisper_server.py: the audio, `language`
        # (it detects without one) and text.prompt as `prompt` (#192).
        Capability(
            "server-api",
            "Whisper API server",
            "after-stop",
            "cloud",
            None,
            True,
            None,
            None,
            takes_prompt=True,
            translates=True,
        ),
    )
}

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # as app.safe_for_key
# The cloud engines' WebSocket URL: its transcription key and default.
STREAM_URLS = {
    "openai-realtime": ("realtime_url", realtime.DEFAULT_URL),
    "mistral-realtime": ("mistral_realtime_url", mistral_realtime.DEFAULT_URL),
    "deepgram-realtime": ("deepgram_realtime_url", deepgram.DEFAULT_URL),
    "elevenlabs-realtime": ("elevenlabs_realtime_url", elevenlabs.DEFAULT_URL),
    "gemini-realtime": ("gemini_realtime_url", gemini.DEFAULT_URL),
    "speechmatics-realtime": ("speechmatics_realtime_url", speechmatics.DEFAULT_URL),
    "soniox-realtime": ("soniox_realtime_url", soniox.DEFAULT_URL),
    "assemblyai-realtime": ("assemblyai_realtime_url", assemblyai.DEFAULT_URL),
    # Gladia's is the https URL of the init request, which answers with the
    # WebSocket URL.
    "gladia-realtime": ("gladia_realtime_url", gladia.DEFAULT_URL),
}
# Hosts besides the default's that belong to an engine's vendor (its regions).
STREAM_HOSTS = {
    "speechmatics-realtime": speechmatics.REGION_HOSTS,
    "assemblyai-realtime": assemblyai.REGION_HOSTS,
}


# Each vendor's own test for its batch API's hosts, wider than the stream's.
BATCH_VENDOR = {
    "deepgram-realtime": deepgram.is_deepgram,
    "elevenlabs-realtime": elevenlabs.is_elevenlabs,
    "speechmatics-realtime": speechmatics.is_speechmatics,
}


def vendor_hosts(engine: str) -> set[str]:
    """The hosts of `engine`'s vendor: its default URL's and its regions'."""
    return {_host(STREAM_URLS[engine][1]), *STREAM_HOSTS.get(engine, ())}


def same_vendor(engine: str, url: str | None) -> bool:
    """Whether `url` is on a host of the cloud stream `engine`'s vendor
    (compared by host only, as providers.stream_url does): an API there
    shares the account whose credit ran out (#153)."""
    if engine not in STREAM_URLS:
        return False
    host = _host(url)
    if not host:
        return False
    # The batch API sits on hosts the stream's list lacks (Speechmatics'
    # eu1.asr.api, Deepgram's regional hosts): the vendor's own predicate.
    batch = BATCH_VENDOR.get(engine)
    return host in vendor_hosts(engine) or bool(batch and batch(url))


def _scheme(url: str | None) -> str:
    try:
        return urllib.parse.urlsplit(url or "").scheme.lower()
    except ValueError:
        return ""


def _host(url: str | None) -> str:
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def _at(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def api_provider(url: str | None) -> str:
    """The entry name for an API URL, in the order app.transcribe_api
    picks the request's form: Deepgram's, ElevenLabs', else the OpenAI
    form (by provider), else the custom server's."""
    host = _host(url)
    if deepgram.is_deepgram(url):
        return "deepgram-api"
    if elevenlabs.is_elevenlabs(url):
        return "elevenlabs-api"
    if speechmatics.is_speechmatics(url):
        return "speechmatics-api"
    if not apiprompt.is_openai(url or ""):
        return "server-api"
    if apiprompt.is_mistral(url or ""):
        return "mistral-api"
    if _at(host, "openai.com"):
        return "openai-api"
    if _at(host, "openrouter.ai"):
        return "openrouter-api"
    return "compatible-api"


def for_api(url: str | None) -> Capability:
    """The entry for the API at `url`; a server or compatible API on this
    machine (its URL's host a loopback name or address) is local and free.
    Elsewhere its price is unknown unless the config gives it."""
    entry = ENTRIES[api_provider(url)]
    if entry.name in ("server-api", "compatible-api") and _host(url) in LOCAL_HOSTS:
        entry = _on_this_machine(entry)
    return entry


def whisper_model(model: str | None) -> bool:
    """Whether an OpenAI-form request for `model` (`whisper-1` when unset,
    OpenRouter's with its vendor, `openai/whisper-1`) is answered by Whisper."""
    return str(model or OPENAI_FORM_MODEL).rpartition("/")[2].lower().startswith("whisper")


def hosted_provider(url: str | None, model: str | None = None) -> bool:
    """Whether the API at `url`, asked for `model` (transcription.api_model),
    is a hosted provider not running Whisper, whose short answers are taken
    as said (#155): Mistral, Deepgram, ElevenLabs, Speechmatics, and OpenAI and OpenRouter
    with a model other than `whisper-*`. Whisper makes up a "Thank you." on
    near-silence; a Whisper API server or another OpenAI-compatible API
    (Groq, a local server) may run it."""
    provider = api_provider(url)
    if provider in ("server-api", "compatible-api"):
        return False
    return provider not in ("openai-api", "openrouter-api") or not whisper_model(model)


def _on_this_machine(entry: Capability) -> Capability:
    return dataclasses.replace(
        entry, location="local", cost_per_min=0.0, auto_cost_per_min=None, model_prices={}
    )


class Setup(NamedTuple):
    """The entries a config uses.

    `stream` types while you speak (None without streaming). `final`
    transcribes after you stop, the final pass; None while a stream engine
    finishes its own session (engines.NATIVE: nemotron, the cloud engines).
    `retry` is what the retry key sends the kept recording to: the API
    when it transcribes after the stop (mode api, final_engine api), else
    local Whisper. With final_engine api it also gets a recording a
    native stream engine heard no words in, or a cloud one failed on
    before it wrote anything.
    """

    stream: Capability | None
    final: Capability | None
    retry: Capability
    language: str | None  # transcription.language

    @property
    def primary(self) -> Capability:
        """The engine whose text you see: the one that streams, else the final one."""
        return self.stream or self.final

    @property
    def output(self) -> str:
        return self.primary.output if self.stream else "after-stop"


def _entry(engine: str, trans: Mapping, api_url: str | None) -> Capability:
    if engine == "api":
        return for_api(api_url)
    entry = ENTRIES[engine]
    if engine == "openai-realtime":
        model = _text(trans.get("realtime_model")) or realtime.DEFAULT_MODEL
        if model in realtime.NO_VAD_MODELS:  # no turns: text as the audio arrives
            entry = dataclasses.replace(entry, output="word")
        # RealtimeSession._prompt: the prompt field for this URL, if any;
        # gpt-realtime-whisper takes none.
        url = _text(trans.get("realtime_url")) or realtime.DEFAULT_URL
        if model == "gpt-realtime-whisper" or "prompt" not in apiprompt.fields(url, ["x"])[0]:
            entry = dataclasses.replace(entry, vocabulary_hint=None, takes_prompt=False)
    if engine == "speechmatics-realtime":
        model = _text(trans.get("speechmatics_realtime_model")) or speechmatics.DEFAULT_MODEL
        # `multi` (melia-1 also without a language): no hint, no switch.
        if speechmatics.multilingual(speechmatics.effective_model(model, _text(trans.get("language")))):
            entry = dataclasses.replace(entry, vocabulary_hint=None, verbatim_switch=None)
    if engine in STREAM_URLS:
        key, default = STREAM_URLS[engine]
        url = _text(trans.get(key)) or default
        # Gladia's URL is its https init request; the others are WebSockets.
        schemes = ("http", "https") if engine == "gladia-realtime" else ("ws", "wss")
        if _scheme(url) in schemes and _host(url) in LOCAL_HOSTS:  # a server here
            entry = _on_this_machine(entry)
    return entry


def entry(engine: str, transcription: Mapping, api_url: str | None = None) -> Capability:
    """The entry for `engine` (or `api`, the API at `api_url`) with these
    transcription settings: the model and URL decide what a cloud engine
    does, and a stream URL on this machine is local and free."""
    return _entry(engine, transcription, api_url)


def _text(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def key_set(config: Mapping, environ: Mapping[str, str] = os.environ) -> bool:
    """Whether an API key is configured, as app.resolve_engines asks:
    api_key_command set, or api_key_env naming a variable that is set
    and not empty. The command runs on first use, so it counts as a key."""
    trans = config.get("transcription") or {}
    command, env = trans.get("api_key_command"), trans.get("api_key_env")
    return bool(_text(command)) or bool(env and environ.get(env, "").strip())


def capabilities_for(
    config: Mapping,
    installed: Callable[[str], bool] = lambda extra: True,
    api_key: bool = True,
    failed: Mapping[str, str] | None = None,
) -> Setup:
    """The entries `config` (config.yaml with the profile merged, as
    app.load_config_file returns it) uses, as app.main decides them.

    By default every extra counts as installed and a key as set: the
    engines configured. Pass `installed` (engines.installed), `api_key`
    (key_set(config)) and `failed` (engines that failed to load, as
    engines.choose takes them) for the engines a start here runs.
    ValueError for an engine name the app refuses, or nothing to run.
    Other values are taken as valid: parse_args refuses most bad ones
    (a non-text api_url, a stream URL other than wss://) before a start.
    """
    trans = config.get("transcription") or {}
    stream_engine = trans.get("stream_engine")
    stream_engine = "whisper" if stream_engine is None else stream_engine
    final_engine = trans.get("final_engine")
    for key, value, allowed in (
        ("stream_engine", stream_engine, engines.ENGINES),
        ("final_engine", final_engine, engines.FINAL_ENGINES + (None,)),
    ):
        if value not in allowed:
            raise ValueError(f"transcription.{key} must be one of {', '.join(a for a in allowed if a)}, got {value!r}")
    language = _text(trans.get("language"))
    api_url = _text(trans.get("api_url"))
    if trans.get("mode") == "api" and api_url:
        # The API mode: streaming is turned off.
        api = for_api(api_url)
        return Setup(None, api, api, language)
    stream = bool(trans.get("streaming", False))
    choice = engines.choose(
        stream,
        stream_engine,
        final_engine,
        installed=installed,
        failed=failed,
        api_url=api_url,
        api_key=api_key,
    )
    if choice.error:
        raise ValueError(choice.error)
    streaming = _entry(choice.stream_engine, trans, api_url) if stream else None
    native = stream and choice.stream_engine in engines.NATIVE
    final = None if native else _entry(choice.final_engine, trans, api_url)
    retry = for_api(api_url) if choice.final_engine == "api" else ENTRIES["whisper"]
    return Setup(streaming, final, retry, language)


def cost_overrides(config: Mapping) -> dict[str, float]:
    """The config's `cost_per_min` prices by entry name; ValueError if it
    names no entry or a price is not a finite number >= 0."""
    given = config.get(CONFIG_KEY)
    if given is None:
        return {}
    if not isinstance(given, Mapping):
        raise ValueError(
            f"{CONFIG_KEY} must be a mapping of engine to USD per minute, got {given!r}"
        )
    prices = {}
    for name, price in given.items():
        if name not in ENTRIES:
            raise ValueError(
                f"{CONFIG_KEY}: unknown engine {name!r}; one of {', '.join(ENTRIES)}"
            )
        try:  # an int too large for a float is not finite either
            ok = isinstance(price, (int, float)) and not isinstance(price, bool)
            price = float(price) if ok else None
        except OverflowError:
            price = None
        if price is None or not math.isfinite(price) or price < 0:
            raise ValueError(
                f"{CONFIG_KEY}.{name} must be a finite number >= 0, got {given[name]!r}"
            )
        prices[name] = price
    return prices


_CONFIG = object()  # read from the config


def cost_per_min(
    entry: Capability,
    config: Mapping,
    language=_CONFIG,
    model=_CONFIG,
) -> float | None:
    """USD per minute of audio for `entry` in `config`: the config's
    `cost_per_min` price, else the model's as of PRICE_DATE; with the
    default model and the language unset or the auto language (Deepgram's
    `multi`), the auto-language price. None if unknown, as for a model
    without a listed price. The model (entry.model_key, else the one the
    code asks for) and transcription.language come from the config unless
    given."""
    overrides = cost_overrides(config)
    if entry.name in overrides:
        return overrides[entry.name]
    if not entry.model_prices:
        return entry.cost_per_min
    trans = config.get("transcription") or {}
    if language is _CONFIG:
        language = _text(trans.get("language"))
    if model is _CONFIG:
        model = _text(trans.get(entry.model_key)) if entry.model_key else None
    model = model or entry.default_model
    if entry.name == "gemini-realtime" and model.startswith("models/"):
        model = model[len("models/"):]  # the setup accepts both forms
    auto = not language or language == entry.auto_language
    if auto and model == entry.default_model and entry.auto_cost_per_min is not None:
        return entry.auto_cost_per_min
    return entry.model_prices.get(model)
