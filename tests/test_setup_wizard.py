"""The setup wizard names the pressed record key as get_hotkey accepts it."""

import io
import os
import sys
import termios
import tty

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from talktype import setup_wizard as sw  # noqa: E402
import talktype.app as t  # noqa: E402
import yaml  # noqa: E402
from pynput import keyboard  # noqa: E402
from rich.console import Console  # noqa: E402

XF86_TOOLS = 0x1008FF81


class FakeListener:
    """Stands in for keyboard.Listener: delivers the given presses on join()."""

    keys = []

    def __init__(self, on_press=None, **kwargs):
        self.on_press = on_press

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def join(self):
        for key in self.keys:
            if self.on_press(key) is False:
                return


class FakeStdin:
    def fileno(self):
        return 0


@pytest.fixture
def press(monkeypatch):
    """Make the wizard's key capture see the given key, without a terminal."""
    monkeypatch.setattr(sw.keyboard, "Listener", FakeListener)
    monkeypatch.setattr(sys, "stdin", FakeStdin())
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: None)
    monkeypatch.setattr(termios, "tcsetattr", lambda fd, when, attrs: None)
    monkeypatch.setattr(tty, "setraw", lambda fd: None)
    out = io.StringIO()
    # Plain text even with FORCE_COLOR set in the shell running the tests
    monkeypatch.setattr(sw, "console", Console(file=out, width=80, color_system=None, force_terminal=False))

    def press(key):
        monkeypatch.setattr(FakeListener, "keys", [key])
        return out

    return press


@pytest.mark.parametrize(
    "key, name",
    [
        (keyboard.KeyCode.from_vk(XF86_TOOLS), "XF86Tools"),
        (keyboard.Key.f10, "f10"),
        (keyboard.Key.pause, "pause"),
        (keyboard.KeyCode.from_char("a", vk=0x61), "a"),
        (keyboard.KeyCode.from_char("A", vk=0x41), "a"),
    ],
)
def test_wizard_names_the_key_as_get_hotkey_accepts_it(press, key, name):
    press(key)
    assert sw.capture_hotkey("Press your RECORD hotkey:", "f9") == name
    assert t.get_hotkey(name) is not None


def test_wizard_saves_an_x_key_that_get_hotkey_turns_back_into_it(press):
    key = keyboard.KeyCode.from_vk(XF86_TOOLS)
    press(key)
    assert t.get_hotkey(sw.capture_hotkey("Press your RECORD hotkey:", "f9")) == key


@pytest.mark.parametrize("key", [keyboard.Key.enter, keyboard.Key.esc])
def test_enter_and_esc_confirm_the_default(press, key):
    press(key)
    assert sw.capture_hotkey("Press your RECORD hotkey:", "f9") == "f9"


def test_keys_without_a_name_give_the_default(press):
    press(keyboard.KeyCode())
    assert sw.capture_hotkey("Press your RECORD hotkey:", "f9") == "f9"


def test_set_to_line_uses_the_ready_message_label(press):
    out = press(keyboard.KeyCode.from_vk(XF86_TOOLS))
    sw.capture_hotkey("Press your RECORD hotkey:", "f9")
    assert "Set to XF86Tools" in out.getvalue()
    assert "XF86TOOLS" not in out.getvalue()


def test_summary_and_config_use_the_x_key_name(press, monkeypatch, tmp_path):
    out = press(keyboard.KeyCode.from_vk(XF86_TOOLS))
    monkeypatch.setattr(sw, "CONFIG_PATH", tmp_path / "config.yaml")
    monkeypatch.setattr(sw, "select_option", lambda title, options, cursor_index=0: 0)
    monkeypatch.setattr(sw.shutil, "which", lambda cmd: "/usr/bin/talktype")
    monkeypatch.setattr(sw.time, "sleep", lambda s: None)

    config, run_now = sw.run_wizard()

    assert run_now
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text())
    assert saved["hotkeys"]["record"] == config["hotkeys"]["record"] == "XF86Tools"
    assert t.get_hotkey(saved["hotkeys"]["record"]) == keyboard.KeyCode.from_vk(XF86_TOOLS)
    assert "Record:   XF86Tools" in out.getvalue()
    assert "XF86TOOLS" not in out.getvalue()


