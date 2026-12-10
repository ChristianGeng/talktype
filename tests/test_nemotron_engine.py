"""nemotron.py against a fake onnxruntime-genai (#105).

The real model is a 790 MB download, so the engine load, the lead-in chunk,
the chunking, the decoding and flush() ran only with it. The fake below
has the calls nemotron.py makes, with the behaviour of onnxruntime-genai
0.20 measured on the real model:

- `StreamingProcessor.process()` returns None until it has a whole chunk,
  then the decoder's inputs; `flush()` returns inputs for what it holds.
- `Generator.get_next_tokens()` returns an empty array on the last step.
- The tokenizer stream decodes "▁" as " " and a language tag such as
  "<en-US>" as one token, written as it is.
- `og.Config` raises RuntimeError for a directory without a model.

Each decoded chunk's tokens come from a script: entry 0 is the lead-in
chunk Stream decodes on creation, entry 1 the first chunk of audio.
"""

import json
import sys
import types

import numpy as np
import pytest

from talktype import engines
from talktype import nemotron

CHUNK = 4  # samples per chunk; the real model has 8960 (560 ms)


class Log:
    """What the fake was asked to do."""

    def __init__(self):
        self.config_dir = None
        self.cleared = False
        self.overlays = []
        self.options = {}
        self.runtime = {}
        self.processed = []  # audio handed to process(), call by call
        self.decoded = []  # samples of each decoded chunk, in order
        self.flushed = 0


def fake_og(script, fail=None):
    """An onnxruntime_genai module that decodes `script` chunk by chunk."""
    log = Log()
    vocab = sorted({token for tokens in script for token in tokens})
    ids = {token: i for i, token in enumerate(vocab)}

    class Config:
        def __init__(self, model_dir):
            if fail:
                raise RuntimeError(fail)
            log.config_dir = model_dir

        def clear_providers(self):
            log.cleared = True

        def overlay(self, text):
            log.overlays.append(json.loads(text))

    class Model:
        def __init__(self, config):
            assert isinstance(config, Config)

    class TokenizerStream:
        def decode(self, token):
            return vocab[token].replace("▁", " ")

    class Tokenizer:
        def __init__(self, model):
            assert isinstance(model, Model)

        def create_stream(self):
            return TokenizerStream()

    class Inputs:
        def __init__(self, samples):
            self.index = len(log.decoded)
            log.decoded.append(samples)

    class StreamingProcessor:
        def __init__(self, model):
            self.held = np.zeros(0, dtype=np.float32)

        def set_option(self, name, value):
            log.options[name] = value

        def process(self, audio):
            assert audio.dtype == np.float32
            log.processed.append(audio.copy())
            self.held = np.concatenate([self.held, audio])
            if len(self.held) < CHUNK:
                return None
            chunk, self.held = self.held[:CHUNK], self.held[CHUNK:]
            return Inputs(chunk)

        def flush(self):
            log.flushed += 1
            if not len(self.held):
                return None
            rest, self.held = self.held, np.zeros(0, dtype=np.float32)
            return Inputs(rest)

    class GeneratorParams:
        def __init__(self, model):
            pass

    class Generator:
        def __init__(self, model, params):
            self.steps = []

        def set_runtime_option(self, name, value):
            log.runtime[name] = value

        def set_inputs(self, inputs):
            tokens = script[inputs.index] if inputs.index < len(script) else []
            self.steps = [[ids[token]] for token in tokens] + [[]]

        def is_done(self):
            return not self.steps

        def generate_next_token(self):
            self.next = self.steps.pop(0)

        def get_next_tokens(self):
            return np.array(self.next, dtype=np.int32)

    og = types.ModuleType("onnxruntime_genai")
    for cls in (
        Config,
        Model,
        Tokenizer,
        StreamingProcessor,
        GeneratorParams,
        Generator,
    ):
        setattr(og, cls.__name__, cls)
    return og, log


@pytest.fixture
def model_dir(tmp_path):
    (tmp_path / "genai_config.json").write_text(
        json.dumps({"model": {"chunk_samples": CHUNK}})
    )
    return str(tmp_path)


@pytest.fixture
def engine(monkeypatch, model_dir):
    """engine(script) -> (Engine, Log), the Engine loaded through the fake."""

    def make(script=(), threads=4, fail=None):
        og, log = fake_og(list(script), fail)
        monkeypatch.setitem(sys.modules, "onnxruntime_genai", og)
        return nemotron.Engine(model_dir, threads), log

    return make


# --- loading ---------------------------------------------------------------


def test_engine_runs_on_the_cpu_with_its_threads_for_every_part(engine, model_dir):
    loaded, log = engine(threads=3)
    assert log.config_dir == model_dir
    assert log.cleared
    options = {"intra_op_num_threads": 3, "inter_op_num_threads": 1}
    assert log.overlays == [
        {
            "model": {
                part: {"session_options": options}
                for part in ("encoder", "decoder", "joiner")
            }
        }
    ]
    assert loaded.chunk_samples == CHUNK


