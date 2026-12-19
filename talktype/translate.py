"""Translate speech to English (`transcription.translate`, #262).

With it the text written is English, whatever language is spoken;
`transcription.language` stays the *spoken* language hint (or auto).
Only Whisper translates: faster-whisper (`task="translate"`), TalkType's
own Whisper server (the `task` form field) and OpenAI's
`/v1/audio/translations`, which takes `whisper-1` only (OpenAI's speech
to text guide, "Translations": the translations endpoint currently only
supports whisper-1, https://platform.openai.com/docs/guides/speech-to-text).
No X11, audio or network here.
"""

from talktype import capabilities

TASK = "translate"
# The OpenAI form's path, and the one that translates.
TRANSCRIPTIONS = "/audio/transcriptions"
TRANSLATIONS = "/audio/translations"
# The one OpenAI model /v1/audio/translations accepts.
OPENAI_MODEL = "whisper-1"


def translations_url(url: str) -> str:
    """The OpenAI-form transcription URL as its translation endpoint."""
    return url.replace(TRANSCRIPTIONS, TRANSLATIONS)


def can(entry: capabilities.Capability, model: str | None = None) -> bool:
    """Whether `entry` (with the API model `model`) translates to English."""
    if not entry.translates:
        return False
    if entry.name == "openai-api":
        return (model or capabilities.OPENAI_FORM_MODEL) == OPENAI_MODEL
    return True


def capable() -> str:
    """The engines that translate, as a message names them."""
    return "Whisper (local), the Whisper API server, OpenAI's API with whisper-1"


def problem(entry: capabilities.Capability, model: str | None = None) -> str | None:
    """The start-up error for translating with `entry` as the engine that
    writes the text; None if it can."""
    if can(entry, model):
        return None
    used = entry.label
    if entry.translates:  # OpenAI's API, with another model
        used = f"{entry.label} with model {model}"
    return f"transcription.translate: {used} can't translate to English; use {capable()}"


def line(entry: capabilities.Capability) -> str:
    """The start-up line."""
    return f"Translate: to English ({entry.label})"
