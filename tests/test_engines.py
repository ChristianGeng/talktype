"""Falling back from an engine whose extra is missing (#66). No display needed."""

import importlib.machinery
import sys
import types

import pytest

from talktype import engines

SOURCE = "@ git+https://github.com/ChristianGeng/talktype'"


def only(*extras):
    return lambda extra: extra in extras


def test_missing_parakeet_streams_with_nemotron():
    choice = engines.choose(True, "parakeet", None, only("local", "nemotron"))
    assert (choice.stream_engine, choice.final_engine, choice.error) == (
        "nemotron", "nemotron", None
    )
    assert "stream_engine parakeet needs the 'parakeet' extra" in choice.warning
    assert "streaming with nemotron instead" in choice.warning
    assert choice.warning.endswith(
        "Install with: uv tool install --force "
        "'talktype[local,parakeet,nemotron] @ git+https://github.com/ChristianGeng/talktype'"
    )


def test_missing_parakeet_streams_with_whisper_when_nothing_else_is_there():
    choice = engines.choose(True, "parakeet", None, only("local"))
    assert (choice.stream_engine, choice.final_engine) == ("whisper", "whisper")
    assert f"'talktype[local,parakeet] {SOURCE}" in choice.warning
    assert "@ ...'" not in choice.warning


def test_missing_nemotron_streams_with_parakeet():
    choice = engines.choose(True, "nemotron", None, only("local", "parakeet"))
    assert (choice.stream_engine, choice.final_engine) == ("parakeet", "parakeet")
    assert f"'talktype[local,parakeet,nemotron] {SOURCE}" in choice.warning


def test_a_set_final_engine_falls_back_to_whisper():
    choice = engines.choose(True, "parakeet", "nemotron", only("local", "parakeet"))
    assert (choice.stream_engine, choice.final_engine) == ("parakeet", "whisper")
    assert "final_engine nemotron needs the 'nemotron' extra" in choice.warning
    assert "final_engine whisper instead" in choice.warning
    assert f"'talktype[local,parakeet,nemotron] {SOURCE}" in choice.warning


@pytest.mark.parametrize("final", ["whisper", "parakeet"])
def test_nemotron_does_not_stand_in_when_another_final_engine_is_set(final):
    # NemotronSession finishes without a final pass, so final_engine whisper
    # would never run.
    choice = engines.choose(True, "parakeet", final, only("local", "nemotron"))
    assert (choice.stream_engine, choice.final_engine) == ("whisper", "whisper")
    assert "streaming with whisper instead" in choice.warning


def test_nemotron_stands_in_when_the_final_engine_is_nemotron():
    choice = engines.choose(True, "parakeet", "nemotron", only("local", "nemotron"))
    assert (choice.stream_engine, choice.final_engine) == ("nemotron", "nemotron")


def test_without_streaming_only_the_final_engine_counts():
    choice = engines.choose(False, "parakeet", "nemotron", only("local"))
    assert (choice.final_engine, choice.error) == ("whisper", None)
    assert "stream_engine" not in choice.warning
    assert f"'talktype[local,nemotron] {SOURCE}" in choice.warning


def test_both_engines_missing_name_both_extras():
    choice = engines.choose(True, "parakeet", "nemotron", only("local"))
    assert (choice.stream_engine, choice.final_engine) == ("whisper", "whisper")
    assert len(choice.warning.splitlines()) == 3
    assert f"'talktype[local,parakeet,nemotron] {SOURCE}" in choice.warning


def test_installed_engines_need_no_warning():
    choice = engines.choose(True, "parakeet", None, only("local", "parakeet"))
    assert choice == engines.Choice("parakeet", "parakeet", None, None)
    assert engines.choose(False, "whisper", None, only("local")) == engines.Choice(
        "whisper", "whisper", None, None
    )


def test_the_command_keeps_the_extras_installed_already():
    choice = engines.choose(True, "parakeet", None, only("local", "server"))
    assert f"'talktype[local,parakeet,server] {SOURCE}" in choice.warning


def test_nothing_usable_is_an_error_with_the_command():
    choice = engines.choose(True, "parakeet", None, only("parakeet"))
    assert choice.warning is None
    assert choice.error.startswith("faster-whisper is not installed")
    assert f"Install with: uv tool install --force 'talktype[local,parakeet] {SOURCE}" in choice.error


def test_the_faster_whisper_message_is_uv_only():
    message = engines.whisper_missing(engines.install_command(["local"]))
    assert "uv tool install" in message
    assert "pip" not in message


