"""Hotkey actions are optional: only recording is bound by default."""

import os
import sys

import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

import talktype.app as t  # noqa: E402
from pynput import keyboard  # noqa: E402


@pytest.mark.parametrize("name", [None, "", "none", "None", " null "])
def test_unbound_names_give_no_key(name):
    assert t.get_hotkey(name) is None


def test_key_names_still_resolve():
    assert t.get_hotkey("F10") == keyboard.Key.f10
    assert t.get_hotkey("pause") == keyboard.Key.pause


def test_unknown_key_name_stops():
    with pytest.raises(SystemExit):
        t.get_hotkey("fx9")


def test_unknown_key_name_points_to_x_names_and_which_key(capsys):
    with pytest.raises(SystemExit):
        t.get_hotkey("fx9")
    out = capsys.readouterr().out
    assert "XF86Tools" in out and "--which-key" in out


XF86_TOOLS = 0x1008FF81


@pytest.mark.parametrize("name", ["XF86Tools", "xf86tools", "XF86_Tools", "0x1008ff81"])
def test_x_key_names_give_the_keysym(name):
    assert t.get_hotkey(name) == keyboard.KeyCode.from_vk(XF86_TOOLS)


def test_x_names_of_pynput_keys_give_the_pynput_key():
    # the listener reports these as Key members, not as KeyCode(vk)
    assert t.get_hotkey("XF86AudioPlay") == keyboard.Key.media_play_pause
    assert t.get_hotkey("Scroll_Lock") == keyboard.Key.scroll_lock


@pytest.mark.parametrize("name", ["0x", "0xzz", "0x0", "XF86NoSuchKey"])
def test_bad_x_key_names_stop(name):
    with pytest.raises(SystemExit):
        t.get_hotkey(name)


def test_x_key_names_are_linux_only(monkeypatch):
    monkeypatch.setattr(t, "SYSTEM", "Windows")
    assert t.get_hotkey("f10") == keyboard.Key.f10
    with pytest.raises(SystemExit):
        t.get_hotkey("XF86Tools")


def parse(monkeypatch, file_config, argv=()):
    monkeypatch.setattr(t, "load_config_file", lambda: file_config)
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    return t.parse_args()


@pytest.mark.parametrize("name", [None, "none"])
def test_unbound_record_key_stops(monkeypatch, name):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"hotkeys": {"record": name}})


def test_only_recording_is_bound_by_default(monkeypatch):
    config = parse(monkeypatch, {})
    assert config.hotkey == "f9"
    assert config.recovery_hotkey is None
    assert config.retry_hotkey is None
    assert config.undo_hotkey is None


def test_undo_key_from_the_config_or_the_command_line(monkeypatch):
    config = parse(monkeypatch, {"hotkeys": {"record": "f10", "undo": "pause"}})
    assert t.get_hotkey(config.undo_hotkey) == t.keyboard.Key.pause
    assert t.ready_message(config) == "Ready! Press F10 to record, PAUSE to undo."
    config = parse(monkeypatch, {"hotkeys": {"undo": "pause"}}, ["--undo-hotkey", "none"])
    assert t.get_hotkey(config.undo_hotkey) is None


def test_null_in_the_config_file_leaves_an_action_unbound(monkeypatch):
    config = parse(
        monkeypatch, {"hotkeys": {"record": "f10", "recovery": None, "retry": None}}
    )
    assert (config.hotkey, config.recovery_hotkey, config.retry_hotkey) == (
        "f10",
        None,
        None,
    )


def test_existing_configs_keep_their_keys(monkeypatch):
    config = parse(
        monkeypatch, {"hotkeys": {"record": "f10", "recovery": "f11", "retry": "f9"}}
    )
    assert (config.recovery_hotkey, config.retry_hotkey) == ("f11", "f9")


def test_command_line_can_unbind(monkeypatch):
    config = parse(
        monkeypatch, {"hotkeys": {"retry": "f9"}}, ["--retry-hotkey", "none"]
    )
    assert t.get_hotkey(config.retry_hotkey) is None


def test_ready_message_lists_only_bound_keys(monkeypatch):
    assert t.ready_message(parse(monkeypatch, {"hotkeys": {"record": "f10"}})) == (
        "Ready! Press F10 to record."
    )
    both = parse(
        monkeypatch, {"hotkeys": {"record": "f10", "recovery": "f11", "retry": "f9"}}
    )
    assert (
        t.ready_message(both)
        == "Ready! Press F10 to record, F11 to recover, F9 to retry."
    )


@pytest.mark.parametrize("name", ["xf86tools", "XF86_Tools", "0x1008ff81"])
def test_ready_message_names_x_keys_readably(monkeypatch, name):
    config = parse(monkeypatch, {"hotkeys": {"record": name, "retry": "xf86mail"}})
    assert t.ready_message(config) == (
        "Ready! Press XF86Tools to record, XF86Mail to retry."
    )


