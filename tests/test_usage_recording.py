"""The app counts each dictation in the usage file (#138).

conftest points usage.usage_file at a temporary file (the fixture
usage_file_of_the_test); the dictations run through the fakes of the
other session tests, so no audio and no network.
"""

import io
import json
import os
import sys

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_final_api import URL, Response, api  # noqa: E402,F401
from test_nemotron_pending import LOUD, QUIET, PendingHistory, run  # noqa: E402,F401
from test_realtime_session import EMPTY_COMMIT, turn  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import add_audio, env  # noqa: E402,F401

from talktype import capabilities, usage  # noqa: E402
import talktype.app as t  # noqa: E402


def records(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def quiet(monkeypatch):
    monkeypatch.setattr(t, "history", PendingHistory())
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)


def test_a_cloud_stream_counts_the_seconds_it_sent(
    realtime_api, usage_file_of_the_test, monkeypatch
):  # noqa: F811
    monkeypatch.setattr(t, "active_profile", None)
    realtime_api.env.config.stream_engine = "openai-realtime"
    realtime_api.env.config.language = None
    session = t.RealtimeSession()
    for _ in range(5):
        add_audio(0.1)
    realtime_api.conn.push(*turn("a", "Hello"))
    realtime_api.conn.at_commit = [EMPTY_COMMIT]
    t.transcribe_and_paste(LOUD, session)
    (line,) = records(usage_file_of_the_test)
    assert line["kind"] == "stream"
    assert line["engine"] == "openai-realtime" and line["provider"] == "openai"
    assert line["model"] == "gpt-4o-mini-transcribe"
    # What went out (0.5 s), not the recording passed in (2 s).
    assert line["seconds"] == pytest.approx(0.5, abs=0.01)
    assert line["usd_per_min"] == 0.003
    assert set(line) == {
        "time",
        "kind",
        "engine",
        "provider",
        "model",
        "language",
        "seconds",
        "usd_per_min",
        "price",
        "profile",
    }  # no key, no text
    assert line["profile"] == "none"  # no profile active


def test_the_active_profile_is_in_the_record(
    realtime_api, usage_file_of_the_test, monkeypatch
):  # noqa: F811
    monkeypatch.setattr(t, "active_profile", "mixed/nemotron-openai")
    realtime_api.env.config.stream_engine = "openai-realtime"
    session = t.RealtimeSession()
    add_audio(0.1)
    realtime_api.conn.at_commit = [EMPTY_COMMIT]
    t.transcribe_and_paste(LOUD, session)
    (line,) = records(usage_file_of_the_test)
    assert line["profile"] == "mixed/nemotron-openai"


def test_a_config_price_reaches_the_record(realtime_api, usage_file_of_the_test):  # noqa: F811
    realtime_api.env.config.stream_engine = "openai-realtime"
    realtime_api.env.config.cost_per_min = {"openai-realtime": 0.05}
    session = t.RealtimeSession()
    add_audio(0.1)
    realtime_api.conn.at_commit = [EMPTY_COMMIT]
    t.transcribe_and_paste(LOUD, session)
    (line,) = records(usage_file_of_the_test)
    assert (line["usd_per_min"], line["price"]) == (0.05, "config")


def test_a_local_dictation_is_free(env, monkeypatch, usage_file_of_the_test):  # noqa: F811
    class Whisper:
        def transcribe(self, audio, **kw):
            import argparse

            return [argparse.Namespace(text=" local words")], None

    monkeypatch.setattr(t, "whisper_model", Whisper())
    monkeypatch.setattr(t, "hotwords", None, raising=False)
    quiet(monkeypatch)
    t.transcribe_and_paste(LOUD)
    (line,) = records(usage_file_of_the_test)
    assert (line["kind"], line["engine"], line["provider"], line["usd_per_min"]) == (
        "final",
        "whisper",
        "local",
        0.0,
    )
    assert line["seconds"] == 2.0


def test_local_streaming_and_the_api_final_pass_are_counted_apart(
    api,
    env,
    monkeypatch,
    usage_file_of_the_test,  # noqa: F811
):
    env.config.stream_engine = "whisper"
    quiet(monkeypatch)
    t.transcribe_and_paste(LOUD)  # the final pass goes to the API
    t.record_dictation(LOUD, object())  # what a local StreamingSession counts
    lines = records(usage_file_of_the_test)
    assert [(r["kind"], r["engine"]) for r in lines] == [
        ("final", "openai-api"),
        ("stream", "whisper"),
    ]
    assert lines[0]["model"] == "gpt-4o-transcribe" and lines[0]["usd_per_min"] == 0.006
    assert lines[0]["seconds"] == 2.0


def test_the_retry_counts_as_retry(run, api, env, monkeypatch, usage_file_of_the_test):  # noqa: F811
    api.answer = ""
    run(LOUD)  # Nemotron heard nothing, the API answered nothing: kept
    api.answer = "second try"
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    kinds = [(r["kind"], r["engine"]) for r in records(usage_file_of_the_test)]
    assert kinds[-1] == ("retry", "openai-api")
    assert ("final", "openai-api") in kinds


def test_a_refused_api_request_is_not_counted(
    api, env, monkeypatch, usage_file_of_the_test
):  # noqa: F811
    failed = Response("")
    failed.status_code = 500
    monkeypatch.setattr(t.requests, "post", lambda *a, **k: failed)
    with pytest.raises(RuntimeError):
        t.transcribe_api(t.to_wav(LOUD))
    assert records(usage_file_of_the_test) == []


