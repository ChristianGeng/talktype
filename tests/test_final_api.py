"""Stream locally, use the API for retry and the end (#91)."""

import argparse
import os
import sys

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_nemotron_pending import LOUD, QUIET, PendingHistory, no_speech, run  # noqa: E402,F401
from test_replacements_session import ChunkStream, env  # noqa: E402,F401

from talktype import apikey  # noqa: E402
import talktype.app as t  # noqa: E402

URL = "https://api.openai.com/v1/audio/transcriptions"
SECRET = "sk-test-0123456789"


class Response:
    status_code = 200

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return {"text": self.text}


@pytest.fixture
def api(env, monkeypatch):  # noqa: F811
    """final_engine api with a fake OpenAI endpoint; returns what it received."""
    env.config.final_engine = "api"
    env.config.api_url = URL
    env.config.api_model = "gpt-4o-transcribe"
    env.config.api = None
    monkeypatch.setenv("TT_TEST_KEY", SECRET)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_TEST_KEY"))
    calls = argparse.Namespace(requests=[], answer="hello from the API")

    def post(url, files, data, timeout, auth=None):
        request = argparse.Namespace(headers={})
        if auth:
            auth(request)
        calls.requests.append((url, data, request.headers))
        return Response(calls.answer)

    monkeypatch.setattr(t.requests, "post", post)
    return calls


def test_nemotron_hearing_no_words_asks_the_api(run, api, env):  # noqa: F811
    result = run(LOUD)  # Nemotron decodes nothing
    assert len(api.requests) == 1
    url, data, headers = api.requests[0]
    assert url == URL and data["model"] == "gpt-4o-transcribe"
    assert headers == {"Authorization": f"Bearer {SECRET}"}
    assert env.written == [(" hello from the API", "kitty")]  # the session's route
    assert env.pasted == []
    assert result.history.pending is None  # written: nothing left to retry
    assert no_speech(result.shown) == []


def test_nemotron_with_words_makes_no_api_call(run, api, env):  # noqa: F811
    run(LOUD, [" hello world"])
    assert api.requests == []


def test_silence_makes_no_api_call(run, api, env):  # noqa: F811
    result = run(QUIET)
    assert api.requests == []
    assert no_speech(result.shown)[0].startswith("too quiet")


def test_an_empty_api_answer_keeps_the_recording_for_retry(run, api, env):  # noqa: F811
    api.answer = ""
    result = run(LOUD)
    assert len(api.requests) == 1
    assert result.history.pending is not None
    assert env.pasted == []


def test_retry_goes_to_the_api(run, api, env, monkeypatch):  # noqa: F811
    api.answer = ""
    result = run(LOUD)  # kept for retry
    api.answer = "second try"
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert len(api.requests) == 2
    assert env.pasted == [" second try"]
    assert result.history.pending is None


@pytest.mark.parametrize("engine", ["whisper", "parakeet"])
def test_the_final_pass_after_whisper_or_parakeet_streaming_goes_to_the_api(
    api, env, monkeypatch, engine
):
    env.config.stream_engine = engine
    monkeypatch.setattr(t, "history", PendingHistory())
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    api.answer = "hello world again"
    t.transcribe_and_paste(LOUD)  # no streaming session: the final pass alone
    assert len(api.requests) == 1
    assert env.pasted == [" hello world again"]


def test_the_api_url_is_read_without_mode_api(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {
            "transcription": {"mode": "local", "final_engine": "api", "api_url": URL}
        },
    )
    args = t.parse_args()
    assert args.api is None and args.api_url == URL and args.final_engine == "api"


@pytest.mark.parametrize(
    "engine, line",
    [
        ("nemotron", f"Retry and recordings Nemotron heard no words in: API gpt-4o-transcribe ({URL})"),
        ("parakeet", f"Final pass and retry: API gpt-4o-transcribe ({URL})"),
    ],
)
def test_the_start_up_lines_say_what_goes_to_the_api(api, env, capsys, engine, line):
    env.config.stream = True
    env.config.stream_engine = engine
    env.config.stream_interval = 1.0
    t.print_banner()
    assert line in capsys.readouterr().out


def test_mode_api_is_unchanged(api, env):
    env.config.api = URL
    env.config.final_engine = "whisper"
    assert t.uses_api_after_stop() and t.api_endpoint() == URL
