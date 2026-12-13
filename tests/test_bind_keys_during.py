"""
Keys pressed while a bind is held, and the key escape_next_key escapes after
a bind, compared with main row by row (each row's comment gives main's
non-modifier key presses, with the modifiers held for each, where they
differ).

While a bind is held, a key other than the bind's own goes out with the
held output modifiers. The output modifiers stand in for the holders one
for one (first a holder of their own kind, then the rest in a fixed kind
order, Ctrl, Super, Alt, then other kinds by name); a holder left without
one (Cmd+Opt+Right => Ctrl+Page_Down: Opt) goes down as itself before that
key, a button or a wheel notch, and stays down until a mapped combo (the
bind's own press is one) lifts it, its own release or the bind's end, so
Cmd+Opt+W after Cmd+Opt+Right does not arrive as Ctrl+W.

Where main differs, it dropped a modifier of the gesture between presses
(Ctrl+Alt+Right, Super+Alt+L, Shift+Alt+Tab under the default timeouts),
dropped a physically held Shift from the key, or sent the second-pressed
holder instead of the one no output modifier stands for.
"""
import asyncio
import warnings

import pytest
from evdev.ecodes import EV_KEY, EV_REL
from lib.api import press, release, repeat
from lib.wheel_frames import scroll, scroll_partial
from lib.uinput_stub import UInputStub

from xwaykeyz.config_api import (C, bind, escape_next_combo, escape_next_key, keymap,
                                 reset_configuration, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.output import output_carries, setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}


def setup_function(module):
    global _out
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()


def teardown_function(module):
    held = sorted(Key(code).name for code in _out.held())
    assert held == [], f"left held down on the output: {held}"


def configure(setting, mapping):
    """mapping: {input: output}, an output starting with '=' a plain combo,
    ESCAPE_KEY and ESCAPE_COMBO the escape commands, anything else a bind."""
    timeouts(**SETTINGS[setting])
    commands = {"ESCAPE_KEY": escape_next_key, "ESCAPE_COMBO": escape_next_combo}
    keymap("default", {C(source): commands.get(target)
                       or (C(target[1:]) if target[0] == '=' else [bind, C(target)])
                       for source, target in mapping.items()})
    boot_config()


async def play(steps):
    for step in steps.split():
        if step == "WHEEL":
            scroll(1)
        elif step == "PARTIAL":
            scroll_partial(60)
        elif step[0] == 'w':
            await asyncio.sleep(float(step[1:]))
            continue
        else:
            {'+': press, '-': release, 'r': repeat}[step[0]](Key[step[1:]])
        await asyncio.sleep(0.01)


def sent():
    words = []
    for event_type, code, value in _out.queue:
        if event_type == EV_KEY:
            name = Key(code).name.replace("LEFT_", "L").replace("RIGHT_", "R")
            words.append({0: '-', 1: '+', 2: 'r'}[value] + name)
        elif event_type == EV_REL and output_carries(event_type, code):
            words.append("~wheel")
    return ' '.join(words)


def releases_of_keys_not_down():
    down, stray = set(), []
    for event_type, code, value in _out.queue:
        if event_type != EV_KEY:
            continue
        if value == 1:
            down.add(code)
        elif value == 0:
            if code not in down:
                stray.append(Key(code).name)
            down.discard(code)
    return stray


async def run_row(setting, mapping, steps, expected):
    configure(setting, mapping)
    await play(steps + " w1.5")
    assert sent() == expected.get(setting, expected["default"])
    assert releases_of_keys_not_down() == []


# ─── Toshy's binds with more holders than output modifiers ────────────────────