def test_no_thread_count_keeps_onnxruntime_s_own(engine):
    _, log = engine(threads=0)
    assert log.cleared
    assert log.overlays == []


def test_load_downloads_the_model_files_and_uses_4_threads(monkeypatch, model_dir):
    calls = []
    hub = types.ModuleType("huggingface_hub")

    def snapshot_download(repo, allow_patterns):
        calls.append((repo, allow_patterns))
        return model_dir

    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    og, log = fake_og([])
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", og)

    loaded = nemotron.load()
    assert calls == [
        (nemotron.DEFAULT_MODEL, ["*.json", "*.onnx", "*.onnx.data", "vocab.txt"])
    ]
    assert isinstance(loaded, nemotron.Engine)
    assert (
        log.overlays[0]["model"]["encoder"]["session_options"]["intra_op_num_threads"]
        == 4
    )


def test_a_missing_extra_exits_with_the_install_command(monkeypatch, model_dir):
    # None in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", None)
    with pytest.raises(SystemExit) as stopped:
        nemotron.Engine(model_dir, 4)
    message = str(stopped.value)
    assert "needs the 'nemotron' extra" in message
    command = message.split(": ", 1)[1]
    assert command == engines.install_command(engines.extras(["nemotron"]))
    assert command.startswith("uv tool install --force 'talktype[")
    assert "nemotron" in command.split("[")[1].split("]")[0].split(",")


def test_a_broken_model_exits_naming_the_model_and_the_error(engine, model_dir):
    # As SystemExit, load_engines() falls back to another engine with a
    # warning; a RuntimeError ended TalkType with a traceback.
    with pytest.raises(SystemExit) as stopped:
        engine(fail="Error opening genai_config.json")
    message = str(stopped.value)
    assert model_dir in message
    assert "Error opening genai_config.json" in message
    assert len(message.splitlines()) == 1  # load_engines() shows the first line


def test_an_incomplete_onnxruntime_genai_exits_too(monkeypatch, model_dir):
    # Importable, but without the API nemotron.py calls (a partial install).
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", types.ModuleType("onnxruntime_genai"))
    with pytest.raises(SystemExit, match="Could not load the Nemotron model.*Config"):
        nemotron.Engine(model_dir, 4)


@pytest.mark.parametrize(
    "config",
    [
        {"model": {}},
        {"model": {"chunk_samples": 0}},  # feed() would never finish
        {"model": {"chunk_samples": -1}},
        {"model": {"chunk_samples": 1.5}},
        {"model": {"chunk_samples": "8960"}},
        {"model": []},  # TypeError, not KeyError
        [],
    ],
)
def test_a_model_without_a_usable_chunk_size_exits_too(engine, model_dir, tmp_path, config):
    (tmp_path / "genai_config.json").write_text(json.dumps(config))
    with pytest.raises(SystemExit, match="Could not load the Nemotron model"):
        engine()


def test_a_failed_download_exits_naming_the_model(monkeypatch):
    # Offline on first use: talktype falls back instead of a traceback.
    hub = types.ModuleType("huggingface_hub")

    def snapshot_download(repo, allow_patterns):
        raise OSError("Cannot reach huggingface.co")

    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    with pytest.raises(SystemExit) as stopped:
        nemotron.load("someone/model")
    assert str(stopped.value) == (
        "Could not download the Nemotron model someone/model: Cannot reach huggingface.co"
    )


# --- the stream ------------------------------------------------------------


def test_stream_turns_off_vad_and_passes_the_language_slot(engine):
    loaded, log = engine()
    nemotron.Stream(loaded, "de-DE")
    assert log.options == {"use_vad": "false"}
    assert log.runtime == {"lang_id": "9"}


def test_no_language_asks_for_auto_detect(engine):
    loaded, log = engine()
    nemotron.Stream(loaded, None)
    assert log.runtime == {"lang_id": str(nemotron.AUTO)}


def test_a_chunk_of_silence_is_decoded_first_and_its_text_dropped(engine):
    loaded, log = engine([["▁uh", "▁"], ["▁Hello"]])
    stream = nemotron.Stream(loaded, "en")
    assert len(log.decoded) == 1
    np.testing.assert_array_equal(log.decoded[0], np.zeros(CHUNK, np.float32))
    assert stream.feed(np.ones(CHUNK)) == " Hello"


def test_feed_decodes_whole_chunks_and_buffers_the_rest(engine):
    loaded, log = engine([[], ["▁one"], ["▁two"], ["▁three"]])
    stream = nemotron.Stream(loaded, "en")
    audio = np.arange(1, 11, dtype=np.float64)  # 2.5 chunks, not float32

    assert stream.feed(audio[:, None]) == " one two"  # (n, 1) as recorded
    assert stream.buffered == 2
    assert stream.feed(np.zeros(0)) == ""
    assert stream.buffered == 2
    assert stream.feed(np.array([11.0, 12.0])) == " three"
    assert stream.buffered == 0
    # Every call hands the processor exactly one chunk, the audio in order.
    assert [len(audio) for audio in log.processed] == [CHUNK] * 4
    np.testing.assert_array_equal(np.concatenate(log.decoded[1:]), np.arange(1, 13))