@pytest.fixture
def imports(monkeypatch):
    """Make each extra's module importable (a stub) or missing (None)."""

    def set_modules(**present):
        for extra, module in engines.EXTRA_MODULE.items():
            stub = None
            if present.get(extra):
                stub = types.ModuleType(module)
                stub.__spec__ = importlib.machinery.ModuleSpec(module, None)
            monkeypatch.setitem(sys.modules, module, stub)

    return set_modules


def test_installed_follows_the_imports(imports):
    imports(local=True, nemotron=True)
    assert [e for e in engines.EXTRA_MODULE if engines.installed(e)] == ["local", "nemotron"]


def test_missing_parakeet_module_falls_back_without_exiting(imports):
    imports(local=True)
    choice = engines.choose(True, "parakeet", None)
    assert (choice.stream_engine, choice.final_engine, choice.error) == ("whisper", "whisper", None)
    assert f"'talktype[local,parakeet] {SOURCE}" in choice.warning


def test_an_imported_module_without_a_spec_counts_as_installed(monkeypatch):
    monkeypatch.setitem(sys.modules, "onnx_asr", types.ModuleType("onnx_asr"))
    assert engines.installed("parakeet")


@pytest.mark.parametrize("engine", ["parakeet", "nemotron"])
def test_loading_without_the_extra_names_the_full_command(monkeypatch, engine):
    module = importlib.import_module(f"talktype.{engine}")
    monkeypatch.setitem(sys.modules, engines.EXTRA_MODULE[engine], None)
    with pytest.raises(SystemExit) as stopped:
        module.Engine("/nowhere", 1) if engine == "nemotron" else module.load()
    message = str(stopped.value)
    assert f"needs the '{engine}' extra: uv tool install --force 'talktype[" in message
    assert message.endswith(SOURCE)


@pytest.mark.parametrize("final", ["whisper", "parakeet"])
def test_a_missing_final_engine_is_not_warned_about_while_nemotron_streams(final):
    # NemotronSession.finish() is the final pass; final_engine is never used.
    choice = engines.choose(True, "nemotron", final, only("local", "nemotron"))
    assert choice == engines.Choice("nemotron", final, None, None)


def test_a_final_engine_counts_again_once_nemotron_falls_back():
    choice = engines.choose(True, "nemotron", "parakeet", only("local"))
    assert (choice.stream_engine, choice.final_engine) == ("whisper", "whisper")
    assert "final_engine parakeet needs the 'parakeet' extra" in choice.warning
    assert "talktype[local,parakeet,nemotron]" in choice.warning


def test_an_engine_that_failed_to_load_falls_back_like_a_missing_extra():
    choice = engines.choose(True, "parakeet", None, only("local", "parakeet", "nemotron"),
                            failed={"parakeet": "No module named 'onnxruntime'"})
    assert (choice.stream_engine, choice.final_engine) == ("nemotron", "nemotron")
    assert (
        "stream_engine parakeet failed to load (No module named 'onnxruntime'); "
        "streaming with nemotron instead." in choice.warning
    )
    assert f"'talktype[local,parakeet,nemotron] {SOURCE}" in choice.warning


def test_nemotron_that_failed_to_load_makes_final_engine_count():
    choice = engines.choose(True, "nemotron", "parakeet", only("local", "nemotron"),
                            failed={"nemotron": "boom"})
    assert (choice.stream_engine, choice.final_engine) == ("whisper", "whisper")
    assert "final_engine parakeet needs the 'parakeet' extra" in choice.warning
    assert "stream_engine nemotron failed to load (boom)" in choice.warning


def test_whisper_hotwords_keep_whole_terms_while_they_fit(monkeypatch):
    # #72: faster-whisper would cut the hotwords mid-term at its limit.
    monkeypatch.setattr(engines, "WHISPER_HOTWORD_TOKENS", 3)
    terms = ["ONNX", "LiveKit", "Parakeet TDT", "Claude Code"]
    words = lambda s: len(s.split())  # noqa: E731 - one token per word
    assert engines.whisper_hotwords(terms, words) == ("ONNX LiveKit", 2)
    assert engines.whisper_hotwords([], words) == (None, 0)
    monkeypatch.setattr(engines, "WHISPER_HOTWORD_TOKENS", 1)
    assert engines.whisper_hotwords(["Parakeet TDT"], words) == (None, 0)