def test_the_url_in_the_start_up_lines_has_no_credentials(api, env, capsys):
    env.config.api_url = (
        "https://user:secret@api.example.com:8443/v1/audio/transcriptions?key=abc"
    )
    env.config.stream = True
    env.config.stream_engine = "parakeet"
    env.config.stream_interval = 1.0
    t.print_banner()
    out = capsys.readouterr().out
    assert "https://api.example.com:8443/v1/audio/transcriptions" in out
    assert "secret" not in out and "key=abc" not in out


@pytest.mark.parametrize(
    "url, allowed",
    [
        ("https://api.openai.com/v1/audio/transcriptions", True),
        ("http://localhost:8002/transcribe", True),
        ("http://127.0.0.1:8002/transcribe", True),
        ("http://api.example.com/v1/audio/transcriptions", False),
    ],
)
def test_the_key_goes_only_over_https_or_to_this_machine(url, allowed):
    assert t.safe_for_key(url) is allowed


def test_a_key_is_not_sent_over_plain_http(api, env):
    env.config.api_url = "http://api.example.com/v1/audio/transcriptions"
    with pytest.raises(RuntimeError, match="plain http"):
        t.transcribe_api(t.to_wav(LOUD))
    assert api.requests == []


def test_the_rescue_goes_into_emacs_through_its_route(run, api, env, monkeypatch):  # noqa: F811
    # Devin Review on #92: Ctrl+V scrolls in Emacs instead of inserting.
    monkeypatch.setattr(t, "choose_route", lambda: "emacs")
    monkeypatch.setattr(t, "emacs_call", lambda *a: True)
    run(LOUD)
    assert env.written == [(" hello from the API", "emacs")]
    assert env.pasted == []


def test_an_api_failure_in_the_final_pass_falls_back_to_whisper(api, env, monkeypatch):
    # Sourcery on #92: an outage must not lose the end of the dictation.
    class Whisper:
        def transcribe(self, audio, **kw):
            return [argparse.Namespace(text=" local words")], None

    def down(*a, **kw):
        raise ConnectionError("no network")

    monkeypatch.setattr(t.requests, "post", down)
    monkeypatch.setattr(t, "whisper_model", Whisper())
    monkeypatch.setattr(t, "history", PendingHistory())
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.transcribe_and_paste(LOUD)
    assert env.pasted == [" local words"]


def test_an_empty_api_answer_to_a_loud_recording_keeps_it_for_retry(
    api, env, monkeypatch
):
    # Devin Review on #92: it was cleared as if it were silence.
    history = PendingHistory()
    monkeypatch.setattr(t, "history", history)
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    api.answer = ""
    t.transcribe_and_paste(LOUD)
    assert history.pending is not None


def test_retry_runs_off_the_key_listener_and_keeps_talktype_busy(
    run, api, env, monkeypatch
):  # noqa: F811
    api.answer = ""
    run(LOUD)
    started, release = __import__("threading").Event(), __import__("threading").Event()
    post = t.requests.post

    def slow(*a, **kw):
        started.set()
        release.wait(5)
        return post(*a, **kw)

    monkeypatch.setattr(t.requests, "post", slow)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: None)
    handler = t.create_retry_handler("scroll_lock")
    thread = handler("scroll_lock")  # returns at once
    assert started.wait(5)
    assert t.state == t.State.TRANSCRIBING
    assert handler("scroll_lock") is None  # a second press doesn't overlap
    release.set()
    thread.join(5)
    assert t.state == t.State.IDLE


def test_a_short_thank_you_from_the_api_is_kept(run, api, env):  # noqa: F811
    # Devin Review on #92: the hallucination filter is for local Whisper on
    # near-silence; this recording was loud.
    api.answer = "Thank you."
    run(LOUD)
    assert env.written == [(" Thank you.", "kitty")]