def test_a_language_tag_is_stripped_within_a_chunk(engine):
    loaded, _ = engine([[], ["<de-DE>", "▁Hallo", "▁", "<en-US>", "▁world"]])
    stream = nemotron.Stream(loaded, None)
    assert stream.feed(np.ones(CHUNK)) == " Hallo world"


def test_the_space_before_a_tag_in_the_previous_chunk_is_stripped(engine):
    # "▁" and the tag are two tokens; a chunk boundary between them used to
    # leave two spaces, as strip_tags saw the space and the tag apart.
    script = [[], ["▁I", "▁placed", ".", "▁"], ["<en-US>", "▁My", "▁work"]]
    loaded, _ = engine(script)
    stream = nemotron.Stream(loaded, None)
    text = stream.feed(np.ones(CHUNK)) + stream.feed(np.ones(CHUNK)) + stream.flush()
    whole = "".join(token.replace("▁", " ") for tokens in script for token in tokens)
    assert text == nemotron.strip_tags(whole) == " I placed. My work"


def test_trailing_space_is_written_with_the_next_words_or_at_flush(engine):
    loaded, _ = engine([[], ["▁Yes", "▁"], [], ["no", "▁"]])
    stream = nemotron.Stream(loaded, None)
    assert stream.feed(np.ones(CHUNK)) == " Yes"
    assert stream.feed(np.ones(CHUNK)) == ""
    assert stream.feed(np.ones(CHUNK)) == " no"
    assert stream.flush() == " "


def test_flush_decodes_the_buffered_rest(engine):
    loaded, log = engine([[], ["▁first"], ["▁last"]])
    stream = nemotron.Stream(loaded, "en")
    assert stream.feed(np.full(CHUNK + 3, 0.5)) == " first"
    assert stream.flush() == " last"
    assert stream.buffered == 0
    assert log.flushed == 1
    np.testing.assert_array_equal(log.decoded[2], np.full(3, 0.5, np.float32))


def test_flush_with_nothing_buffered_still_flushes_the_processor(engine):
    loaded, log = engine([[], ["▁done"]])
    stream = nemotron.Stream(loaded, "en")
    assert stream.feed(np.ones(CHUNK)) == " done"
    assert stream.flush() == ""
    assert log.flushed == 1
    assert len(log.processed) == 2  # the lead-in and the chunk, no empty rest


def test_transcribe_is_feed_and_flush_stripped(engine):
    loaded, log = engine([["▁noise"], ["<en-US>", "▁Good"], ["▁morning", "."]])
    assert nemotron.transcribe(loaded, np.ones(CHUNK + 1), "en") == "Good morning."
    assert log.runtime == {"lang_id": "0"}
    assert log.flushed == 1


# --- what a broken model tells the user (#118) ------------------------------


def test_a_broken_model_says_which_directory_to_remove(engine, model_dir):
    with pytest.raises(engines.ModelError) as stopped:
        engine(fail="Error opening genai_config.json")
    message = str(stopped.value)
    assert message == (
        f"Could not load the Nemotron model in {model_dir}: "
        f"Error opening genai_config.json. Remove {model_dir} to download it again."
    )
    assert "uv tool install" not in message


def test_a_multi_line_error_keeps_the_advice_on_the_first_line(engine):
    # load_engines() shows only the first line of the reason.
    with pytest.raises(engines.ModelError) as stopped:
        engine(fail="Load model failed:\n  details on line two")
    assert len(str(stopped.value).splitlines()) == 1
    assert "to download it again." in str(stopped.value)


@pytest.mark.parametrize(
    "model_dir, cache",
    [
        (
            "/home/u/.cache/huggingface/hub/models--org--nemo/snapshots/0123abc",
            "/home/u/.cache/huggingface/hub/models--org--nemo",
        ),
        ("/opt/models/nemotron", "/opt/models/nemotron"),  # not from the cache
    ],
)
def test_the_whole_cached_repository_is_removed(model_dir, cache):
    """The snapshot only links to the blobs; the next download would link
    the same broken ones again."""
    assert nemotron.cache_dir(model_dir) == cache


def test_an_incomplete_onnxruntime_genai_is_an_install_problem(monkeypatch, model_dir):
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", types.ModuleType("onnxruntime_genai"))
    with pytest.raises(SystemExit) as stopped:
        nemotron.Engine(model_dir, 4)
    assert not isinstance(stopped.value, engines.ModelError)


def test_a_failed_download_is_a_model_problem(monkeypatch):
    hub = types.ModuleType("huggingface_hub")

    def snapshot_download(repo, allow_patterns):
        raise OSError("Cannot reach huggingface.co")

    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    with pytest.raises(engines.ModelError):
        nemotron.load("someone/model")


def test_an_error_ending_in_a_period_gets_no_second_one(engine):
    with pytest.raises(engines.ModelError) as stopped:
        engine(fail="Protobuf parsing failed.")
    assert "Protobuf parsing failed. Remove " in str(stopped.value)
    assert ".." not in str(stopped.value)