# Thunderbird's tab navigation, Cmd+Opt+Left/Right => Ctrl+Page_Up/Down: Ctrl
# stands for Cmd, Opt is the leftover holder. In both press orders, with an
# unmapped key, a mapped combo of the same modifiers (Cmd+Opt+Q => Ctrl+Shift+Q),
# an arrow, Escape, Enter, a button and a wheel event; then the leftover holder
# released before, between and after the bind's presses, and two keys held at
# once.
LEFTOVER_ROWS = [
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | T',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +T -T +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -T -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -T -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | Q',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | DOWN',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +DOWN -DOWN -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +DOWN -DOWN -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | ESC',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ESC -ESC -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ESC -ESC -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | ENTER',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ENTER -ENTER -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ENTER -ENTER -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | BTN_LEFT',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | RIGHT_CTRL first | WHEEL',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT ~wheel -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT ~wheel -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | T',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +T -T +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -T -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -T -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | Q',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | DOWN',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +DOWN -DOWN -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +DOWN -DOWN -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | ESC',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ESC -ESC -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ESC -ESC -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | ENTER',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ENTER -ENTER -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +ENTER -ENTER -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | BTN_LEFT',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Alt-Right => C-Page_Down | LEFT_ALT first | WHEEL',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT ~wheel -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT ~wheel -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | T',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +T -T +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +T -T -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +T -T -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | Q',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +Q -Q +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LSHIFT +Q -Q -LSHIFT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LSHIFT +Q -Q -LSHIFT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | DOWN',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +DOWN -DOWN +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +DOWN -DOWN -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +DOWN -DOWN -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | ESC',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +ESC -ESC +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +ESC -ESC -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +ESC -ESC -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | ENTER',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +ENTER -ENTER +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +ENTER -ENTER -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +ENTER -ENTER -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | BTN_LEFT',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT +BTN_LEFT -BTN_LEFT +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | RIGHT_CTRL first | WHEEL',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +LEFT -LEFT WHEEL +LEFT -LEFT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT ~wheel -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT ~wheel -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_UP LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_UP :J; default: main LCTRL:PAGE_UP LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | T',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +T -T +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +T -T -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +T -T -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | Q',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +Q -Q +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LSHIFT +Q -Q -LSHIFT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LSHIFT +Q -Q -LSHIFT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_UP LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_UP :J; default: main LCTRL:PAGE_UP LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | DOWN',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +DOWN -DOWN +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +DOWN -DOWN -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +DOWN -DOWN -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_UP LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_UP :J; default: main LCTRL:PAGE_UP LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | ESC',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +ESC -ESC +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +ESC -ESC -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +ESC -ESC -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_UP LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_UP :J; default: main LCTRL:PAGE_UP LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | ENTER',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +ENTER -ENTER +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +ENTER -ENTER -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +ENTER -ENTER -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_UP LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_UP :J; default: main LCTRL:PAGE_UP LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | BTN_LEFT',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT +BTN_LEFT -BTN_LEFT +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT +BTN_MOUSE -BTN_MOUSE -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: main LCTRL:PAGE_UP LCTRL+RCTRL:PAGE_UP :J
    ('RC-Alt-Left => C-Page_Up | LEFT_ALT first | WHEEL',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +LEFT -LEFT WHEEL +LEFT -LEFT -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_UP -PAGE_UP +LALT ~wheel -LALT +PAGE_UP -PAGE_UP -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_UP -PAGE_UP +LALT ~wheel -LALT +PAGE_UP -PAGE_UP -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('cmd_opt_right_then_cmd_opt_w unmapped',
        {'RC-Alt-Right': 'C-Page_Down'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +W -W -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +W -W -LCTRL -LALT -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +W -W -LCTRL -LALT +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:RIGHT LCTRL+RCTRL:T :J; default: main LCTRL:PAGE_DOWN LCTRL:RIGHT LCTRL:T :J
    ('leftover released before the presses',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT -LEFT_ALT +RIGHT -RIGHT +T -T -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN -LCTRL +RIGHT -RIGHT +T -T -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN -LCTRL +RCTRL +RIGHT -RIGHT +T -T -RCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LALT+LCTRL+RCTRL:T LCTRL+RCTRL:RIGHT :J; default: main LCTRL:PAGE_DOWN LALT+LCTRL:T LCTRL:RIGHT :J
    ('leftover released between foreign keys',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +T -LEFT_ALT -T +RIGHT -RIGHT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -LCTRL -LALT -T +RIGHT -RIGHT -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T -LCTRL -LALT -T +RCTRL +RIGHT -RIGHT -RCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN :J
    ('leftover released after, key held across a press',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT +T rT +RIGHT -RIGHT -T w0.4 +DOWN -DOWN -RIGHT_CTRL -LEFT_ALT +J -J',
        {"toshy": '+LALT +RCTRL -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T rT -LALT +PAGE_DOWN -PAGE_DOWN -T +LALT +DOWN -DOWN -LCTRL -RCTRL -LALT +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T rT -LALT +PAGE_DOWN -PAGE_DOWN -T +LALT +DOWN -DOWN -LCTRL -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('two foreign keys overlap',
        {'RC-Alt-Right': 'C-Page_Down', 'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Q': '=C-Shift-Q', 'RC-Alt-W': '=C-W'},
        '+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +T +K -T rK -K +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LALT -LALT +LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T +K -T rK -K -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LALT +T +K -T rK -K -LALT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
]


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("mapping, steps, expected", [row[1:] for row in LEFTOVER_ROWS],
                         ids=[row[0] for row in LEFTOVER_ROWS])
async def test_leftover_holder_goes_out_with_other_keys(mapping, steps, expected, setting):
    await run_row(setting, mapping, steps, expected)


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
async def test_cmd_opt_w_after_cmd_opt_right_is_not_ctrl_w(setting):
    """Cmd+Opt+Right, then Cmd+Opt+W with W unmapped: Ctrl+Alt+W, not Ctrl+W
    (which would close the tab)."""
    configure(setting, {"RC-Alt-Right": "C-Page_Down"})
    await play("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +W -W -LEFT_ALT -RIGHT_CTRL w1.5")
    out = sent().split()
    at = out.index("+W")
    held = set()
    for word in out[:at]:
        if word[1:] in ("LCTRL", "RCTRL", "LALT"):
            (held.add if word[0] == '+' else held.discard)(word[1:])
    assert "LALT" in held and held & {"LCTRL", "RCTRL"}


# A tie: no output modifier shares a kind with a holder (Super+Cmd+Grave =>
# Alt+Grave, not one of Toshy's binds). Alt stands for the Ctrl-kind holder
# (Cmd), Super is the leftover, in either press order; main sent the
# second-pressed holder.
TIE_ROWS = [
    # toshy: main LALT:GRAVE LALT+RCTRL:T LALT:GRAVE :J; default: main LALT:GRAVE LALT+RCTRL:T LALT:GRAVE :J
    ('Super-RC-Grave => Alt-Grave | LEFT_META first | T',
        {'Super-RC-Grave': 'Alt-Grave'},
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE +T -T +GRAVE -GRAVE -RIGHT_CTRL -LEFT_META +J -J',
        {"toshy": '+LMETA +RCTRL -LMETA -RCTRL +LALT +GRAVE -GRAVE +LMETA +T -T -LMETA +GRAVE -GRAVE -LALT +J -J',
         "default": '+LALT +GRAVE -GRAVE +LMETA +T -T -LMETA +GRAVE -GRAVE -LALT +J -J'}),
    # toshy: main LALT:GRAVE LALT+RCTRL:LEFT LALT:GRAVE :J; default: main LALT:GRAVE LALT+RCTRL:LEFT LALT:GRAVE :J
    ('Super-RC-Grave => Alt-Grave | LEFT_META first | LEFT',
        {'Super-RC-Grave': 'Alt-Grave'},
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE +LEFT -LEFT +GRAVE -GRAVE -RIGHT_CTRL -LEFT_META +J -J',
        {"toshy": '+LMETA +RCTRL -LMETA -RCTRL +LALT +GRAVE -GRAVE +LMETA +LEFT -LEFT -LMETA +GRAVE -GRAVE -LALT +J -J',
         "default": '+LALT +GRAVE -GRAVE +LMETA +LEFT -LEFT -LMETA +GRAVE -GRAVE -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Super-RC-Grave => Alt-Grave | RIGHT_CTRL first | T',
        {'Super-RC-Grave': 'Alt-Grave'},
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE +T -T +GRAVE -GRAVE -LEFT_META -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE +LMETA +T -T -LMETA +GRAVE -GRAVE -LALT +J -J',
         "default": '+LALT +GRAVE -GRAVE +LMETA +T -T -LMETA +GRAVE -GRAVE -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Super-RC-Grave => Alt-Grave | RIGHT_CTRL first | LEFT',
        {'Super-RC-Grave': 'Alt-Grave'},
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE +LEFT -LEFT +GRAVE -GRAVE -LEFT_META -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE +LMETA +LEFT -LEFT -LMETA +GRAVE -GRAVE -LALT +J -J',
         "default": '+LALT +GRAVE -GRAVE +LMETA +LEFT -LEFT -LMETA +GRAVE -GRAVE -LALT +J -J'}),
]


# Same kind first: Opt+Cmd+Grave => Alt+Grave (not Toshy's): Alt stands for
# Opt, Cmd is the leftover and goes out as Right Ctrl, in either press order.
TIE_ROWS += [
    ("same kind first, Opt pressed first",
        {"RC-Alt-Grave": "Alt-Grave"},
        "+LEFT_ALT +RIGHT_CTRL +GRAVE -GRAVE +T -T +GRAVE -GRAVE -RIGHT_CTRL -LEFT_ALT +J -J",
        {"toshy": "+LALT +RCTRL -RCTRL +GRAVE -GRAVE +RCTRL +T -T -RCTRL +GRAVE -GRAVE -LALT +J -J",
         "default": "+LALT +GRAVE -GRAVE +RCTRL +T -T -RCTRL +GRAVE -GRAVE -LALT +J -J"}),
    ("same kind first, Cmd pressed first",
        {"RC-Alt-Grave": "Alt-Grave"},
        "+RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE +T -T +GRAVE -GRAVE -LEFT_ALT -RIGHT_CTRL +J -J",
        {"toshy": "+RCTRL +LALT -RCTRL +GRAVE -GRAVE +RCTRL +T -T -RCTRL +GRAVE -GRAVE -LALT +J -J",
         "default": "+LALT +GRAVE -GRAVE +RCTRL +T -T -RCTRL +GRAVE -GRAVE -LALT +J -J"}),
]


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("mapping, steps, expected", [row[1:] for row in TIE_ROWS],
                         ids=[row[0] for row in TIE_ROWS])
async def test_tie_goes_to_the_ctrl_kind_holder(mapping, steps, expected, setting):
    await run_row(setting, mapping, steps, expected)


# ─── Toshy's single-holder binds: as on main where main is right ──────────────

# The app switcher sends the same as main for each key inside it. The others
# show the differences that stay: main dropped Alt between presses (Budgie's
# Ctrl+Alt+Right, KDE's Super+Alt+L, Shift+Alt+Tab under the default),
# dropped the physically held Shift (tab navigation), or held the output's
# Shift between presses only because it was written first (Ctrl+Shift+Left).
SINGLE_HOLDER_ROWS = [
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | T',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +T -T +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | Q',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +Q -Q +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +F4 -F4 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F4 -F4 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | RIGHT',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +RIGHT -RIGHT +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +RIGHT -RIGHT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +RIGHT -RIGHT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | ESC',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +ESC -ESC +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | ENTER',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +ENTER -ENTER +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Tab => Alt-Tab | GRAVE',
        {'RC-Tab': 'Alt-Tab', 'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4'},
        '+RIGHT_CTRL +TAB -TAB +GRAVE -GRAVE +TAB -TAB -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL -RCTRL +LALT +TAB -TAB +GRAVE -GRAVE +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +GRAVE -GRAVE +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT+LSHIFT:TAB LSHIFT+RCTRL:T LALT+LSHIFT:TAB :J; default: main LALT+LSHIFT:TAB LSHIFT+RCTRL:T LALT+LSHIFT:TAB :J
    ('Shift-RC-Tab => Shift-Alt-Tab | T',
        {'Shift-RC-Tab': 'Shift-Alt-Tab', 'RC-Tab': 'Alt-Tab', 'RC-Grave': 'Alt-Grave', 'Shift-RC-Grave': 'Shift-Alt-Grave', 'RC-Q': '=Alt-F4', 'Shift-RC-Q': '=C-Shift-Q'},
        '+LEFT_SHIFT +RIGHT_CTRL +TAB -TAB +T -T +TAB -TAB -RIGHT_CTRL -LEFT_SHIFT +J -J',
        {"toshy": '+LSHIFT +RCTRL -RCTRL +LALT +TAB -TAB +T -T +TAB -TAB -LALT -LSHIFT +J -J',
         "default": '+LALT +LSHIFT +TAB -TAB -LSHIFT +LSHIFT +T -T +TAB -TAB -LALT -LSHIFT +J -J'}),
    # toshy: main LCTRL+RCTRL:TAB LCTRL+RCTRL:T LCTRL+RCTRL:TAB :J; default: main LCTRL:TAB LCTRL+RCTRL:T LCTRL+RCTRL:TAB :J
    ('Shift-RC-Right_Brace => C-Tab | T',
        {'Shift-RC-Right_Brace': 'C-Tab', 'RC-Q': '=Alt-F4', 'Shift-RC-Q': '=C-Shift-Q'},
        '+LEFT_SHIFT +RIGHT_CTRL +RIGHT_BRACE -RIGHT_BRACE +T -T +RIGHT_BRACE -RIGHT_BRACE -RIGHT_CTRL -LEFT_SHIFT +J -J',
        {"toshy": '+LSHIFT +RCTRL -LSHIFT +LCTRL +TAB -TAB +LSHIFT +T -T -LSHIFT +TAB -TAB +LSHIFT -LCTRL -RCTRL -LSHIFT +J -J',
         "default": '+LCTRL +TAB -TAB +LSHIFT +T -T -LSHIFT +TAB -TAB +LSHIFT -LCTRL -LSHIFT +J -J'}),
    # toshy: main LCTRL+LSHIFT:LEFT LCTRL+LSHIFT:T LCTRL+LSHIFT:LEFT :J; default: main LCTRL+LSHIFT:LEFT LSHIFT:T LCTRL+LSHIFT:LEFT :J
    ('LC-Grave => Shift-C-Left | T',
        {'LC-Grave': 'Shift-C-Left', 'LC-Q': '=Alt-F4'},
        '+LEFT_CTRL +GRAVE -GRAVE +T -T +GRAVE -GRAVE -LEFT_CTRL +J -J',
        {"toshy": '+LCTRL +LSHIFT +LEFT -LEFT -LSHIFT +T -T +LSHIFT +LEFT -LEFT -LSHIFT -LCTRL +J -J',
         "default": '+LCTRL +LSHIFT +LEFT -LEFT -LSHIFT +T -T +LSHIFT +LEFT -LEFT -LSHIFT -LCTRL +J -J'}),
    # toshy: main LALT+LCTRL:RIGHT LCTRL:T LALT+LCTRL:RIGHT :J; default: main LALT+LCTRL:RIGHT LCTRL:T LALT+LCTRL:RIGHT :J
    ('LC-Right => C-Alt-Right | T',
        {'LC-Right': 'C-Alt-Right', 'LC-Q': '=Alt-F4'},
        '+LEFT_CTRL +RIGHT -RIGHT +T -T +RIGHT -RIGHT -LEFT_CTRL +J -J',
        {"toshy": '+LCTRL +LALT +RIGHT -RIGHT +T -T +RIGHT -RIGHT -LALT -LCTRL +J -J',
         "default": '+LCTRL +LALT +RIGHT -RIGHT +T -T +RIGHT -RIGHT -LALT -LCTRL +J -J'}),
    # toshy: main LALT+LMETA:L LMETA:T LALT+LMETA:L :J; default: main LALT+LMETA:L LMETA:T LALT+LMETA:L :J
    ('LC-Space => Super-Alt-L | T',
        {'LC-Space': 'Super-Alt-L', 'LC-Q': '=Alt-F4'},
        '+LEFT_CTRL +SPACE -SPACE +T -T +SPACE -SPACE -LEFT_CTRL +J -J',
        {"toshy": '+LCTRL -LCTRL +LMETA +LALT +L -L +T -T +L -L -LALT -LMETA +J -J',
         "default": '+LMETA +LALT +L -L +T -T +L -L -LALT -LMETA +J -J'}),
    # toshy: main LCTRL+LMETA:UP LMETA:DOWN LCTRL+LMETA:UP :J; default: main LCTRL+LMETA:UP LMETA:DOWN LCTRL+LMETA:UP :J
    ('Super-Right => Super-C-Up | DOWN',
        {'Super-Right': 'Super-C-Up', 'Super-Q': '=Alt-F4'},
        '+LEFT_META +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -LEFT_META +J -J',
        {"toshy": '+LMETA +LCTRL +UP -UP +DOWN -DOWN +UP -UP -LCTRL -LMETA +J -J',
         "default": '+LMETA +LCTRL +UP -UP +DOWN -DOWN +UP -UP -LCTRL -LMETA +J -J'}),
]


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("mapping, steps, expected", [row[1:] for row in SINGLE_HOLDER_ROWS],
                         ids=[row[0] for row in SINGLE_HOLDER_ROWS])
async def test_keys_inside_single_holder_binds(mapping, steps, expected, setting):
    await run_row(setting, mapping, steps, expected)


# ─── escape_next_key after a bind ─────────────────────────────────────────────

# The escape combo's own modifiers stay stripped from the escaped key, also
# when they are held off the output since a bind ended; they come back for a
# later key. Modifiers pressed after the trigger go out with it.
# escape_next_combo sends the physical combo, so they go with it.
ESCAPE_MAP = {"Super-RC-Grave": "Alt-Grave", "Super-Backslash": "ESCAPE_KEY",
              "Super-Slash": "ESCAPE_COMBO"}
ESCAPE_ROWS = [
    # toshy: main LALT:GRAVE LMETA:K; default: keys as on main; irregular: main LALT:GRAVE LMETA:K
    ('reviewer_rc_first',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -RIGHT_CTRL w0.4 +BACKSLASH -BACKSLASH +K -K -LEFT_META',
        {'toshy': '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE -LALT +K -K', 'default': '+LALT +GRAVE -GRAVE -LALT +K -K', 'irregular': '+LALT +GRAVE -GRAVE -LALT +K -K'}),
    # toshy: main LALT:GRAVE LALT:K; default: main LALT:GRAVE LALT:K; irregular: main LALT:GRAVE LALT:K
    ('super_first',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL w0.4 +BACKSLASH -BACKSLASH +K -K -LEFT_META',
        {'toshy': '+LMETA +RCTRL -LMETA -RCTRL +LALT +GRAVE -GRAVE -LALT +K -K', 'default': '+LALT +GRAVE -GRAVE -LALT +K -K', 'irregular': '+LALT +GRAVE -GRAVE -LALT +K -K'}),
    # toshy: main LALT:GRAVE LALT:GRAVE LMETA+LSHIFT:K; default: keys as on main; irregular: keys as on main
    ('second_mod_after_trigger',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -RIGHT_CTRL w0.2 +BACKSLASH -BACKSLASH +LEFT_SHIFT +K -K -LEFT_SHIFT -LEFT_META',
        {'toshy': '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE +GRAVE -GRAVE -LALT +LSHIFT +K -K -LSHIFT', 'default': '+LALT +GRAVE -GRAVE +GRAVE -GRAVE -LALT +LSHIFT +K -K -LSHIFT', 'irregular': '+LALT +GRAVE -GRAVE +GRAVE -GRAVE -LALT +LSHIFT +K -K -LSHIFT'}),
    # toshy: keys as on main; default: keys as on main; irregular: keys as on main
    ('trigger_mod_released_before_key',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL w0.3 +BACKSLASH -BACKSLASH -LEFT_META +J -J',
        {'toshy': '+LMETA +RCTRL -LMETA -RCTRL +LALT +GRAVE -GRAVE -LALT +J -J', 'default': '+LALT +GRAVE -GRAVE -LALT +J -J', 'irregular': '+LALT +GRAVE -GRAVE -LALT +J -J'}),
    # toshy: main LALT:GRAVE LMETA:K LMETA:A; default: keys as on main; irregular: main LALT:GRAVE LMETA:K LMETA:A
    ('later_key_after_escaped',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -RIGHT_CTRL w0.4 +BACKSLASH -BACKSLASH +K -K +A rA -A -LEFT_META',
        {'toshy': '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE -LALT +K -K +LMETA +A rA -A -LMETA', 'default': '+LALT +GRAVE -GRAVE -LALT +K -K +LMETA +A rA -A -LMETA', 'irregular': '+LALT +GRAVE -GRAVE -LALT +K -K +LMETA +A rA -A -LMETA'}),
    # toshy: keys as on main; default: keys as on main; irregular: keys as on main
    ('no_bind_escape',
        '+LEFT_META +BACKSLASH -BACKSLASH +A -A +K -K -LEFT_META',
        {'toshy': '+LMETA +A -A +K -K -LMETA', 'default': '+A -A +LMETA +K -K -LMETA', 'irregular': '+A -A +LMETA +K -K -LMETA'}),
    # toshy: keys as on main; default: keys as on main; irregular: keys as on main
    ('no_bind_escape_shift_after',
        '+LEFT_META +BACKSLASH -BACKSLASH +LEFT_SHIFT +A -A -LEFT_SHIFT -LEFT_META',
        {'toshy': '+LMETA +LSHIFT +A -A -LSHIFT -LMETA', 'default': '+LSHIFT +A -A +LMETA -LSHIFT -LMETA', 'irregular': '+LSHIFT +A -A +LMETA -LSHIFT -LMETA'}),
    # toshy: keys as on main; default: keys as on main; irregular: keys as on main
    ('escape_combo_after_bind',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -RIGHT_CTRL w0.4 +SLASH -SLASH +K -K -LEFT_META',
        {'toshy': '+RCTRL +LMETA -RCTRL -LMETA +LALT +GRAVE -GRAVE -LALT +LMETA +K -K -LMETA', 'default': '+LALT +GRAVE -GRAVE -LALT +LMETA +K -K -LMETA', 'irregular': '+LALT +GRAVE -GRAVE -LALT +LMETA +K -K -LMETA'}),
    # toshy: main LALT:GRAVE LALT+LSHIFT:K; default: main LALT:GRAVE LALT+LSHIFT:K; irregular: main LALT:GRAVE LALT+LSHIFT:K
    ('escape_combo_after_bind_super_first',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL +SLASH -SLASH +LEFT_SHIFT +K -K -LEFT_SHIFT -LEFT_META',
        {'toshy': '+LMETA +RCTRL -LMETA -RCTRL +LALT +GRAVE -GRAVE -LALT +LSHIFT +LMETA +K -K -LSHIFT -LMETA', 'default': '+LALT +GRAVE -GRAVE -LALT +LSHIFT +LMETA +K -K -LSHIFT -LMETA', 'irregular': '+LALT +GRAVE -GRAVE -LALT +LSHIFT +LMETA +K -K -LSHIFT -LMETA'}),
    # toshy: keys as on main; default: keys as on main; irregular: keys as on main
    ('escape_combo_no_bind',
        '+LEFT_META +SLASH -SLASH +K -K -LEFT_META',
        {'toshy': '+LMETA +K -K -LMETA', 'default': '+LMETA +K -K -LMETA', 'irregular': '+LMETA +K -K -LMETA'}),
]


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("steps, expected", [row[1:] for row in ESCAPE_ROWS],
                         ids=[row[0] for row in ESCAPE_ROWS])
async def test_escape_after_bind(steps, expected, setting):
    await run_row(setting, ESCAPE_MAP, steps, expected)

# End of File #
