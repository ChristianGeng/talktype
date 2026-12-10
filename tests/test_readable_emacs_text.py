"""conftest.py's readable_emacs_text puts the text of a payload file back into
the expression, whatever escapes lisp_string() wrote in the file's path (#158)."""

import os
from types import SimpleNamespace

import pytest

pytest.importorskip("pynput")
if not os.environ.get("DISPLAY"):
    pytest.skip("talktype imports pynput, which needs an X display", allow_module_level=True)

import talktype.app as t  # noqa: E402


@pytest.mark.parametrize("name", ["plain", "Küche 🎤", 'quote" and \\ backslash', "ends in a backslash\\"])
def test_the_text_is_back_in_the_expression_for_any_runtime_path(monkeypatch, tmp_path, name):
    runtime = tmp_path / name
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    seen = []
    monkeypatch.setattr(t.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(t, "config", SimpleNamespace(emacsclient="emacsclient", emacs_socket=None), raising=False)
    monkeypatch.setattr(t, "emacs_socket_used", None)
    assert t.emacs_call("talktype-append", 'Grüße "aus" 🎤\n')
    assert seen[0][-1] == f"(talktype-append {t.lisp_string('Grüße \"aus\" 🎤' + chr(10))})"
    assert not list((runtime / "talktype").iterdir())  # still removed