@pytest.mark.parametrize("engine", ["whisper", "parakeet"])
def test_the_api_final_pass_adds_only_the_untyped_words(api, env, monkeypatch, engine):
    # Devin Review on #92: the earlier test had no live session, so nothing
    # was typed before the final pass.
    from test_replacements_session import add_audio, wait_for

    env.config.stream_engine = engine
    passes = ["hello there", "hello there my", "hello there my"]
    monkeypatch.setattr(
        t,
        "transcribe_partial",
        lambda audio: ((passes.pop(0) if len(passes) > 1 else passes[0]).split(), None),
    )
    monkeypatch.setattr(t, "history", PendingHistory())
    add_audio(seconds=1.5)
    session = t.StreamingSession()
    wait_for(lambda: len(session.typed) >= 2)  # "hello there" typed while speaking
    api.answer = "hello there my friend again"
    t.transcribe_and_paste(LOUD, session)
    assert len(api.requests) == 1
    assert "".join(text for text, _ in env.written) == " hello there my friend again"
def test_a_bad_port_in_the_url_does_not_break_the_start_up_line():
    # Devin Review on #92: urlsplit(...).port raises on "99999x".
    assert t.redacted("https://user:pw@api.example.com:99999x/v1?key=abc") == (
        "https://api.example.com:99999x/v1"
    )


def test_api_errors_name_the_url_without_its_query(api, env, monkeypatch):
    # Devin Review on #92: requests' messages carry the full URL.
    env.config.api_url = URL + "?key=query-secret"

    class Failing(Response):
        status_code = 500

    monkeypatch.setattr(t.requests, "post", lambda *a, **kw: Failing(""))
    with pytest.raises(RuntimeError) as e:
        t.transcribe_api(t.to_wav(LOUD))
    assert "HTTP 500" in str(e.value) and "query-secret" not in str(e.value)

    def down(*a, **kw):
        raise t.requests.ConnectionError(f"cannot reach {URL}?key=query-secret")

    monkeypatch.setattr(t.requests, "post", down)
    with pytest.raises(RuntimeError) as e:
        t.transcribe_api(t.to_wav(LOUD))
    assert "ConnectionError" in str(e.value) and "query-secret" not in str(e.value)


def test_an_empty_api_retry_keeps_the_recording(run, api, env, monkeypatch):  # noqa: F811
    # Devin Review and CodeRabbit on #92: a second try must stay possible.
    api.answer = ""
    result = run(LOUD)
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert len(api.requests) == 2
    assert result.history.pending is not None