def test_hotkey_name_is_still_exported_by_talktype():
    assert t.hotkey_name(keyboard.KeyCode.from_vk(XF86_TOOLS)) == "XF86Tools"
    assert t.hotkey_label("XF86Tools") == "XF86Tools"
    assert t.hotkey_label("f10") == "F10"
@pytest.fixture
def wizard(press, monkeypatch, tmp_path):
    """Run the wizard against tmp_path/config.yaml, choosing the first
    option everywhere (local server mode) and pressing F10."""
    out = press(keyboard.Key.f10)
    path = tmp_path / "config.yaml"
    monkeypatch.setattr(sw, "CONFIG_PATH", path)
    monkeypatch.setattr(sw, "select_option", lambda title, options, cursor_index=0: 0)
    monkeypatch.setattr(sw.shutil, "which", lambda cmd: "/usr/bin/talktype")
    monkeypatch.setattr(sw.time, "sleep", lambda s: None)

    def run():
        sw.run_wizard()
        return yaml.safe_load(path.read_text()), out.getvalue()

    return path, run


OWN = """\
# my settings
hotkeys:
  record: print
  retry: scroll_lock
  undo: pause
transcription:
  mode: local
  language: en
replacements:
  onyx: onnx
text:
  numbers: true
sounds:
  enabled: false
history:
  limit: 500
"""


def test_a_wizard_run_keeps_the_keys_it_does_not_ask(wizard):
    # #78: replacements, text, sounds and the other hotkeys survive.
    path, run = wizard
    path.write_text(OWN)
    saved, out = run()
    assert saved["replacements"] == {"onyx": "onnx"}
    assert saved["text"] == {"numbers": True}
    assert saved["sounds"] == {"enabled": False}
    assert saved["hotkeys"] == {
        "record": "f10",
        "retry": "scroll_lock",
        "undo": "pause",
    }
    assert saved["history"] == {"limit": 500}
    assert saved["transcription"]["mode"] == "api"  # what was chosen
    assert (path.parent / "config.yaml.bak").read_text() == OWN  # comments too
    assert "config.yaml.bak" in out


def test_a_first_run_writes_defaults_and_no_backup(wizard):
    path, run = wizard
    saved, out = run()
    assert saved["ui"] == {"minimal": False} and saved["history"] == {"limit": 100}
    assert saved["hotkeys"] == {"record": "f10"}  # retry and recovery unbound
    assert not (path.parent / "config.yaml.bak").exists()
    assert ".bak" not in out


def test_an_unreadable_config_is_kept_as_backup(wizard):
    path, run = wizard
    path.write_text("hotkeys: [unclosed\n")
    saved, _ = run()
    assert saved["hotkeys"] == {"record": "f10"}
    assert (path.parent / "config.yaml.bak").read_text() == "hotkeys: [unclosed\n"
def test_the_record_key_unbinds_a_kept_undo_key_and_says_so(wizard):
    # Devin Review on #95: otherwise TalkType refuses to start.
    path, run = wizard
    path.write_text("hotkeys:\n  record: print\n  undo: f10\n")
    saved, out = run()
    assert saved["hotkeys"]["record"] == "f10" and saved["hotkeys"]["undo"] is None
    assert "Undo key unbound" in out


def test_a_config_with_invalid_bytes_is_kept_as_backup(wizard):
    # Devin Review on #95: UnicodeDecodeError ended the wizard.
    path, run = wizard
    path.write_bytes(b"hotkeys:\n  record: \xff\xfe\n")
    saved, _ = run()
    assert saved["hotkeys"] == {"record": "f10"}
    assert (
        path.parent / "config.yaml.bak"
    ).read_bytes() == b"hotkeys:\n  record: \xff\xfe\n"


def test_the_backup_is_readable_by_its_owner_only(wizard):
    # Devin Review on #95: the config may hold credentials.
    path, run = wizard
    path.write_text(OWN)
    path.chmod(0o644)
    backup = path.parent / "config.yaml.bak"
    backup.write_text("older")
    backup.chmod(0o666)
    run()
    assert backup.stat().st_mode & 0o777 == 0o600
    assert backup.read_text() == OWN