def test_record_mode_defaults_to_toggle(monkeypatch):
    config = parse(monkeypatch, {})
    assert (config.record_mode, config.hold_ms) == ("toggle", 500)


def test_record_mode_and_hold_time_come_from_the_config(monkeypatch):
    config = parse(monkeypatch, {"hotkeys": {"record_mode": "auto", "hold_ms": 400}})
    assert (config.record_mode, config.hold_ms) == ("auto", 400)


@pytest.mark.parametrize("hold_ms", [-1, "long", None, True, 0.5])
def test_bad_hold_time_stops(monkeypatch, hold_ms):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"hotkeys": {"hold_ms": hold_ms}})


def test_zero_hold_time_is_allowed(monkeypatch):
    assert parse(monkeypatch, {"hotkeys": {"hold_ms": 0}}).hold_ms == 0


def test_status_line_names_the_mode(monkeypatch):
    hold = parse(monkeypatch, {"hotkeys": {"record": "f10", "record_mode": "hold"}})
    assert t.record_prompt(hold) == "Hold F10 to talk"


def test_ready_message_names_the_mode(monkeypatch):
    auto = parse(monkeypatch, {"hotkeys": {"record": "f10", "record_mode": "auto"}})
    assert t.ready_message(auto) == "Ready! Tap F10 to record, or hold it to talk."
    hold = parse(monkeypatch, {"hotkeys": {"record": "f10", "record_mode": "hold", "recovery": "f11"}})
    assert t.ready_message(hold) == "Ready! Hold F10 to talk, press F11 to recover."


def test_auto_stop_defaults_to_60_s_of_silence_and_10_min(monkeypatch):
    config = parse(monkeypatch, {})
    assert (config.silence_stop_s, config.max_s) == (60, 600)


def test_auto_stop_comes_from_the_config_and_the_flags_win(monkeypatch):
    file_config = {"recording": {"silence_stop_s": 30, "max_s": 0}}
    assert (parse(monkeypatch, file_config).silence_stop_s, parse(monkeypatch, file_config).max_s) == (30, 0)
    config = parse(monkeypatch, file_config, ["--silence-stop-s", "0", "--max-recording-s", "120"])
    assert (config.silence_stop_s, config.max_s) == (0, 120)


@pytest.mark.parametrize("key", ["silence_stop_s", "max_s"])
@pytest.mark.parametrize("value", [-1, "long", None, True, 0.5])
def test_bad_auto_stop_limits_stop(monkeypatch, key, value):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"recording": {key: value}})


@pytest.mark.parametrize(
    "file_config, argv",
    [
        ({"hotkeys": {"record": "f9", "undo": "f9"}}, ()),
        ({"hotkeys": {"record": "pause"}}, ("--undo-hotkey", "Pause")),
    ],
)
def test_an_undo_key_equal_to_the_record_key_stops(monkeypatch, capsys, file_config, argv):
    with pytest.raises(SystemExit):
        parse(monkeypatch, file_config, argv)
    assert "hotkeys.undo must differ from hotkeys.record" in capsys.readouterr().err


def test_silence_warning_defaults_to_todays_rule(monkeypatch):
    assert parse(monkeypatch, {}).silence_warn_s is None
    assert parse(monkeypatch, {"recording": {"silence_stop_s": 10}}).silence_warn_s is None


def test_silence_warning_key_and_flag_agree(monkeypatch):
    file_config = {"recording": {"silence_stop_s": 15, "silence_warn_before_s": 5}}
    assert parse(monkeypatch, file_config).silence_warn_s == 10
    flag = parse(monkeypatch, {"recording": {"silence_stop_s": 15}},
                 ("--silence-warn-before-s", "5"))
    assert flag.silence_warn_s == 10
    over = parse(monkeypatch, file_config, ("--silence-warn-before-s", "3"))
    assert over.silence_warn_s == 12


def test_silence_warning_zero_is_off(monkeypatch):
    config = parse(monkeypatch, {"recording": {"silence_warn_before_s": 0}})
    assert config.silence_warn_s == float("inf")


def test_silence_warning_is_ignored_without_a_silence_stop(monkeypatch):
    config = parse(monkeypatch, {"recording": {"silence_stop_s": 0, "silence_warn_before_s": 99}})
    assert config.silence_stop_s == 0


@pytest.mark.parametrize("file_config, argv", [
    ({"recording": {"silence_stop_s": 10, "silence_warn_before_s": 10}}, ()),
    ({"recording": {"silence_stop_s": 10}}, ("--silence-warn-before-s", "10")),
    ({"recording": {"silence_warn_before_s": -1}}, ()),
    ({"recording": {"silence_warn_before_s": "soon"}}, ()),
    ({"recording": {"silence_warn_before_s": True}}, ()),
])
def test_bad_silence_warning_is_a_config_error(monkeypatch, capsys, file_config, argv):
    with pytest.raises(SystemExit):
        parse(monkeypatch, file_config, argv)
    assert "silence_warn_before_s" in capsys.readouterr().err