def test_a_short_loud_take_leaves_no_older_recording_to_retry(api, env, monkeypatch):
    # Devin Review on #92: transcribe() doesn't save a take under 0.5 s.
    history = PendingHistory()
    history.pending = b"RIFF older dictation"
    monkeypatch.setattr(t, "history", history)
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    t.transcribe_and_paste(np.full(t.SAMPLE_RATE // 4, 0.05, np.float32))
    assert history.pending is None


def test_the_start_up_line_names_no_model_a_custom_server_never_gets(api, env, capsys):
    # Local Devin review on #92: only OpenAI-compatible URLs get a model.
    env.config.api_url = "http://localhost:8002/transcribe"
    env.config.stream = True
    env.config.stream_engine = "parakeet"
    env.config.stream_interval = 1.0
    t.print_banner()
    assert (
        "Final pass and retry: API (http://localhost:8002/transcribe)"
        in capsys.readouterr().out
    )
def test_a_numeric_api_model_does_not_break_the_start_up_line(api, env, capsys):
    # Devin Review on #92: YAML reads "api_model: 2" as a number.
    env.config.api_model = 2
    env.config.stream = True
    env.config.stream_engine = "parakeet"
    env.config.stream_interval = 1.0
    t.print_banner()
    assert f"Final pass and retry: API 2 ({URL})" in capsys.readouterr().out


def watch_output(monkeypatch, order):
    """Record focus changes and what reaches the window, in order."""
    monkeypatch.setattr(t, "focus_window", lambda w: order.append(("focus", w)))
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: order.append(("write", text)),
    )


def test_the_rescue_never_takes_the_focus_back(
    run,
    api,
    env,
    monkeypatch,  # noqa: F811
):
    # Devin Review on #92: keystrokes go wherever the focus moved meanwhile.
    # Since #181 the window is not activated again: nothing is written, the
    # history keeps the text for the re-paste key.
    order = []
    monkeypatch.setattr(t, "target_window", b"0x1")
    monkeypatch.setattr(t, "active_window", lambda: b"0x2")
    watch_output(monkeypatch, order)
    run(LOUD)
    assert order == []


def streamed(api, env, monkeypatch, route, active):
    """A whisper session that typed "hello there", stopped, the focus on active."""
    from test_replacements_session import add_audio, wait_for

    env.config.stream_engine = "whisper"
    monkeypatch.setattr(t, "choose_route", lambda: route)
    passes = ["hello there", "hello there my", "hello there my"]
    monkeypatch.setattr(
        t,
        "transcribe_partial",
        lambda audio: ((passes.pop(0) if len(passes) > 1 else passes[0]).split(), None),
    )
    monkeypatch.setattr(t, "history", PendingHistory())
    monkeypatch.setattr(t, "target_window", b"0x1")
    monkeypatch.setattr(t, "active_window", lambda: active)
    add_audio(seconds=1.5)
    session = t.StreamingSession()
    wait_for(lambda: len(session.typed) >= 2)
    session.stop()  # no streamed write races the ones the test watches
    return session


@pytest.mark.parametrize(
    "route, active, written",
    [
        ("type", b"0x2", False),  # keystrokes would go to the focus, which moved
        ("type", b"0x1", True),  # never moved
        ("kitty", b"0x2", True),  # written by window id
    ],
)
def test_the_final_pass_never_takes_the_focus_back(
    api, env, monkeypatch, route, active, written
):
    # Local Devin review on #92: the API answers after the focus may have
    # moved. Since #181 the window is not activated: the writing stops.
    session = streamed(api, env, monkeypatch, route, active)
    order = []
    watch_output(monkeypatch, order)
    api.answer = " ".join(session.typed) + " friend"
    t.transcribe_and_paste(LOUD, session)
    assert not [entry for entry in order if entry[0] == "focus"]
    writes = [entry for entry in order if entry[0] == "write"]
    if written:
        assert writes and "friend" in writes[0][1]
    else:
        assert writes == [] and session.route == "none"


def test_held_back_words_also_need_the_focus(api, env, monkeypatch):
    # Devin Review on #92: flush() writes held-back words even when the API
    # adds none; with the focus moved they are not written (#181).
    session = streamed(api, env, monkeypatch, "type", b"0x2")
    order = []
    watch_output(monkeypatch, order)
    held = iter([" held"])  # once, as the real stream would
    monkeypatch.setattr(session._replacing, "flush", lambda: next(held, ""))
    api.answer = " ".join(session.typed)  # nothing new
    t.transcribe_and_paste(LOUD, session)
    assert order == []


def test_a_final_pass_that_writes_nothing_leaves_the_focus_alone(api, env, monkeypatch):
    # Devin Review on #92: no focus change when nothing is written.
    session = streamed(api, env, monkeypatch, "type", b"0x2")
    order = []
    watch_output(monkeypatch, order)
    api.answer = " ".join(session.typed)
    t.transcribe_and_paste(LOUD, session)
    assert order == []
def test_a_number_as_api_url_is_a_config_error(monkeypatch):
    # Local Devin review on #92: it crashed the start-up line instead.
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {"transcription": {"final_engine": "api", "api_url": 123}},
    )
    with pytest.raises(SystemExit):
        t.parse_args()

REAL_CHOOSE_ROUTE = t.choose_route  # before any fixture replaces it
REAL_KITTY_WINDOW = t.kitty_window


