"""The vocabulary as a hint to a transcription API (#86, step 3).

OpenAI's transcription endpoint (whisper-1, gpt-4o-transcribe) and
OpenRouter's take a `prompt`: text whose spellings the model follows.
Mistral's Voxtral takes `context_bias` instead, one form field per term,
and refuses (HTTP 400) a list that doesn't fit beside the audio. Custom
servers (whisper_server.py) get nothing. No X11 or network here: this only
decides which form fields an OpenAI-compatible request carries, for
talktype/app.py and bench/asr_compare.py alike.

The free-text prompt (`text.prompt`, #192) goes into the same `prompt`
field after the glossary: whisper models take a prompt as the text spoken
before and read only its end, so the vocabulary comes first and the
prompt, kept whole, last. Mistral takes no prompt.

Unverified against the live APIs: Mistral's `context_bias` (named so in its
docs) and whether OpenRouter passes `prompt` on in a multipart request.
"""

import re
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


def form(
    url: str, model: str | None, language: str | None, terms: list[str], prompt: str | None = None
) -> dict:
    """The form fields beside the audio for an OpenAI-compatible endpoint.

    `terms` empty (text.api_vocabulary off) and no `prompt` (text.prompt)
    send no hint.
    """
    data = {
        "model": model or "whisper-1",
        "language": language,
        "response_format": "json",
    }
    data.update(fields(url, terms, prompt)[0])
    return data


def prompt_text(terms: list[str], prompt: str | None = None) -> str:
    """The terms as one prompt, a list of spellings as OpenAI's guide shows,
    then the free-text prompt (text.prompt), if any."""
    parts = ["Glossary: " + ", ".join(terms) + "."] if terms else []
    if prompt:
        parts.append(prompt)
    return " ".join(parts)


def clipped(prompt: str | None) -> str:
    """The prompt as sent: all of it if it fits PROMPT_CHARS, else its end
    from the first whole word that fits (whisper reads a prompt's end)."""
    prompt = (prompt or "").strip()
    if len(prompt) <= PROMPT_CHARS:
        return prompt
    tail = prompt[-PROMPT_CHARS:]
    cut_mid_word = not (prompt[-PROMPT_CHARS - 1].isspace() or tail[0].isspace())
    parts = tail.split(None, 1)
    if cut_mid_word and len(parts) > 1:  # drop the cut word's end
        tail = parts[1]
    return tail.strip()  # one word longer than the budget keeps its end


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def echoes(text: str, prompt: str | None) -> bool:
    """Whether `text` is the prompt, or a run of two or more of its words in
    order (case and punctuation aside): Whisper returns its prompt as the
    transcript of near-silence. One word alone may have been said."""
    said, given = _words(text), _words(prompt or "")
    if not said or not given:
        return False
    if said == given:
        return True
    n = len(said)
    return n >= 2 and any(given[i : i + n] == said for i in range(len(given) - n + 1))


def is_mistral(url: str) -> bool:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:  # e.g. an unclosed [: not Mistral; the request fails cleanly
        return False
    return host == "mistral.ai" or host.endswith(".mistral.ai")


def fields(url: str, terms: list[str], prompt: str | None = None) -> tuple[dict, int]:
    """The form fields that carry the terms and the prompt to this
    endpoint, and how many terms fit.

    Whole terms in their order, so the first ones listed are the ones kept;
    the prompt (clipped) is kept whole and the terms get what is left of
    PROMPT_CHARS. Mistral gets the terms only. A list value is sent as one
    field per item (requests' multipart form).
    """
    if is_mistral(url):
        kept = terms[:CONTEXT_BIAS_TERMS]
        return ({"context_bias": kept} if kept else {}), len(kept)
    prompt = clipped(prompt)
    kept: list[str] = []
    for term in terms:
        if len(prompt_text(kept + [term], prompt)) > PROMPT_CHARS:
            break
        kept.append(term)
    text = prompt_text(kept, prompt)
    return ({"prompt": text} if text else {}), len(kept)