def test_local_mode_shows_a_kept_api_final_pass_without_credentials(
    wizard, monkeypatch
):
    # Devin Review on #95: a kept API URL was shown unredacted, also in
    # local mode, where it only does retry and the final pass.
    path, run = wizard
    monkeypatch.setattr(
        sw,
        "select_option",
        lambda title, options, cursor_index=0: 2 if "How do you want" in title else 0,
    )
    path.write_text(
        "transcription:\n  final_engine: api\n"
        "  api_url: https://user:secret@asr.example.com/v1/audio/transcriptions?key=abc\n"
    )
    saved, out = run()
    assert saved["transcription"]["mode"] == "local"
    assert "Final pass: API (asr.example.com)" in out
    assert "secret" not in out and "key=abc" not in out
def test_the_profile_stays_out_of_the_written_config(wizard):
    # Local Devin review on #95: the profile is merged at start only; baked
    # into config.yaml it would outlive switching it off.
    path, run = wizard
    path.write_text(OWN)
    (path.parent / "profile.yaml").write_text(
        "transcription:\n  final_engine: api\n  api_key_command: gopass show -o work/openai\n"
    )
    saved, _ = run()
    assert "final_engine" not in saved["transcription"]
    assert "api_key_command" not in saved["transcription"]


def test_a_symlinked_config_stays_a_link(wizard):
    # Local Devin review on #95: dotfiles managed with stow link config.yaml
    # into a repository; the wizard writes through the link.
    path, run = wizard
    target = path.parent / "dotfiles-config.yaml"
    target.write_text(OWN)
    path.symlink_to(target)
    saved, _ = run()
    assert path.is_symlink()
    assert yaml.safe_load(target.read_text()) == saved
    assert saved["replacements"] == {"onyx": "onnx"}
    assert (path.parent / "config.yaml.bak").read_text() == OWN
def test_the_backup_is_complete_when_writes_come_in_parts(monkeypatch, tmp_path):
    # Devin Review on #95: os.write may take only part of the data.
    real = os.write
    monkeypatch.setattr(sw.os, "write", lambda fd, data: real(fd, bytes(data[:3])))
    path = tmp_path / "config.yaml.bak"
    sw.write_private(path, OWN.encode())
    assert path.read_text() == OWN
def test_an_unreadable_config_is_reported_as_written_fresh(wizard):
    # CodeRabbit on #95: "Other settings kept" was wrong there.
    path, run = wizard
    path.write_text("hotkeys: [unclosed\n")
    _, out = run()
    assert "could not be read" in out
    assert "Other settings kept" not in out


def test_the_config_is_read_and_written_as_utf8(wizard):
    # Devin Review on #95: the locale's encoding decided before.
    path, run = wizard
    path.write_bytes("replacements:\n  grüsse: Grüße\n".encode("utf-8"))
    saved, _ = run()
    assert saved["replacements"] == {"grüsse": "Grüße"}
    assert "Grüße".encode("utf-8") in path.read_bytes()  # not escaped
