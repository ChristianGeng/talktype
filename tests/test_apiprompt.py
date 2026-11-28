"""The vocabulary as an API hint (#86, step 3); no X11 needed."""

import apiprompt

OPENAI = "https://api.openai.com/v1/audio/transcriptions"
MISTRAL = "https://api.mistral.ai/v1/audio/transcriptions"
OPENROUTER = "https://openrouter.ai/api/v1/audio/transcriptions"


def test_openai_and_openrouter_get_a_prompt():
    for url in (OPENAI, OPENROUTER):
        assert apiprompt.fields(url, ["ONNX", "LiveKit"]) == (
            {"prompt": "Glossary: ONNX, LiveKit."},
            2,
        )


def test_mistral_gets_one_context_bias_field_per_term():
    assert apiprompt.fields(MISTRAL, ["ONNX", "Parakeet TDT"]) == (
        {"context_bias": ["ONNX", "Parakeet TDT"]},
        2,
    )


def test_mistral_gets_at_most_100_terms():
    terms = [f"term{i}" for i in range(150)]
    sent, fit = apiprompt.fields(MISTRAL, terms)
    assert fit == 100 and sent["context_bias"] == terms[:100]


def test_a_long_vocabulary_is_cut_after_the_last_whole_term_that_fits():
    terms = [f"Term{i:03d}" for i in range(200)]
    sent, fit = apiprompt.fields(OPENAI, terms)
    assert 0 < fit < 200
    assert len(sent["prompt"]) <= apiprompt.PROMPT_CHARS
    assert sent["prompt"] == apiprompt.prompt_text(terms[:fit])


def test_no_terms_no_fields():
    assert apiprompt.fields(OPENAI, []) == ({}, 0)


def test_a_term_longer_than_the_budget_sends_nothing():
    assert apiprompt.fields(OPENAI, ["x" * 1000]) == ({}, 0)


def test_only_mistral_hosts_count_as_mistral():
    assert not apiprompt.is_mistral(
        "https://mistral.ai.example.com/v1/audio/transcriptions"
    )
    assert apiprompt.is_mistral("https://api.mistral.ai/v1/audio/transcriptions")