@pytest.mark.parametrize(
    "output, window, route, focused",
    [
        (
            "auto",
            b"kitty-emacs",
            "emacs",
            True,
        ),  # emacs -nw: told by kitty's focused pane
        ("auto", b"kitty-shell", "kitty", True),  # pinned to the focused pane
        ("auto", b"emacs", "emacs", False),  # a GUI frame: known by its window
        ("type", b"emacs", "type", True),  # keystrokes go to the focus
        ("emacs", b"browser", "emacs", False),  # explicit Emacs: by server
        ("auto", b"browser", "type-or-paste", True),
        ("kitty", b"kitty-shell", "kitty", True),  # explicit kitty: pins the focused pane
    ],
)
def test_the_rescue_decides_the_focus_by_the_window(
    run,
    api,
    env,
    monkeypatch,
    output,
    window,
    route,
    focused,  # noqa: F811
):
    # Devin Review on #92: the real choose_route(); kitty only answers for
    # the pane that has the focus; since #181 the focus is checked, never
    # taken back.
    env.config.stream_output = output
    env.config.emacs_socket = None
    focus = {"active": b"chat"}  # the user moved on during the request
    order = []

    def focus_window(w):
        order.append(("focus", w))
        focus["active"] = w

    def kitty_focused_window(socket=None, timeout=2):
        if not focus["active"].startswith(b"kitty"):
            return {}
        program = "emacsclient" if focus["active"] == b"kitty-emacs" else "bash"
        return {
            "id": 7,
            "foreground_processes": [{"pid": 42, "cmdline": [program, "-nw"]}],
        }

    monkeypatch.setattr(t, "target_window", window)
    monkeypatch.setattr(t, "active_window", lambda: focus["active"])
    monkeypatch.setattr(t, "focus_window", focus_window)
    monkeypatch.setattr(t, "choose_route", REAL_CHOOSE_ROUTE)
    monkeypatch.setattr(t, "kitty_window", REAL_KITTY_WINDOW)
    monkeypatch.setattr(t, "window_is_emacs", lambda w: w == b"emacs")
    monkeypatch.setattr(t, "window_is_kitty", lambda w: w.startswith(b"kitty"))
    monkeypatch.setattr(t, "window_classes", lambda w: ("navigator", "firefox"))
    monkeypatch.setattr(t, "window_pid", lambda w: 42)
    monkeypatch.setattr(t, "emacs_server_pid", lambda socket=None: 42)
    monkeypatch.setattr(t, "kitty_reachable", lambda: True)
    monkeypatch.setattr(t, "kitty_socket", lambda: "unix:@kitty")
    monkeypatch.setattr(t, "kitty_focused_window", kitty_focused_window)
    monkeypatch.setattr(t, "emacs_call", lambda *a, **k: True)
    monkeypatch.setattr(t, "emacs_begin", lambda: True)
    monkeypatch.setattr(
        t,
        "stream_write",
        lambda text, route, kitty_window=None, tail=None: order.append(
            ("write", route, text, kitty_window)
        ),
    )
    run(LOUD)
    # Since #181 the focus is never taken back: a route that needs it (keys,
    # kitty's focused pane) writes nothing; Emacs, found by its server, does.
    assert [e for e in order if e[0] == "focus"] == []
    writes = [e for e in order if e[0] == "write"]
    if focused:
        assert writes == []
    else:
        assert writes[0][1] == route


def test_api_overrides_an_unusable_api_url(monkeypatch):
    # Devin Review on #92: the endpoint in use is checked, not the one --api
    # replaces.
    monkeypatch.setattr(
        sys, "argv", ["talktype", "--api", "http://localhost:8002/transcribe"]
    )
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {"transcription": {"mode": "local", "api_url": ""}},
    )
    assert t.parse_args().api == "http://localhost:8002/transcribe"
def test_an_unparseable_api_url_is_a_config_error(monkeypatch):
    # Local Devin review on #92: urlsplit raises on it in the start-up line.
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {"transcription": {"final_engine": "api", "api_url": "http://[::1"}},
    )
    with pytest.raises(SystemExit):
        t.parse_args()
def test_an_unused_api_url_does_not_block_local_start_up(monkeypatch):
    # Devin Review on #92: local mode never uses it.
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {"transcription": {"mode": "local", "api_url": "http://[::1"}},
    )
    assert t.parse_args().api_url == "http://[::1"
def test_an_empty_api_url_counts_as_unset(monkeypatch):
    # Local Devin review on #92: final_engine api then falls back to Whisper.
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(
        t,
        "load_config_file",
        lambda: {"transcription": {"final_engine": "api", "api_url": "  "}},
    )
    assert t.parse_args().api_url is None
@pytest.mark.parametrize(
    "argv, transcription",
    [
        (["talktype", "--api", "  "], {"mode": "local"}),
        (["talktype"], {"mode": "api", "api_url": "  "}),
    ],
)
def test_a_blank_endpoint_in_use_is_a_config_error(monkeypatch, argv, transcription):
    # Devin Review on #92: API mode would start and fail every recording.
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": transcription})
    with pytest.raises(SystemExit):
        t.parse_args()