def test_deepgram_api_requests_are_counted(env, monkeypatch, usage_file_of_the_test):  # noqa: F811
    from talktype import apikey

    env.config.api = None
    env.config.api_url = "https://api.deepgram.com/v1/listen"
    env.config.api_model = None
    env.config.language = "de"
    env.config.api_vocabulary = False
    monkeypatch.setenv("TT_DG", "dg-key")
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_DG"))
    answer = Response("")
    answer.text = json.dumps(
        {"results": {"channels": [{"alternatives": [{"transcript": "hallo"}]}]}}
    )
    monkeypatch.setattr(t.requests, "post", lambda *a, **k: answer)
    assert t.transcribe_api(t.to_wav(LOUD), kind="retry") == "hallo"
    (line,) = records(usage_file_of_the_test)
    assert (line["kind"], line["engine"], line["model"], line["usd_per_min"]) == (
        "retry",
        "deepgram-api",
        "nova-3",
        0.0043,
    )


def test_a_usage_file_that_cannot_be_written_does_not_stop_the_dictation(
    env,
    monkeypatch,
    capsys,  # noqa: F811
):
    def broken(entry, path=None):
        raise PermissionError("read-only")

    monkeypatch.setattr(usage, "append", broken)
    t.record_usage("final", capabilities.ENTRIES["whisper"], 2.0)
    assert "usage not recorded: PermissionError" in capsys.readouterr().out


def test_wav_seconds_reads_the_length_and_keeps_the_position():
    wav = t.to_wav(LOUD)
    wav.seek(10)
    assert t.wav_seconds(wav) == 2.0
    assert wav.tell() == 10
    assert t.wav_seconds(io.BytesIO(b"not a wav")) == 0.0


@pytest.mark.parametrize(
    "file_config, message",
    [
        ({"cost_per_min": {"openai-api": "cheap"}}, "cost_per_min.openai-api"),
        ({"usage": {"low_balance": {"deepgram": -1}}}, "usage.low_balance.deepgram"),
    ],
)
def test_bad_prices_and_usage_settings_stop_the_start(
    monkeypatch, capsys, file_config, message
):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(t, "load_config_file", lambda: file_config)
    with pytest.raises(SystemExit):
        t.parse_args()
    assert message in capsys.readouterr().out


def test_the_config_prices_and_usage_settings_reach_the_app(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {
            "cost_per_min": {"openai-api": 0.01},
            "usage": {"low_balance": {"deepgram": 5}},
        },
    )
    args = t.parse_args()
    assert args.cost_per_min == {"openai-api": 0.01}
    assert args.usage == {"low_balance": {"deepgram": 5.0}}


def test_the_start_checks_the_balance_after_the_banner():
    import inspect

    source = inspect.getsource(t.main)
    assert (
        source.index("print_banner(")
        < source.index("usage.warn_at_start(")
        < source.index("load_whisper_model()")
    )


# Review findings on #143


class LocalWhisper:
    def transcribe(self, audio, **kw):
        import argparse

        return [argparse.Namespace(text=" local words")], None


def test_a_local_retry_is_counted(env, monkeypatch, usage_file_of_the_test):  # noqa: F811
    quiet(monkeypatch)
    t.history.pending = t.to_wav(LOUD).read()
    monkeypatch.setattr(t, "whisper_model", LocalWhisper())
    monkeypatch.setattr(t, "hotwords", None, raising=False)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "get_active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    (line,) = records(usage_file_of_the_test)
    assert (line["kind"], line["engine"], line["usd_per_min"]) == (
        "retry",
        "whisper",
        0.0,
    )
    assert line["seconds"] == pytest.approx(2.0, abs=0.01)


@pytest.mark.parametrize("audio", [QUIET, LOUD[: t.SAMPLE_RATE // 4]])
def test_a_silent_or_short_local_take_is_not_counted(
    env,
    monkeypatch,
    usage_file_of_the_test,
    audio,  # noqa: F811
):
    monkeypatch.setattr(t, "whisper_model", LocalWhisper())
    quiet(monkeypatch)
    t.transcribe_and_paste(audio)
    assert records(usage_file_of_the_test) == []


def test_whisper_after_a_failed_api_final_pass_is_counted(
    api,
    env,
    monkeypatch,
    usage_file_of_the_test,  # noqa: F811
):
    def down(*a, **kw):
        raise ConnectionError("no network")

    env.config.stream = False
    monkeypatch.setattr(t.requests, "post", down)
    monkeypatch.setattr(t, "whisper_model", LocalWhisper())
    monkeypatch.setattr(t, "hotwords", None, raising=False)
    quiet(monkeypatch)
    t.transcribe_and_paste(LOUD)
    assert [(r["kind"], r["engine"]) for r in records(usage_file_of_the_test)] == [
        ("final", "whisper")
    ]


def test_a_stream_failing_inside_a_backlog_counts_what_went_out(env):  # noqa: F811
    from talktype import realtime

    session = t.RealtimeSession.__new__(t.RealtimeSession)
    session._fed, session.seconds_sent, session.failure = 0, 0.0, None
    session._resampler = realtime.Resampler(t.SAMPLE_RATE, session.RATE)
    session._appends = lambda pcm: ["a", "b", "c", "d"]
    session._sent = lambda seconds: None

    class Conn:
        sent = 0

        def send(self, event):
            self.sent += 1
            if self.sent == 2:
                session.failure = "gone"

    session._conn = Conn()
    add_audio(1.0)
    session._send_new()
    # Two of four messages of about a second of audio went out.
    assert session.seconds_sent == pytest.approx(0.5, abs=0.01)
