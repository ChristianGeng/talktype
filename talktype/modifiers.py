"""Modifier keys left down on the XTEST keyboard, the device xdotool types with.

In #151 Alt stayed down on "Virtual core XTEST keyboard" after
dictations, so every key the user pressed arrived as Alt+key (Meta in
Emacs) and the desktop looked frozen. xdotool --clearmodifiers releases
the modifiers held when it starts and presses them again, on XTEST, when
it ends: a modifier the user let go of meanwhile stays down there. Keys
the user's fingers hold are down on the other keyboards too, so a
modifier is released only if no other keyboard has it down.

Parses the output of `xinput --query-state`, `xinput --list --short` and
`xmodmap -pm`; runs none of them.
"""

import re

XTEST_KEYBOARD = "Virtual core XTEST keyboard"

# Without xmodmap: the modifiers of the evdev keymap Xorg and Xwayland use.
FALLBACK = {
    50: "Shift_L",
    62: "Shift_R",
    37: "Control_L",
    105: "Control_R",
    66: "Caps_Lock",
    77: "Num_Lock",
    64: "Alt_L",
    108: "Alt_R",
    133: "Super_L",
    134: "Super_R",
    92: "ISO_Level3_Shift",
    203: "Mode_switch",
    204: "Alt_L",
    205: "Meta_L",
    206: "Super_L",
    207: "Hyper_L",
}


def modifier_keys(xmodmap_pm: str) -> dict[int, str]:
    """Keycode → key name for every key of every modifier `xmodmap -pm` lists.

    Lines look like `mod1        Alt_L (0x40),  Alt_R (0x6c)`.
    """
    keys = {}
    for line in xmodmap_pm.splitlines():
        for key, code in re.findall(r"(\S+) \((0x[0-9a-f]+)\)", line):
            keys.setdefault(int(code, 16), key)
    return keys


def keys_down(query_state: str) -> set[int]:
    """The keycodes `xinput --query-state` reports down (`key[64]=down`)."""
    return {int(code) for code in re.findall(r"key\[(\d+)\]=down", query_state)}


def stuck(down: set[int], modifiers: dict[int, str]) -> list[tuple[int, str]]:
    """The modifiers among the keys down, as (keycode, name), by keycode."""
    return [(code, modifiers[code]) for code in sorted(down) if code in modifiers]


def other_keyboards(listing: str) -> list[str]:
    """The ids of the slave keyboards in `xinput --list --short`, but the
    XTEST one: the devices the user's own keys come from.

    Lines look like `    ↳ AT Translated Set 2 keyboard  id=13  [slave  keyboard (3)]`.
    """
    ids = []
    for line in listing.splitlines():
        match = re.match(r"^\W*(.+?)\s+id=(\d+)\s+\[slave\s+keyboard", line)
        if match and match.group(1) != XTEST_KEYBOARD:
            ids.append(match.group(2))
    return ids