def test_whisper_hotwords_leave_room_for_history_and_text():
    # CodeRabbit on #79: hotwords at faster-whisper's own 223-token cut plus
    # a full history overflow the decoder's 448 positions.
    assert engines.WHISPER_HOTWORD_TOKENS == 60
    prompt = 1 + engines.WHISPER_HOTWORD_TOKENS + engines.WHISPER_HISTORY_TOKENS + 4
    assert prompt + engines.WHISPER_TEXT_TOKENS <= engines.WHISPER_MAX_TOKENS
URL = "https://api.openai.com/v1/audio/transcriptions"


def test_final_engine_api_with_a_url(monkeypatch):
    # #91: the final pass, retry and Nemotron's rescue go to the API.
    choice = engines.choose(
        True, "parakeet", "api", installed=lambda e: True, api_url=URL
    )
    assert (choice.stream_engine, choice.final_engine, choice.warning) == (
        "parakeet",
        "api",
        None,
    )


def test_final_engine_api_goes_with_nemotron_streaming():
    choice = engines.choose(
        True, "nemotron", "api", installed=lambda e: True, api_url=URL
    )
    assert (choice.stream_engine, choice.final_engine, choice.warning) == (
        "nemotron",
        "api",
        None,
    )


@pytest.mark.parametrize("stream_engine", ["nemotron", "parakeet"])
def test_final_engine_api_without_a_url_falls_back_to_whisper(stream_engine):
    choice = engines.choose(True, stream_engine, "api", installed=lambda e: True)
    assert choice.final_engine == "whisper"
    assert (
        choice.warning
        == "final_engine api needs transcription.api_url; final_engine whisper instead."
    )


def test_a_missing_stream_engine_may_fall_back_to_nemotron_with_api():
    # Nemotron has no final pass of another engine, but api retries and rescues.
    choice = engines.choose(
        True, "parakeet", "api", installed=lambda e: e != "parakeet", api_url=URL
    )
    assert (choice.stream_engine, choice.final_engine) == ("nemotron", "api")
    assert "api" not in choice.warning.split("Install with:")[1]


# Found by mutation testing (#107): each test kills a mutant that survived.

COMMAND = "uv tool install --force 'talktype[{}] @ git+https://github.com/ChristianGeng/talktype'"


def test_local_is_always_an_extra():
    # Whisper is loaded whatever the engines, so local is named even when
    # nothing is installed and no engine asks for it.
    assert engines.extras(["parakeet"], installed=lambda extra: False) == [
        "local",
        "parakeet",
    ]


def test_the_faster_whisper_message_in_full():
    assert engines.whisper_missing("CMD") == (
        "faster-whisper is not installed (the 'local' extra).\n"
        "Install with: CMD\n"
        "Or use --api to connect to a Whisper API server."
    )


def test_without_faster_whisper_the_choice_keeps_the_engines():
    # final_engine unset is the streaming engine, as when it runs.
    choice = engines.choose(True, "parakeet", None, only())
    assert choice == engines.Choice(
        "parakeet",
        "parakeet",
        None,
        engines.whisper_missing(COMMAND.format("local,parakeet")),
    )


def test_without_faster_whisper_nemotron_streaming_needs_no_final_extra():
    # Nemotron streams without a final pass of another engine, so
    # final_engine parakeet adds no extra to the command.
    choice = engines.choose(True, "nemotron", "parakeet", only("nemotron"))
    assert choice == engines.Choice(
        "nemotron",
        "parakeet",
        None,
        engines.whisper_missing(COMMAND.format("local,nemotron")),
    )


def test_a_failed_engine_skipped_on_the_way_is_named():
    choice = engines.choose(
        True, "parakeet", None, only("local", "nemotron"), failed={"nemotron": "boom"}
    )
    assert choice.stream_engine == "whisper"
    assert choice.warning.splitlines()[0] == (
        "stream_engine parakeet needs the 'parakeet' extra, which is not installed, "
        "nemotron failed to load (boom); streaming with whisper instead."
    )


def test_without_streaming_an_unset_final_engine_is_whisper():
    # Not the (unused) stream_engine.
    choice = engines.choose(False, "parakeet", None, only("local", "parakeet"))
    assert choice == engines.Choice("parakeet", "whisper", None, None)


def test_each_note_is_a_line_of_its_own():
    choice = engines.choose(True, "parakeet", "nemotron", only("local"))
    assert choice.warning == (
        "final_engine nemotron needs the 'nemotron' extra, which is not installed; "
        "final_engine whisper instead.\n"
        "stream_engine parakeet needs the 'parakeet' extra, which is not installed; "
        "streaming with whisper instead.\n"
        "Install with: " + COMMAND.format("local,parakeet,nemotron")
    )