def test_talktype_reads_the_wizards_utf8_under_any_locale(tmp_path):
    # Devin Review on #95: with an ASCII locale the start-up loader failed
    # to decode the file and silently dropped the whole config.
    import subprocess
    from pathlib import Path

    path = tmp_path / "config.yaml"
    path.write_bytes(
        "replacements:\n  grüsse: Grüße\nhotkeys:\n  record: f10\n".encode("utf-8")
    )
    code = (
        "import pathlib, talktype.app as t; "
        f"t.CONFIG_PATH = pathlib.Path({str(path)!r}); "
        "print(ascii(t.load_config_file()))"
    )
    env = dict(
        os.environ,
        LC_ALL="C",
        LANG="C",
        PYTHONUTF8="0",
        PYTHONCOERCECLOCALE="0",
        TALKTYPE_PROFILE="none",
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert "'record': 'f10'" in done.stdout, done.stderr
    assert "Gr\\xfc\\xdfe" in done.stdout


def test_the_key_hint_names_only_a_variable_in_use(wizard, monkeypatch):
    # Devin Review on #95: a kept key source made the hint wrong.
    path, run = wizard
    choices = iter([1, 1])  # Cloud API, then OpenAI; 0 for the rest
    monkeypatch.setattr(
        sw, "select_option", lambda title, options, cursor_index=0: next(choices, 0)
    )
    path.write_text(
        "transcription:\n  api_url: https://api.openai.com/v1/audio/transcriptions\n"
        "  api_key_env: WORK_OPENAI_KEY\n"
    )
    saved, out = run()
    assert saved["transcription"]["api_key_env"] == "WORK_OPENAI_KEY"
    assert "OPENAI_API_KEY" not in out


def test_the_key_hint_shows_for_a_new_provider(wizard, monkeypatch):
    path, run = wizard
    choices = iter([1, 1])
    monkeypatch.setattr(
        sw, "select_option", lambda title, options, cursor_index=0: next(choices, 0)
    )
    saved, out = run()
    assert saved["transcription"]["api_key_env"] == "OPENAI_API_KEY"
    assert "OPENAI_API_KEY" in out
@pytest.mark.parametrize(
    "a, b, same",
    [
        ("XF86Tools", "XF86_Tools", True),
        ("XF86Tools", "0x1008ff81", True),
        ("XF86Tools", "xf86tools", True),
        ("Pause", "pause", True),
        (" f10", "f10", True),
        ("a", "A", False),  # two X keys
        ("f9", "f10", False),
        (None, None, False),
        ("none", "none", False),
    ],
)
def test_same_key_compares_as_get_hotkey_resolves(a, b, same):
    # Local Devin review on #95: names alone miss aliases and invent clashes.
    from talktype.keynames import same_key

    assert same_key(a, b) is same


def test_a_kept_alias_of_the_record_key_is_unbound(wizard, press):
    path, run = wizard
    press(keyboard.KeyCode.from_vk(XF86_TOOLS))
    path.write_text("hotkeys:\n  record: f9\n  undo: XF86_Tools\n  retry: a\n")
    saved, out = run()
    assert saved["hotkeys"] == {"record": "XF86Tools", "undo": None, "retry": "a"}
    assert "Undo key unbound" in out


def test_another_case_of_a_letter_is_another_key(wizard, press):
    path, run = wizard
    press(keyboard.KeyCode.from_char("a", vk=0x61))
    path.write_text("hotkeys:\n  record: f9\n  undo: A\n")
    saved, _ = run()
    assert saved["hotkeys"]["undo"] == "A"


def test_a_plain_text_config_is_reported_as_written_fresh(wizard):
    path, run = wizard
    path.write_text("just some text\n")
    _, out = run()
    assert "could not be read" in out and "Other settings kept" not in out


@pytest.mark.parametrize(
    "old", [OWN, "hotkeys: [unclosed\nreplacements:\n  onyx: onnx\n"]
)
def test_without_a_backup_nothing_is_written(wizard, press, old):
    # Devin Review on #95: overwriting then would lose the old file, all of
    # it when it could not be read.
    path, _ = wizard
    out = press(keyboard.Key.f10)
    path.write_text(old)
    (path.parent / "config.yaml.bak").mkdir()
    with pytest.raises(SystemExit) as e:
        sw.run_wizard()
    assert e.value.code == 1
    assert path.read_text() == old
    assert "nothing written" in out.getvalue()


def test_the_summary_names_dropped_sections(wizard):
    path, run = wizard
    path.write_text("recording: 60\nreplacements:\n  onyx: onnx\n")
    saved, out = run()
    assert "Not kept (not a mapping): recording" in out
    assert saved["replacements"] == {"onyx": "onnx"}

def test_a_failed_backup_leaves_the_older_backup(wizard, press, monkeypatch):
    # Devin Review on #95: the old backup was truncated before the write
    # failed.
    import errno

    path, _ = wizard
    out = press(keyboard.Key.f10)
    path.write_text(OWN)
    older = path.parent / "config.yaml.bak"
    older.write_text("older backup")

    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(sw.os, "write", full)
    with pytest.raises(SystemExit):
        sw.run_wizard()
    assert older.read_text() == "older backup"
    assert path.read_text() == OWN
    assert not (path.parent / "config.yaml.bak.tmp").exists()
    assert "No space left on device" in out.getvalue()
