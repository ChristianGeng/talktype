"""Key names as get_hotkey accepts them (keynames.py).

Written for mutation testing (#107): each test kills a mutant that survived
the wizard's tests, which use these functions only along the way.
"""

import os
import sys

import pytest

if sys.platform != "linux" or not os.environ.get("DISPLAY"):
    # X keysyms exist on Linux only; the other systems' paths are tested
    # here by setting keynames.SYSTEM.
    pytest.skip(
        "keynames needs Linux and an X display for pynput", allow_module_level=True
    )

from pynput import keyboard  # noqa: E402

from talktype import keynames  # noqa: E402

XF86_TOOLS = 0x1008FF81


@pytest.mark.parametrize(
    "name, keysym",
    [
        ("0xzz", 0),  # not hex: no keysym
        ("0x0", 0),  # keysym 0 is no key
        ("0x1008ff81", 0x1008FF81),
        ("NoSuchKey", 0),  # no X name
        ("ADIAERESIS", 0),  # adiaeresis or Adiaeresis: case can't tell
        ("adiaeresis", 0xE4),  # the exact name tells
    ],
)
def test_x_keysym(name, keysym):
    assert keynames.x_keysym(name) == keysym


@pytest.mark.parametrize("name", [None, 9, "", "  ", "none", "null", "NULL"])
def test_unbound_names_have_no_identity(name):
    assert keynames.key_identity(name) is None


def test_a_pynput_name_is_its_key_in_any_case():
    # cmd has no X keysym of that name: only pynput's Key knows it.
    assert keynames.key_identity("Cmd") is keyboard.Key.cmd


def test_an_x_name_of_a_pynput_key_is_that_key():
    # Prior is X's other name for Page_Up.
    assert keynames.key_identity("Prior") is keyboard.Key.page_up
    assert keynames.same_key("Prior", "page_up")


def test_an_unknown_name_is_itself_in_lower_case():
    assert keynames.key_identity("NoSuchKey") == "nosuchkey"


def test_without_x_names_are_not_looked_up(monkeypatch):
    # Windows and macOS have no X keysyms: the name stays a name.
    monkeypatch.setattr(keynames, "SYSTEM", "Windows")
    assert keynames.key_identity("XF86Tools") == "xf86tools"
    assert keynames.hotkey_label("XF86Tools") == "XF86TOOLS"


def test_a_keysym_without_a_name_is_shown_as_its_number():
    assert keynames.x_keysym_name(0x12345678) == "0x12345678"


def test_an_unknown_name_is_labelled_in_upper_case():
    assert keynames.hotkey_label("nosuchkey") == "NOSUCHKEY"


def test_a_char_key_without_a_keysym_has_no_name():
    assert keynames.hotkey_name(keyboard.KeyCode.from_char("a")) is None


def test_x_keysym_reads_python_xlib_spellings_and_any_case():
    assert (
        keynames.x_keysym("XF86_Tools") == keynames.x_keysym("xf86_tools") == XF86_TOOLS
    )
    assert keynames.x_keysym("pause") == 0xFF13  # X writes Pause


def test_an_x_name_without_a_pynput_key_is_its_keysym():
    assert keynames.key_identity("XF86Tools") == XF86_TOOLS


def test_an_unbound_key_is_the_same_as_no_key():
    assert not keynames.same_key("none", "f10")
    assert not keynames.same_key(None, None)


def test_labels_and_names_of_x_keys():
    assert keynames.x_keysym_name(0xFF13) == "Pause"
    assert keynames.hotkey_label("f10") == "F10"
    assert keynames.hotkey_label("xf86tools") == "XF86Tools"
    assert keynames.hotkey_name(keyboard.KeyCode.from_vk(XF86_TOOLS)) == "XF86Tools"
    assert keynames.hotkey_name(keyboard.Key.f10) == "f10"