def test_whisper_hotwords_count_the_leading_space_and_the_separators():
    # Counted as faster-whisper sends them, " " + terms joined by spaces; a
    # list of exactly the budget fits. With characters as tokens: 1 + 29 +
    # 1 + 29 = 60.
    budget = engines.WHISPER_HOTWORD_TOKENS
    assert budget == 60
    one = ["x" * (budget - 1)]
    assert engines.whisper_hotwords(one, len) == (one[0], 1)
    two = ["a" * 29, "b" * 29]
    assert engines.whisper_hotwords(two, len) == (" ".join(two), 2)
    assert engines.whisper_hotwords(["x" * budget], len) == (None, 0)


# --- openai-realtime (#126) ---

REALTIME = ("local", "realtime")


def test_openai_realtime_streams_with_the_extra_and_a_key():
    choice = engines.choose(True, "openai-realtime", None, only(*REALTIME), api_key=True)
    assert choice == ("openai-realtime", "whisper", None, None)


def test_openai_realtime_with_final_engine_api_needs_no_local_extra():
    choice = engines.choose(
        True, "openai-realtime", "api", only("realtime"), api_url="https://x/v1/audio/transcriptions", api_key=True
    )
    assert choice == ("openai-realtime", "api", None, None)


def test_openai_realtime_ignores_a_local_final_engine():
    # Its finish is the final pass, as for nemotron; retry is Whisper's.
    choice = engines.choose(True, "openai-realtime", "parakeet", only(*REALTIME), api_key=True)
    assert choice == ("openai-realtime", "whisper", None, None)


def test_openai_realtime_without_a_key_falls_back_and_says_why():
    choice = engines.choose(True, "openai-realtime", None, only(*REALTIME, "nemotron"))
    assert (choice.stream_engine, choice.error) == ("nemotron", None)
    assert choice.warning == (
        "stream_engine openai-realtime needs an API key (transcription.api_key_env set and not empty, or api_key_command); "
        "streaming with nemotron instead."
    )


def test_openai_realtime_without_the_extra_names_the_install_command():
    choice = engines.choose(True, "openai-realtime", None, only("local"), api_key=True)
    assert choice.stream_engine == "whisper"
    assert "stream_engine openai-realtime needs the 'realtime' extra" in choice.warning
    assert choice.warning.endswith(f"Install with: uv tool install --force 'talktype[local,realtime] {SOURCE}")


def test_without_faster_whisper_openai_realtime_needs_final_engine_api():
    choice = engines.choose(True, "openai-realtime", None, only("realtime"), api_key=True)
    assert choice.error.startswith("faster-whisper is not installed")


def test_without_faster_whisper_or_a_key_the_error_says_both():
    choice = engines.choose(
        True, "openai-realtime", "api", only("realtime"), api_url="https://x/v1/audio/transcriptions"
    )
    assert choice.error.startswith(
        "stream_engine openai-realtime needs an API key (transcription.api_key_env set and not empty, or api_key_command).\n"
        "faster-whisper is not installed"
    )
    assert f"'talktype[local,realtime] {SOURCE}" in choice.error


def test_openai_realtime_with_api_but_no_url_needs_local_whisper():
    choice = engines.choose(True, "openai-realtime", "api", only(*REALTIME), api_key=True)
    assert choice.stream_engine == "openai-realtime" and choice.final_engine == "whisper"
    assert "final_engine api needs transcription.api_url" in choice.warning


def test_openai_realtime_is_a_stream_engine_only():
    assert "openai-realtime" in engines.ENGINES
    assert "openai-realtime" not in engines.FINAL_ENGINES


def test_the_cloud_install_command_leaves_out_local():
    assert engines.extras(["openai-realtime"], only(), local=False) == ["realtime"]
    assert engines.extras(["openai-realtime"], only()) == ["local", "realtime"]


def test_openai_realtime_without_extra_and_key_names_both():
    choice = engines.choose(True, "openai-realtime", None, only("local"))
    assert (
        "stream_engine openai-realtime needs the 'realtime' extra, which is not installed, "
        "and an API key" in choice.warning
    )


def test_a_realtime_client_that_failed_to_load_says_so_also_without_a_key():
    choice = engines.choose(True, "openai-realtime", None, only(*REALTIME), failed={"openai-realtime": "boom"})
    assert "stream_engine openai-realtime failed to load (boom)" in choice.warning


# --- mistral-realtime (#132): the same rules as openai-realtime ---


