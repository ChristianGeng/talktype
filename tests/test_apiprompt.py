"""The vocabulary as an API hint (#86, step 3); no X11 needed."""

from talktype import apiprompt

CLEAN = "Technisches Diktat, saubere Zeichensetzung, ohne Füllwörter."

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
    for host in (
        "mistral.ai.example.com",
        "api.mistral.ai.example.com",
        "evilmistral.ai",
    ):
        assert not apiprompt.is_mistral(f"https://{host}/v1/audio/transcriptions")
    assert apiprompt.is_mistral("https://api.mistral.ai/v1/audio/transcriptions")


def test_the_form_is_what_talktype_sent_before_plus_the_hint():
    assert apiprompt.form(OPENAI, None, "de", []) == {
        "model": "whisper-1",
        "language": "de",
        "response_format": "json",
    }
    assert apiprompt.form(OPENAI, "gpt-4o-transcribe", "en", ["ONNX"]) == {
        "model": "gpt-4o-transcribe",
        "language": "en",
        "response_format": "json",
        "prompt": "Glossary: ONNX.",
    }


def test_openai_compatible_urls():
    for url in (OPENAI, MISTRAL, OPENROUTER):
        assert apiprompt.is_openai(url)
    assert not apiprompt.is_openai("http://localhost:8002/transcribe")


def test_an_unparseable_url_is_not_mistral_and_gets_a_prompt():
    # A config typo must not crash the start-up lines; the request then fails cleanly.
    url = "http://[::1/v1/audio/transcriptions"
    assert not apiprompt.is_mistral(url)
    assert apiprompt.fields(url, ["ONNX"]) == ({"prompt": "Glossary: ONNX."}, 1)


# Found by mutation testing (#107): each test kills a mutant that survived.


def test_a_prompt_of_exactly_the_budget_is_kept():
    # The limit is inclusive: 600 characters fit, 601 don't.
    exact = "x" * (apiprompt.PROMPT_CHARS - len("Glossary: ."))
    assert apiprompt.fields(OPENAI, [exact]) == ({"prompt": f"Glossary: {exact}."}, 1)
    assert apiprompt.fields(OPENAI, [exact + "x"]) == ({}, 0)


def test_the_bare_mistral_host_counts_as_mistral():
    # Not only its subdomains: mistral.ai itself.
    assert apiprompt.is_mistral("https://mistral.ai/v1/audio/transcriptions")


def test_the_form_for_mistral_carries_context_bias():
    # form() passes its URL on to fields(), so the provider decides the field.
    data = apiprompt.form(MISTRAL, "voxtral-mini-latest", "de", ["ONNX"])
    assert data["context_bias"] == ["ONNX"] and "prompt" not in data


# --- text.prompt (#192) ---



def test_a_prompt_alone_is_sent_as_the_prompt():
    assert apiprompt.fields(OPENAI, [], CLEAN) == ({"prompt": CLEAN}, 0)


def test_the_vocabulary_comes_first_the_prompt_last():
    sent, fit = apiprompt.fields(OPENAI, ["ONNX", "LiveKit"], CLEAN)
    assert sent == {"prompt": "Glossary: ONNX, LiveKit. " + CLEAN} and fit == 2


def test_the_prompt_is_kept_whole_and_terms_fill_what_is_left():
    terms = [f"term{i:03d}" for i in range(200)]
    sent, fit = apiprompt.fields(OPENAI, terms, CLEAN)
    assert sent["prompt"].endswith(" " + CLEAN)
    assert len(sent["prompt"]) <= apiprompt.PROMPT_CHARS
    assert 0 < fit < len(terms)
    assert sent["prompt"] == apiprompt.prompt_text(terms[:fit], CLEAN)
    assert len(apiprompt.prompt_text(terms[: fit + 1], CLEAN)) > apiprompt.PROMPT_CHARS


def test_a_prompt_too_long_keeps_its_end_whole_words_and_no_terms():
    long = " ".join(f"word{i}" for i in range(300))
    sent, fit = apiprompt.fields(OPENAI, ["ONNX"], long)
    assert fit == 0
    assert len(sent["prompt"]) <= apiprompt.PROMPT_CHARS
    assert long.endswith(sent["prompt"]) and sent["prompt"].startswith("word")
    assert apiprompt.clipped(long) == sent["prompt"]
    assert apiprompt.clipped(CLEAN) == CLEAN


def test_mistral_gets_no_prompt():
    assert apiprompt.fields(MISTRAL, ["ONNX"], CLEAN) == ({"context_bias": ["ONNX"]}, 1)
    assert apiprompt.fields(MISTRAL, [], CLEAN) == ({}, 0)


def test_without_a_prompt_everything_is_as_before():
    for terms in ([], ["ONNX", "LiveKit"]):
        assert apiprompt.fields(OPENAI, terms, "") == apiprompt.fields(OPENAI, terms)
        assert apiprompt.fields(OPENAI, terms, None) == apiprompt.fields(OPENAI, terms)
        assert apiprompt.form(OPENAI, None, "en", terms, "") == apiprompt.form(
            OPENAI, None, "en", terms
        )
    assert apiprompt.prompt_text(["ONNX"]) == "Glossary: ONNX."


def test_the_form_carries_the_prompt():
    data = apiprompt.form(OPENAI, "gpt-4o-transcribe", "de", [], CLEAN)
    assert data == {
        "model": "gpt-4o-transcribe",
        "language": "de",
        "response_format": "json",
        "prompt": CLEAN,
    }


def test_a_cut_on_a_word_boundary_keeps_the_first_word():
    # The 600 characters kept start right after a space: "abcd" is whole.
    words = ["abcd"] * 120  # 120 * 5 - 1 = 599 characters
    prompt = "x" * 10 + " " + " ".join(words)
    assert len(prompt) == 610
    assert prompt[-apiprompt.PROMPT_CHARS] == " "  # the cut falls on a word boundary
    assert apiprompt.clipped(prompt) == " ".join(words)


def test_a_word_longer_than_the_budget_keeps_its_end():
    prompt = "y" * (apiprompt.PROMPT_CHARS + 50)
    assert apiprompt.clipped(prompt) == "y" * apiprompt.PROMPT_CHARS


def test_a_transcript_that_is_a_run_of_the_prompt_echoes_it():
    assert apiprompt.echoes("Saubere Zeichensetzung, ohne", CLEAN)
    assert apiprompt.echoes(CLEAN, CLEAN)
    assert apiprompt.echoes("technisches diktat", CLEAN)


def test_speech_that_is_not_the_prompt_does_not_echo_it():
    assert not apiprompt.echoes("ohne", CLEAN)  # one word may be said
    assert not apiprompt.echoes("Diktat ohne Füllwörter", CLEAN)  # not a run
    assert not apiprompt.echoes("Hallo Welt", CLEAN)
    assert not apiprompt.echoes("Technisches Diktat", None)
    assert not apiprompt.echoes("", CLEAN)
