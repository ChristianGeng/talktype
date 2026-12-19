"""Dictated words stay out of the journal (#245).

Status lines go to stdout. Under the systemd service stdout is the journal, so
there they carry a word count, never the text, and no title escape sequences.
"""

import os
import sys
from types import SimpleNamespace

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402

TEXT = "credit will expire soon today"


class Out:
    """A stdout that is, or is not, a terminal."""

    def __init__(self, tty):
        self.tty = tty
        self.written = []

    def isatty(self):
        return self.tty

    def write(self, data):
        self.written.append(data)
        return len(data)

    def flush(self):
        pass

    @property
    def text(self):
        return "".join(self.written)


@pytest.fixture
def out(monkeypatch):
    def make(tty, minimal=False, log_text=False):
        stream = Out(tty)
        monkeypatch.setattr(sys, "stdout", stream)
        monkeypatch.setattr(
            t, "config", SimpleNamespace(minimal=minimal, log_dictated_text=log_text)
        )
        return stream

    return make


def test_a_pipe_gets_a_count_not_the_words(out):
    stream = out(tty=False)
    t.show_status("✅ DONE", t.dictated(TEXT))
    t.show_status("📝 TYPING", t.dictated("credit"))
    assert stream.text == "✅ DONE (5 words)\n📝 TYPING (1 word)\n"
    assert "credit" not in stream.text.replace("(1 word)", "")


def test_a_terminal_shows_the_words_cut_to_fifty_characters(out):
    stream = out(tty=True)
    t.show_status("✅ DONE", t.dictated(TEXT))
    assert TEXT in stream.text
    assert t.dictated("x" * 80) == "x" * 50


def test_the_option_brings_the_words_back_into_a_pipe(out):
    stream = out(tty=False, log_text=True)
    t.show_status("✅ DONE", t.dictated(TEXT))
    assert TEXT in stream.text


def test_no_title_escape_into_a_pipe_but_into_a_terminal(out):
    stream = out(tty=False)
    t.set_terminal_title("TalkType ✅")
    assert stream.text == ""
    stream = out(tty=True)
    t.set_terminal_title("TalkType ✅")
    assert stream.text == "\033]0;TalkType ✅\007"


def test_minimal_mode_writes_no_escapes_into_a_pipe(out):
    stream = out(tty=False, minimal=True)
    t.show_status("✅ DONE", t.dictated(TEXT))
    assert "\033" not in stream.text and stream.text == "✅ DONE (5 words)\n"


def test_report_done_keeps_the_words_out_of_a_pipe(out, monkeypatch):
    stream = out(tty=False)
    monkeypatch.setattr(t, "beep_success", lambda: None)
    t.report_done(None, TEXT)
    assert stream.text == "✅ DONE (5 words)\n"


def test_log_dictated_text_is_read_from_the_config(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(t, "load_config_file", lambda: {"log": {"dictated_text": True}})
    assert t.parse_args().log_dictated_text is True
    monkeypatch.setattr(t, "load_config_file", lambda: {})
    assert t.parse_args().log_dictated_text is False
    monkeypatch.setattr(sys, "argv", ["talktype", "--log-dictated-text"])
    assert t.parse_args().log_dictated_text is True


def test_log_dictated_text_must_be_true_or_false(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["talktype"])
    monkeypatch.setattr(t, "load_config_file", lambda: {"log": {"dictated_text": "yes"}})
    with pytest.raises(SystemExit):
        t.parse_args()
    assert "log.dictated_text must be true or false" in capsys.readouterr().err