def test_mistral_realtime_streams_with_the_realtime_extra_and_a_key():
    choice = engines.choose(True, "mistral-realtime", None, only(*REALTIME), api_key=True)
    assert choice == ("mistral-realtime", "whisper", None, None)


def test_mistral_realtime_with_final_engine_api_needs_no_local_extra():
    choice = engines.choose(
        True, "mistral-realtime", "api", only("realtime"),
        api_url="https://api.mistral.ai/v1/audio/transcriptions", api_key=True,
    )
    assert choice == ("mistral-realtime", "api", None, None)


def test_mistral_realtime_without_a_key_falls_back_and_says_why():
    choice = engines.choose(True, "mistral-realtime", None, only(*REALTIME))
    assert choice.stream_engine == "whisper"
    assert choice.warning.startswith("stream_engine mistral-realtime needs an API key")


def test_mistral_realtime_without_the_extra_names_the_install_command():
    choice = engines.choose(True, "mistral-realtime", None, only("local"), api_key=True)
    assert "stream_engine mistral-realtime needs the 'realtime' extra" in choice.warning
    assert choice.warning.endswith(f"Install with: uv tool install --force 'talktype[local,realtime] {SOURCE}")


def test_without_faster_whisper_or_a_key_the_mistral_error_says_both():
    choice = engines.choose(
        True, "mistral-realtime", "api", only("realtime"), api_url="https://api.mistral.ai/v1/audio/transcriptions"
    )
    assert choice.error.startswith("stream_engine mistral-realtime needs an API key")
    assert "\nfaster-whisper is not installed" in choice.error


def test_mistral_realtime_is_a_cloud_stream_engine_only():
    assert "mistral-realtime" in engines.ENGINES and "mistral-realtime" in engines.CLOUD
    assert "mistral-realtime" not in engines.FINAL_ENGINES
    assert engines.extras(["mistral-realtime"], only(), local=False) == ["realtime"]


# --- a broken model is no install problem (#118) ---------------------------

BROKEN = engines.ModelFailure(
    "Could not load the Nemotron model in /hf/snapshots/abc: Protobuf parsing failed."
    " Remove /hf to download it again."
)


@pytest.mark.parametrize("stream", [True, False])
def test_a_broken_model_gets_no_install_command(stream):
    """Reinstalling the extra doesn't touch the Hugging Face cache."""
    args = (stream, "nemotron", None if stream else "nemotron")
    choice = engines.choose(*args, only("local", "nemotron"), failed={"nemotron": BROKEN})
    assert choice.stream_engine == "whisper" or not stream
    assert choice.final_engine == "whisper"
    assert f"failed to load ({BROKEN})" in choice.warning
    assert "Install with" not in choice.warning
    assert "Remove /hf to download it again." in choice.warning


def test_an_engine_failing_to_import_still_gets_the_install_command():
    choice = engines.choose(
        True, "nemotron", None, only("local", "nemotron"),
        failed={"nemotron": "libonnxruntime-genai.so: cannot open shared object file"},
    )
    assert "Install with: " in choice.warning


def test_a_broken_model_beside_a_missing_extra_keeps_the_install_command():
    choice = engines.choose(
        True, "parakeet", None, only("local", "nemotron"), failed={"nemotron": BROKEN}
    )
    assert choice.stream_engine == "whisper"
    assert choice.warning.splitlines()[0] == (
        f"stream_engine parakeet needs the 'parakeet' extra, which is not installed, "
        f"nemotron failed to load ({BROKEN}); streaming with whisper instead."
    )
    assert choice.warning.endswith(COMMAND.format("local,parakeet,nemotron"))


def test_a_broken_model_skipped_on_the_way_adds_no_install_command():
    # parakeet failed to import (install), nemotron's model is broken.
    choice = engines.choose(
        True, "nemotron", None, only("local", "parakeet", "nemotron"),
        failed={"nemotron": BROKEN, "parakeet": "No module named 'onnxruntime'"},
    )
    assert choice.stream_engine == "whisper"
    assert "Install with: " in choice.warning  # for parakeet
    only_model = engines.choose(
        True, "nemotron", None, only("local", "parakeet", "nemotron"),
        failed={"nemotron": BROKEN},
    )
    assert only_model.stream_engine == "parakeet"
    assert "Install with" not in only_model.warning


def test_a_model_failure_is_still_a_string():
    """capabilities and the warning format it like any other reason."""
    assert BROKEN == str(BROKEN) and f"({BROKEN})".startswith("(Could not load")
    assert issubclass(engines.ModelError, SystemExit)