# The hallucination check is for Whisper's "Thank you." on near-silence: a
# hosted provider's short answer is what was said, on every path (#155).
HOSTED = {
    "openai": (URL, {"text": "{}"}),
    "mistral": ("https://api.mistral.ai/v1/audio/transcriptions", {"text": "{}"}),
    "deepgram": (
        "https://api.deepgram.com/v1/listen",
        {"results": {"channels": [{"alternatives": [{"transcript": "{}"}]}]}},
    ),
    "elevenlabs": ("https://api.elevenlabs.io/v1/speech-to-text", {"text": "{}"}),
    "openrouter": ("https://openrouter.ai/api/v1/audio/transcriptions", {"text": "{}"}),
}
# OpenAI and OpenRouter run Whisper without api_model: asked for whisper-1.
HOSTED_MODEL = {"openai": "gpt-4o-mini-transcribe", "openrouter": "openai/gpt-4o-mini-transcribe"}
# OpenAI's models: explicit Whisper, the default (whisper-1), and not Whisper.
OPENAI_MODELS = [("whisper-1", False), (None, False), ("gpt-4o-mini-transcribe", True)]
WHISPER = {
    "the bundled server": ("http://localhost:8002/transcribe", {"text": "{}"}),
    "a compatible API": ("https://api.groq.com/openai/v1/audio/transcriptions", {"text": "{}"}),
}
# Each of them is caught by is_hallucination: a phrase, a word, too short.
SHORT_ANSWERS = ["Thank you.", "See you later.", "OK"]
# Answering {"text": ...}, as the api fixture's Response does.
BY_URL = {"hosted": URL, "whisper": WHISPER["the bundled server"][0]}


@pytest.fixture
def stop(env, monkeypatch):  # noqa: F811
    """The stop path without a streaming session, against a fake endpoint
    answering `answer` in its provider's form; returns what was shown."""
    import json

    monkeypatch.setenv("TT_TEST_KEY", SECRET)
    monkeypatch.setattr(t, "api_key", apikey.ApiKey(env="TT_TEST_KEY"))
    history = PendingHistory()
    monkeypatch.setattr(t, "history", history)
    shown = []
    monkeypatch.setattr(t, "show_status", lambda status, detail="": shown.append((status, detail)))

    def dictate(mode, endpoint, answer, model=None):
        url, body = endpoint
        if mode == "api":
            env.config.api, env.config.final_engine = url, "whisper"
        else:
            env.config.api, env.config.final_engine, env.config.api_url = None, "api", url
        env.config.api_model = model
        text = json.dumps(body).replace("{}", answer)
        reply = argparse.Namespace(status_code=200, text=text, json=lambda: json.loads(text))
        monkeypatch.setattr(t.requests, "post", lambda *a, **kw: reply)
        t.transcribe_and_paste(LOUD)
        return argparse.Namespace(shown=shown, history=history)

    return dictate


@pytest.mark.parametrize("answer", SHORT_ANSWERS)
@pytest.mark.parametrize("provider", sorted(HOSTED))
@pytest.mark.parametrize("mode", ["api", "final_engine"])
def test_a_short_answer_from_a_hosted_provider_is_pasted(stop, env, mode, provider, answer):  # noqa: F811
    result = stop(mode, HOSTED[provider], answer, HOSTED_MODEL.get(provider))
    assert env.pasted == [f" {answer}"]
    assert no_speech(result.shown) == []
    assert result.history.entries == [(answer, answer)]
    assert result.history.pending is None


@pytest.mark.parametrize("answer", SHORT_ANSWERS)
@pytest.mark.parametrize("server", sorted(WHISPER))
@pytest.mark.parametrize("mode", ["api", "final_engine"])
def test_a_short_answer_from_a_whisper_server_is_dropped_and_kept(
    stop, env, mode, server, answer  # noqa: F811
):
    result = stop(mode, WHISPER[server], answer)
    assert env.pasted == []
    assert no_speech(result.shown)
    assert result.history.entries == []
    assert result.history.pending is not None  # for the retry key


def test_a_thank_you_from_whisper_after_an_api_failure_is_dropped_and_kept(
    stop, env, monkeypatch  # noqa: F811
):
    class Whisper:
        def transcribe(self, audio, **kw):
            return [argparse.Namespace(text=" Thank you.")], None

    def down(*a, **kw):
        raise ConnectionError("no network")

    monkeypatch.setattr(t, "whisper_model", Whisper())
    monkeypatch.setattr(t, "transcribe_api", down)
    result = stop("final_engine", HOSTED["openai"], "unused", HOSTED_MODEL["openai"])
    assert env.pasted == []
    assert no_speech(result.shown)
    assert result.history.pending is not None  # the API may answer a retry


