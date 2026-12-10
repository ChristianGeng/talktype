"""Modifier keys left down on the XTEST keyboard, the device xdotool types with.

In #151 Alt stayed down on "Virtual core XTEST keyboard" after
dictations, so every key the user pressed arrived as Alt+key (Meta in
Emacs) and the desktop looked frozen. xdotool --clearmodifiers releases
the modifiers held when it starts and presses them again when it ends;
whatever left one down, a key the user holds physically is on another
device. So only the XTEST device is read, and what is down there is
nobody's finger.

Parses the output of `xinput --query-state` and `xmodmap -pm`; runs
neither.
"""

import re

XTEST_KEYBOARD = "Virtual core XTEST keyboard"

# Without xmodmap: the modifiers of the evdev keymap Xorg and Xwayland use.
FALLBACK = {
    50: "Shift_L",
    62: "Shift_R",
    37: "Control_L",
    105: "Control_R",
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
