"""modifiers: modifier keys left down on the XTEST keyboard (#151), parsed
from real xinput and xmodmap output. tests/test_stuck_modifiers.py has the
app releasing them."""

from talktype import modifiers

XMODMAP_PM = """xmodmap:  up to 4 keys per modifier, (keycodes in parentheses):

shift       Shift_L (0x32),  Shift_R (0x3e)
lock        Caps_Lock (0x42)
control     Control_L (0x25),  Control_R (0x69)
mod1        Alt_L (0x40),  Alt_R (0x6c),  Meta_L (0xcd)
mod2        Num_Lock (0x4d)
mod3
mod4        Super_L (0x85),  Super_R (0x86),  Super_L (0xce),  Hyper_L (0xcf)
mod5        ISO_Level3_Shift (0x5c),  Mode_switch (0xcb)
"""

QUERY_STATE = """1 class :
KeyClass
\tkey[0]=up
\tkey[37]=up
\tkey[38]=down
\tkey[64]=down
\tkey[65]=up
"""


def test_modifier_keys_from_xmodmap():
    keys = modifiers.modifier_keys(XMODMAP_PM)
    assert keys[64] == "Alt_L"
    assert keys[205] == "Meta_L"
    assert keys[206] == "Super_L"
    assert keys[50] == "Shift_L"
    assert 38 not in keys  # "a" is no modifier
    assert len(keys) == 15


def test_keys_down_from_xinput():
    assert modifiers.keys_down(QUERY_STATE) == {38, 64}
    assert modifiers.keys_down("1 class :\nKeyClass\n\tkey[64]=up\n") == set()


def test_stuck_is_the_modifiers_among_the_keys_down():
    keys = modifiers.modifier_keys(XMODMAP_PM)
    assert modifiers.stuck({38, 64, 133}, keys) == [(64, "Alt_L"), (133, "Super_L")]
    assert modifiers.stuck({38}, keys) == []


def test_the_fallback_has_the_alt_of_the_incident():
    assert modifiers.FALLBACK[64] == "Alt_L"