@pytest.mark.parametrize("model, hosted", OPENAI_MODELS)
@pytest.mark.parametrize("mode", ["api", "final_engine"])
def test_openai_s_model_decides_at_the_stop(stop, env, mode, model, hosted):  # noqa: F811
    result = stop(mode, HOSTED["openai"], "Thank you.", model)
    if hosted:
        assert env.pasted == [" Thank you."]
        assert result.history.pending is None
    else:  # whisper-1, asked for or by default, is Whisper
        assert env.pasted == []
        assert no_speech(result.shown)
        assert result.history.pending is not None


def test_a_failed_write_of_the_final_text_keeps_the_recording(stop, env, monkeypatch):  # noqa: F811
    def broken(text):
        raise RuntimeError("no window")

    monkeypatch.setattr(t, "write_text", broken)
    result = stop("api", HOSTED["openai"], "hello there", HOSTED_MODEL["openai"])
    assert ("❌ FAILED", "no window") in result.shown
    assert result.history.entries == []
    assert result.history.pending is not None  # for the retry key


@pytest.mark.parametrize("source, written", [("hosted", " Thank you."), ("whisper", "")])
def test_a_hosted_final_after_a_stream_that_typed_nothing(
    api, env, monkeypatch, source, written  # noqa: F811
):
    from test_replacements_session import add_audio, wait_for

    env.config.stream_engine = "whisper"
    env.config.api_url = BY_URL[source]
    passes = []
    monkeypatch.setattr(t, "transcribe_partial", lambda audio: passes.append(1) or ([], None))
    history = PendingHistory()
    monkeypatch.setattr(t, "history", history)
    for name in ("show_status", "set_terminal_title", "beep_success", "beep_error"):
        monkeypatch.setattr(t, name, lambda *a, **k: None)
    add_audio(seconds=1.5)
    session = t.StreamingSession()
    wait_for(lambda: passes)  # a pass that typed nothing
    api.answer = "Thank you."
    t.transcribe_and_paste(LOUD, session)
    assert len(api.requests) == 1
    assert "".join(text for text, _ in env.written) == written
    assert (history.pending is None) == bool(written)


@pytest.mark.parametrize("source, written", [("hosted", " Thank you."), ("whisper", None)])
def test_the_api_after_nemotron_heard_no_words(run, api, env, source, written):  # noqa: F811
    env.config.api_url = BY_URL[source]
    api.answer = "Thank you."
    result = run(LOUD)
    assert len(api.requests) == 1
    if written:
        assert env.written == [(written, "kitty")]
        assert result.history.pending is None
    else:
        assert env.written == []
        assert no_speech(result.shown)
        assert result.history.pending is not None


@pytest.mark.parametrize("source", ["hosted", "whisper"])
def test_a_thank_you_on_the_retry_key(run, api, env, monkeypatch, source):  # noqa: F811
    env.config.api_url = BY_URL[source]
    api.answer = ""
    result = run(LOUD)  # kept for retry
    api.answer = "Thank you."
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert len(api.requests) == 2
    if source == "hosted":
        assert env.pasted == [" Thank you."]
        assert result.history.pending is None
    else:
        assert env.pasted == []
        assert len(no_speech(result.shown)) == 2
        assert result.history.pending is not None


@pytest.mark.parametrize("model, hosted", OPENAI_MODELS)
def test_openai_s_model_decides_on_the_retry_key(
    run, api, env, monkeypatch, model, hosted  # noqa: F811
):
    env.config.api_model = model
    api.answer = ""
    result = run(LOUD)  # kept for retry
    api.answer = "Thank you."
    monkeypatch.setattr(t, "state", t.State.IDLE)
    monkeypatch.setattr(t, "active_window", lambda: None)
    t.create_retry_handler("scroll_lock")("scroll_lock").join(5)
    assert len(api.requests) == 2
    assert api.requests[1][1]["model"] == (model or "whisper-1")
    if hosted:
        assert env.pasted == [" Thank you."]
        assert result.history.pending is None
    else:
        assert env.pasted == []
        assert len(no_speech(result.shown)) == 2
        assert result.history.pending is not None
