"""The vocabulary as a hint to a transcription API (#86, step 3).

OpenAI's transcription endpoint (whisper-1, gpt-4o-transcribe) and
OpenRouter's take a `prompt`: text whose spellings the model follows.
Mistral's Voxtral takes `context_bias` instead, one form field per term,
and refuses (HTTP 400) a list that doesn't fit beside the audio. Custom
servers (whisper_server.py) get nothing. No X11 or network here: this only
decides which form fields an OpenAI-compatible request carries, for
talktype/app.py and bench/asr_compare.py alike.

Unverified against the live APIs: Mistral's `context_bias` (named so in its
docs) and whether OpenRouter passes `prompt` on in a multipart request.
"""

import urllib.parse

# whisper-1 reads only the last 224 tokens of its prompt; at about four
# characters per token, 600 characters leave room to spare.
PROMPT_CHARS = 600
# Mistral: "up to 100 words or phrases".
CONTEXT_BIAS_TERMS = 100


# What makes talktype/app.py send the OpenAI form (model, language, json).
OPENAI_PATTERNS = (
    "/v1/audio/transcriptions",
    "/v1/audio/",
    "openai",
    "groq",
    "deepgram",
)


def is_openai(url: str) -> bool:
    """Whether the URL looks like an OpenAI-compatible transcription API."""
    return any(p in url.lower() for p in OPENAI_PATTERNS)


def form(url: str, model: str | None, language: str | None, terms: list[str]) -> dict:
    """The form fields beside the audio for an OpenAI-compatible endpoint.

    `terms` empty (text.api_vocabulary off) sends no hint.
    """
    data = {
        "model": model or "whisper-1",
        "language": language,
        "response_format": "json",
    }
    data.update(fields(url, terms)[0])
    return data


def prompt_text(terms: list[str]) -> str:
    """The terms as one prompt; a list of spellings, as OpenAI's guide shows."""
    return "Glossary: " + ", ".join(terms) + "."


def is_mistral(url: str) -> bool:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:  # e.g. an unclosed [: not Mistral; the request fails cleanly
        return False
    return host == "mistral.ai" or host.endswith(".mistral.ai")


def fields(url: str, terms: list[str]) -> tuple[dict, int]:
    """The form fields that carry the terms to this endpoint, and how many fit.

    Whole terms in their order, so the first ones listed are the ones kept.
    A list value is sent as one field per item (requests' multipart form).
    """
    if not terms:
        return {}, 0
    if is_mistral(url):
        kept = terms[:CONTEXT_BIAS_TERMS]
        return {"context_bias": kept}, len(kept)
    kept: list[str] = []
    for term in terms:
        if len(prompt_text(kept + [term])) > PROMPT_CHARS:
            break
        kept.append(term)
    return ({"prompt": prompt_text(kept)} if kept else {}), len(kept)
