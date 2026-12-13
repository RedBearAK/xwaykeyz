"""
Which modifiers a bind holds, and for how long. The rule is stated once, in
simple_sticky()'s docstring in transform.py: every input modifier that is not
a Shift holds the bind, every output modifier that is not a Shift is held,
and the bind ends at the first release of a holding identity.

Each row runs under three timeout settings, and every test checks that
nothing is left held on the output. A table over the bind combos of Toshy's
config, and over the binds below, checks the rule's invariants in each
press order.
"""
import asyncio
import itertools
import warnings

import pytest
from lib.api import press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz import output, transform
from xwaykeyz.config_api import (
    C, bind, keymap, multipurpose_modmap, reset_configuration, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
each_setting = pytest.mark.parametrize("setting", list(SETTINGS))

# The switcher binds as Toshy writes them, and binds with more modifiers on
# one side than the other.
COMBO_PAIRS = [
    ("RC-Tab",                  "Alt-Tab"),
    ("Shift-RC-Tab",            "Shift-Alt-Tab"),
    ("Super-RC-Grave",          "Alt-Grave"),
    ("RC-Space",                "Super-Alt-L"),
    ("Shift-RC-Right_Brace",    "Alt-RShift-Tab"),
    ("Shift-RC-Left_Brace",     "C-Shift-Tab"),
    ("Shift-RC-Left",           "C-Tab"),
    ("Super-Shift-Tab",         "Shift-C-Tab"),
    ("RC-Backslash",            "F5"),
    ("Shift-F6",                "Alt-F6"),
    ("LC-RC-Grave",             "Super-Grave"),
    ("Shift-LC-Tab",            "Shift-Left"),
    ("RC-Page_Down",            "Shift-Page_Down"),
    ("LShift-Insert",           "RShift-F5"),
    ("LShift-Delete",           "Shift-F9"),
    ("Shift-RC-Equal",          "F7"),
    ("Alt-Super-F2",            "Alt-C-F2"),
]
COMBOS = {C(source): [bind, C(target)] for source, target in COMBO_PAIRS}


def pick(expected, setting):
    if isinstance(expected, dict):
        return expected.get(setting, expected.get("other"))
    return expected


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


def configure(setting, multi=None):
    if multi:
        multipurpose_modmap("default", {key: list(ids) for key, ids in multi.items()})
    timeouts(**SETTINGS[setting])
    keymap("default", dict(COMBOS))
    boot_config()


async def play(steps):
    for step in steps.split():
        kind, rest = step[0], step[1:]
        if kind == 'w':
            await asyncio.sleep(float(rest))
        else:
            {'+': press, '-': release, 'r': repeat}[kind](Key[rest])
        await asyncio.sleep(0.01)


def sent():
    return ' '.join({0: '-', 1: '+', 2: 'r'}[int(action)] + key.name
                    for action, key in _out.keys())


# (name, steps, expected output, output key pressed once and released once,
# or None). Each row's comment ends with what main gives, as the modifiers
# on the output at each key press.
ROWS = [
    # Cmd+Shift+Tab, Cmd first: Cmd holds Alt; Shift released and pressed again turns the
    #   direction.
    # main: Alt-Shift+TAB Alt+TAB Alt-Shift+TAB and 1 stray release
    ('cmd_first_shift_up_and_down_again',
        '+RIGHT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT'}, 'LEFT_ALT'),
    # the same with Shift pressed first: Shift does not hold the bind.
    # main: default: Alt-Shift+TAB Alt+TAB Alt-Shift+TAB; toshy: Alt-Shift+TAB Alt+TAB Alt-
    #   Shift+TAB and 1 stray release, leaves RIGHT_CTRL held; irregular: Alt-Shift+TAB
    #   Alt+TAB Alt-Shift+TAB
    ('shift_first_shift_up_and_down_again',
        '+LEFT_SHIFT +RIGHT_CTRL +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT'}, 'LEFT_ALT'),
    # Shift first, Shift autorepeating, Cmd released first: the bind ends at Cmd's release.
    # main: default: Alt-Shift+TAB Alt-Shift+TAB; toshy: Alt-Shift+TAB Alt-Shift+TAB and 1
    #   stray release; irregular: Alt-Shift+TAB Alt-Shift+TAB
    ('shift_first_shift_repeats_cmd_up_first',
        '+LEFT_SHIFT +RIGHT_CTRL +TAB -TAB rLEFT_SHIFT +TAB -TAB -RIGHT_CTRL -LEFT_SHIFT',
        {"other": '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB rLEFT_SHIFT +TAB -TAB -LEFT_ALT -LEFT_SHIFT'}, 'LEFT_ALT'),
    # Cmd first and released first.
    # main: default: Alt-Shift+TAB Alt-Shift+TAB; toshy: Alt-Shift+TAB Alt-Shift+TAB and 1
    #   stray release; irregular: Alt-Shift+TAB Alt-Shift+TAB
    ('cmd_first_cmd_up_first',
        '+RIGHT_CTRL +LEFT_SHIFT +TAB -TAB +TAB -TAB -RIGHT_CTRL -LEFT_SHIFT',
        {"other": '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -RIGHT_CTRL +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT -LEFT_SHIFT'}, 'LEFT_ALT'),
    # the holder released and pressed again while Shift stays: a new bind.
    # main: Alt-Shift+TAB Alt-Shift+TAB
    ('holder_released_and_pressed_again',
        '+RIGHT_CTRL +LEFT_SHIFT +TAB -TAB -RIGHT_CTRL +RIGHT_CTRL +TAB -TAB -RIGHT_CTRL -LEFT_SHIFT',
        {"other": '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT +LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_ALT -LEFT_SHIFT'}, None),
    # Super+Shift+Tab => Shift+Ctrl+Tab: Super holds Ctrl, Shift first.
    # main: default: LC-Shift+TAB LC-Shift+TAB; toshy: LC-Shift+TAB LC-Shift+TAB and 1 stray
    #   release; irregular: LC-Shift+TAB LC-Shift+TAB
    ('super_shift_tab_shift_first',
        '+LEFT_SHIFT +LEFT_META +TAB -TAB +TAB -TAB -LEFT_META -LEFT_SHIFT',
        {"other": '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_CTRL',
         "toshy": '+LEFT_SHIFT +LEFT_META -LEFT_META +LEFT_CTRL +TAB -TAB +TAB -TAB -LEFT_CTRL -LEFT_SHIFT'}, 'LEFT_CTRL'),
    # the same, Super first.
    # main: default: LC-Shift+TAB LC-Shift+TAB; toshy: LC-Shift+TAB LC-Shift+TAB and 1 stray
    #   release; irregular: LC-Shift+TAB LC-Shift+TAB
    ('super_shift_tab_super_first',
        '+LEFT_META +LEFT_SHIFT +TAB -TAB +TAB -TAB -LEFT_SHIFT -LEFT_META',
        {"other": '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_CTRL',
         "toshy": '+LEFT_META +LEFT_SHIFT -LEFT_META +LEFT_CTRL +TAB -TAB +TAB -TAB -LEFT_SHIFT -LEFT_CTRL'}, 'LEFT_CTRL'),
    # two input modifiers that are not Shift: both hold; releasing one ends the bind (Super
    #   first).
    # main: Alt+GRAVE RC+GRAVE
    ('two_holders_meta_first',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -LEFT_META +GRAVE -GRAVE -RIGHT_CTRL',
        {"other": '+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL',
         "toshy": '+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL'}, 'LEFT_ALT'),
    # the same, Right Ctrl first: the key after the release carries the Super still held.
    # main: Alt+GRAVE Alt+GRAVE
    ('two_holders_ctrl_first',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -LEFT_META +GRAVE -GRAVE -RIGHT_CTRL',
        {"other": '+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL',
         "toshy": '+RIGHT_CTRL +LEFT_META -RIGHT_CTRL -LEFT_META +LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL'}, 'LEFT_ALT'),
    # two output modifiers that are not Shift: both are held.
    # main: Alt-Super+L Alt-Super+L
    ('two_outputs_not_shift',
        '+RIGHT_CTRL +SPACE -SPACE +SPACE -SPACE -RIGHT_CTRL',
        {"other": '+LEFT_META +LEFT_ALT +L -L +L -L -LEFT_ALT -LEFT_META',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_META +LEFT_ALT +L -L +L -L -LEFT_ALT -LEFT_META'}, None),
    # the output names Right Shift: it is part of each press; Cmd holds Alt (Shift first).
    # main: Alt-RShift+TAB Alt-RShift+TAB
    ('other_side_shift_named_shift_first',
        '+LEFT_SHIFT +RIGHT_CTRL +RIGHT_BRACE -RIGHT_BRACE +RIGHT_BRACE -RIGHT_BRACE -RIGHT_CTRL -LEFT_SHIFT',
        {"other": '+LEFT_ALT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT -LEFT_ALT',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT -LEFT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +LEFT_SHIFT -LEFT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +LEFT_SHIFT -LEFT_ALT -LEFT_SHIFT'}, 'LEFT_ALT'),
    # the same, Cmd first.
    # main: Alt-RShift+TAB Alt-RShift+TAB
    ('other_side_shift_named_cmd_first',
        '+RIGHT_CTRL +LEFT_SHIFT +RIGHT_BRACE -RIGHT_BRACE +RIGHT_BRACE -RIGHT_BRACE -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_ALT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT -LEFT_ALT',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -RIGHT_CTRL +LEFT_ALT -LEFT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +LEFT_SHIFT -LEFT_SHIFT +RIGHT_SHIFT +TAB -TAB -RIGHT_SHIFT +LEFT_SHIFT -LEFT_SHIFT -LEFT_ALT'}, 'LEFT_ALT'),
    # every input modifier carried by the output (Shift first).
    # main: default: LC-Shift+TAB LC-Shift+TAB; toshy: LC-RC-Shift+TAB LC-RC-Shift+TAB;
    #   irregular: LC-Shift+TAB LC-Shift+TAB
    ('all_carried_shift_first',
        '+LEFT_SHIFT +RIGHT_CTRL +LEFT_BRACE -LEFT_BRACE +LEFT_BRACE -LEFT_BRACE -RIGHT_CTRL -LEFT_SHIFT',
        {"other": '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_CTRL',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL +LEFT_CTRL +TAB -TAB +TAB -TAB -LEFT_CTRL -RIGHT_CTRL -LEFT_SHIFT'}, 'LEFT_CTRL'),
    # the same, Shift released before the next key: Ctrl stays held.
    # main: default: LC-Shift+TAB RC+LEFT_BRACE; toshy: LC-RC-Shift+TAB RC+LEFT_BRACE;
    #   irregular: LC-Shift+TAB RC+LEFT_BRACE
    ('all_carried_shift_first_shift_up',
        '+LEFT_SHIFT +RIGHT_CTRL +LEFT_BRACE -LEFT_BRACE -LEFT_SHIFT +LEFT_BRACE -LEFT_BRACE -RIGHT_CTRL',
        {"other": '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +LEFT_BRACE -LEFT_BRACE -LEFT_CTRL',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL +LEFT_CTRL +TAB -TAB -LEFT_SHIFT +LEFT_BRACE -LEFT_BRACE -LEFT_CTRL -RIGHT_CTRL'}, None),
    # the same, Cmd first.
    # main: default: LC-Shift+TAB; toshy: LC-RC-Shift+TAB; irregular: LC-Shift+TAB
    ('all_carried_cmd_first',
        '+RIGHT_CTRL +LEFT_SHIFT +LEFT_BRACE -LEFT_BRACE -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_CTRL',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT +LEFT_CTRL +TAB -TAB -LEFT_SHIFT -LEFT_CTRL -RIGHT_CTRL'}, None),
    # Shift on the input only: Ctrl holds Ctrl, and the physical Shift leaves the output.
    # main: default: LC+TAB LC+TAB; toshy: LC-RC+TAB LC-RC+TAB; irregular: LC+TAB LC+TAB
    ('output_without_shift',
        '+LEFT_SHIFT +RIGHT_CTRL +LEFT -LEFT +LEFT -LEFT -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_CTRL +TAB -TAB +TAB -TAB -LEFT_CTRL',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT +LEFT_CTRL +TAB -TAB +TAB -TAB -LEFT_CTRL -RIGHT_CTRL'}, 'LEFT_CTRL'),
    # the output has nothing but Shift and the input no Shift: Shift is held.
    # main: Shift+PAGE_DOWN Shift+PAGE_DOWN Shift+PAGE_DOWN
    ('output_shift_only',
        '+RIGHT_CTRL +PAGE_DOWN -PAGE_DOWN w0.4 +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -RIGHT_CTRL',
        {"other": '+LEFT_SHIFT +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LEFT_SHIFT',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_SHIFT +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LEFT_SHIFT'}, 'LEFT_SHIFT'),
    # an output without modifiers binds nothing.
    # main: F5 F5
    ('output_without_modifiers',
        '+RIGHT_CTRL +BACKSLASH -BACKSLASH +BACKSLASH -BACKSLASH -RIGHT_CTRL',
        {"other": '+F5 -F5 +F5 -F5',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +F5 -F5 +RIGHT_CTRL -RIGHT_CTRL +F5 -F5 +RIGHT_CTRL -RIGHT_CTRL'}, None),
    # Shift as the only input modifier holds Alt.
    # main: Alt+F6 Alt+F6
    ('shift_only_input',
        '+LEFT_SHIFT +F6 -F6 +F6 -F6 -LEFT_SHIFT',
        {"other": '+LEFT_ALT +F6 -F6 +F6 -F6 -LEFT_ALT',
         "toshy": '+LEFT_SHIFT -LEFT_SHIFT +LEFT_ALT +F6 -F6 +F6 -F6 -LEFT_ALT'}, 'LEFT_ALT'),
    # the output has only Shift and the input has Shift: no bind, Shift follows the physical
    #   key (Ctrl released first).
    # main: default: Shift+LEFT Shift+TAB; toshy: Shift+LEFT TAB and 1 stray release;
    #   irregular: Shift+LEFT Shift+TAB
    ('bound_key_also_held_ctrl_up_first',
        '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_CTRL +TAB -TAB -LEFT_SHIFT',
        {"other": '+LEFT_SHIFT +LEFT -LEFT -LEFT_SHIFT +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT',
         "toshy": '+LEFT_CTRL +LEFT_SHIFT -LEFT_CTRL +LEFT -LEFT +LEFT_CTRL -LEFT_CTRL +TAB -TAB -LEFT_SHIFT'}, None),
    # the same, Shift released first: the next key carries the Ctrl still held.
    # main: default: Shift+LEFT Shift+TAB; toshy: Shift+LEFT TAB and 1 stray release;
    #   irregular: Shift+LEFT Shift+TAB
    ('bound_key_also_held_shift_up_first',
        '+LEFT_CTRL +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +TAB -TAB -LEFT_CTRL',
        {"other": '+LEFT_SHIFT +LEFT -LEFT -LEFT_SHIFT +LEFT_CTRL +TAB -TAB -LEFT_CTRL',
         "toshy": '+LEFT_CTRL +LEFT_SHIFT -LEFT_CTRL +LEFT -LEFT +LEFT_CTRL -LEFT_SHIFT +TAB -TAB -LEFT_CTRL'}, 'LEFT_SHIFT'),
    # Left and Right Ctrl together both hold Super (Left first).
    # main: Super+GRAVE Super+GRAVE
    ('left_and_right_ctrl_left_first',
        '+LEFT_CTRL +RIGHT_CTRL +GRAVE -GRAVE +GRAVE -GRAVE -RIGHT_CTRL -LEFT_CTRL',
        {"other": '+LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_META',
         "toshy": '+LEFT_CTRL +RIGHT_CTRL -LEFT_CTRL -RIGHT_CTRL +LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_META'}, 'LEFT_META'),
    # the same, Right first.
    # main: Super+GRAVE Super+GRAVE
    ('left_and_right_ctrl_right_first',
        '+RIGHT_CTRL +LEFT_CTRL +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_CTRL -RIGHT_CTRL',
        {"other": '+LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_META',
         "toshy": '+RIGHT_CTRL +LEFT_CTRL -RIGHT_CTRL -LEFT_CTRL +LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_META'}, 'LEFT_META'),
    # two holders, one released: the bind ends, and the Super still held stays off the
    #   output; released, it sends nothing.
    # main: Alt+GRAVE
    ('one_holder_released_other_released_sends_nothing',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL w1.5 -LEFT_META',
        {"other": '+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT',
         "toshy": '+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE -LEFT_ALT'}, 'LEFT_ALT'),
    # the same, and a key pressed later brings Super back for itself.
    # main: Alt+GRAVE Alt+A Alt+S, leaves LEFT_META held
    ('one_holder_released_other_returns_for_a_key',
        '+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL w1.5 +A -A rLEFT_META +S -S -LEFT_META',
        {"other": '+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +LEFT_META +A -A rLEFT_META +S -S -LEFT_META',
         "toshy": '+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +LEFT_META +A -A rLEFT_META +S -S -LEFT_META'}, 'LEFT_ALT'),
    # two holders, one released and pressed again: the key between gets the Ctrl still held,
    #   the next Grave starts a new bind.
    # main: Alt+GRAVE Alt+K Alt+GRAVE Alt+GRAVE
    ('one_holder_pressed_again_starts_a_new_bind',
        '+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -LEFT_META +K -K +LEFT_META +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_META -RIGHT_CTRL',
        {"other": '+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +K -K +LEFT_META -RIGHT_CTRL -LEFT_META +LEFT_ALT +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_ALT',
         "toshy": '+RIGHT_CTRL +LEFT_META -RIGHT_CTRL -LEFT_META +LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +RIGHT_CTRL +K -K +LEFT_META -RIGHT_CTRL -LEFT_META +LEFT_ALT +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_ALT'}, None),
    # a physical Shift the output does not carry leaves the output at the bind and comes
    #   back for an unmapped key.
    # main: default: LC+TAB LC-RC+A LC-RC+TAB RC+S; toshy: LC-RC+TAB LC-RC+A LC-RC+TAB RC+S;
    #   irregular: LC+TAB LC-RC+A LC-RC+TAB RC+S
    ('shift_not_carried_leaves_and_returns_for_a_key',
        '+LEFT_SHIFT +RIGHT_CTRL +LEFT -LEFT +A -A +LEFT -LEFT -LEFT_SHIFT +S -S -RIGHT_CTRL',
        {"other": '+LEFT_CTRL +TAB -TAB +LEFT_SHIFT +A -A -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT -LEFT_SHIFT +S -S -LEFT_CTRL',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT +LEFT_CTRL +TAB -TAB +LEFT_SHIFT +A -A -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT -LEFT_SHIFT +S -S -LEFT_CTRL -RIGHT_CTRL'}, 'LEFT_CTRL'),
    # the same Shift released while off the output sends nothing; pressed again during the
    #   bind it goes out as the direction key.
    # main: default: LC+TAB LC+LEFT LC+TAB; toshy: LC-RC+TAB LC-RC+LEFT LC-RC+TAB;
    #   irregular: LC+TAB LC+LEFT LC+TAB
    ('shift_not_carried_released_sends_nothing',
        '+RIGHT_CTRL +LEFT_SHIFT +LEFT -LEFT rLEFT_SHIFT -LEFT_SHIFT +LEFT -LEFT w0.4 +LEFT_SHIFT +LEFT -LEFT -LEFT_SHIFT -RIGHT_CTRL',
        {"other": '+LEFT_CTRL +TAB -TAB +LEFT -LEFT +LEFT_SHIFT -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT -LEFT_SHIFT -LEFT_CTRL',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT +LEFT_CTRL +TAB -TAB +LEFT -LEFT +LEFT_SHIFT -LEFT_SHIFT +TAB -TAB +LEFT_SHIFT -LEFT_SHIFT -LEFT_CTRL -RIGHT_CTRL'}, 'LEFT_CTRL'),
    # a Shift-only input and a Shift-only output on the other side: the input's Shift holds
    #   the bind and the output's Right Shift is held, through repeats after a wait; the key
    #   after the release goes out plain.
    # main: RShift+F5 RShift+F5 RShift+F5 Shift+K and 1 stray release, leaves LEFT_SHIFT
    #   held
    ('shift_only_other_side',
        '+LEFT_SHIFT +INSERT -INSERT w1.2 rLEFT_SHIFT rLEFT_SHIFT +INSERT -INSERT +INSERT -INSERT -LEFT_SHIFT +K -K',
        {"other": '+RIGHT_SHIFT +F5 -F5 +F5 -F5 +F5 -F5 -RIGHT_SHIFT +K -K',
         "toshy": '+LEFT_SHIFT -LEFT_SHIFT +RIGHT_SHIFT +F5 -F5 +F5 -F5 +F5 -F5 -RIGHT_SHIFT +K -K'}, 'RIGHT_SHIFT'),
    # the same, Shift released and pressed again: a new bind, and a key between presses
    #   carries the held Right Shift.
    # main: default: RShift+F5 RShift+F5 RShift+J K; toshy: RShift+F5 RShift+F5 RShift+J K,
    #   leaves LEFT_SHIFT held; irregular: RShift+F5 RShift+F5 RShift+J K
    ('shift_only_other_side_released_between',
        '+LEFT_SHIFT +INSERT -INSERT -LEFT_SHIFT +LEFT_SHIFT +INSERT -INSERT rLEFT_SHIFT +J -J -LEFT_SHIFT +K -K',
        {"other": '+RIGHT_SHIFT +F5 -F5 -RIGHT_SHIFT +RIGHT_SHIFT +F5 -F5 +J -J -RIGHT_SHIFT +K -K',
         "toshy": '+LEFT_SHIFT -LEFT_SHIFT +RIGHT_SHIFT +F5 -F5 -RIGHT_SHIFT +LEFT_SHIFT -LEFT_SHIFT +RIGHT_SHIFT +F5 -F5 +J -J -RIGHT_SHIFT +K -K'}, None),
    # a Shift-only input and a Shift-only output on the same side: Left Shift is held as
    #   itself, through repeats after a wait.
    # main: default: Shift+F9 Shift+F9 Shift+F9 K; toshy: Shift+F9 Shift+F9 Shift+F9 K and 1
    #   stray release; irregular: Shift+F9 Shift+F9 Shift+F9 K
    ('shift_only_same_side',
        '+LEFT_SHIFT +DELETE -DELETE w1.2 rLEFT_SHIFT rLEFT_SHIFT +DELETE -DELETE +DELETE -DELETE -LEFT_SHIFT +K -K',
        '+LEFT_SHIFT +F9 -F9 +F9 -F9 +F9 -F9 -LEFT_SHIFT +K -K', 'LEFT_SHIFT'),
    # the same, an unmapped key between presses carries Shift.
    # main: default: Shift+F9 Shift+J Shift+F9 K; toshy: Shift+F9 Shift+J Shift+F9 K and 1
    #   stray release; irregular: Shift+F9 Shift+J Shift+F9 K
    ('shift_only_same_side_key_between',
        '+LEFT_SHIFT +DELETE -DELETE +J -J +DELETE -DELETE -LEFT_SHIFT +K -K',
        '+LEFT_SHIFT +F9 -F9 +J -J +F9 -F9 -LEFT_SHIFT +K -K', 'LEFT_SHIFT'),
    # an output without modifiers from an input with Shift (Shift first): no bind, and the
    #   modifiers come back as for a plain combo.
    # main: F7 F7 Shift+J K
    ('nothing_to_hold_with_shift_shift_first',
        '+LEFT_SHIFT +RIGHT_CTRL +EQUAL -EQUAL +EQUAL -EQUAL w1.2 rRIGHT_CTRL -RIGHT_CTRL +J -J -LEFT_SHIFT +K -K',
        {"other": '+F7 -F7 +F7 -F7 +LEFT_SHIFT +RIGHT_CTRL rRIGHT_CTRL -RIGHT_CTRL +J -J -LEFT_SHIFT +K -K',
         "toshy": '+LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT -RIGHT_CTRL +F7 -F7 +LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT -RIGHT_CTRL +F7 -F7 +LEFT_SHIFT +RIGHT_CTRL rRIGHT_CTRL -RIGHT_CTRL +J -J -LEFT_SHIFT +K -K'}, None),
    # the same, Cmd first and Shift released between presses.
    # main: F7 RC+EQUAL K
    ('nothing_to_hold_with_shift_cmd_first',
        '+RIGHT_CTRL +LEFT_SHIFT +EQUAL -EQUAL -LEFT_SHIFT +EQUAL -EQUAL -RIGHT_CTRL +K -K',
        {"other": '+F7 -F7 +RIGHT_CTRL +EQUAL -EQUAL -RIGHT_CTRL +K -K',
         "toshy": '+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT -RIGHT_CTRL +F7 -F7 +LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT +EQUAL -EQUAL -RIGHT_CTRL +K -K'}, None),
    # Left Alt pressed and released as itself during an Alt bind: the bind keeps Alt down.
    # main: Alt+TAB Alt+TAB K and 1 stray release
    ('own_key_released_during_bind',
        '+RIGHT_CTRL +TAB -TAB +LEFT_ALT -LEFT_ALT +TAB -TAB -RIGHT_CTRL +K -K',
        {"other": '+LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB -LEFT_ALT +K -K',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB -LEFT_ALT +K -K'}, None),
    # the same with Left Alt repeating.
    # main: Alt+TAB Alt+TAB Alt+TAB K and 1 stray release
    ('own_key_repeats_and_released_during_bind',
        '+RIGHT_CTRL +TAB -TAB +LEFT_ALT rLEFT_ALT -LEFT_ALT +TAB -TAB +TAB -TAB -RIGHT_CTRL +K -K',
        {"other": '+LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT +K -K',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +LEFT_ALT rLEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT +K -K'}, None),
    # Left Alt pressed during an Alt bind and still down when the bind ends: it owns Alt
    #   from then on, and its release lifts it.
    # main: Alt+TAB Alt+TAB Alt+A S K and 1 stray release
    ('own_key_owns_the_held_key_at_the_end',
        '+RIGHT_CTRL +TAB -TAB +LEFT_ALT +TAB -TAB +A -A -RIGHT_CTRL +S -S -LEFT_ALT +K -K',
        {"other": '+LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB +A -A +S -S -LEFT_ALT +K -K',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB +A -A +S -S -LEFT_ALT +K -K'}, None),
    # Super pressed during a Super+Alt bind and still down at its end: Alt goes up, Super
    #   stays with the physical key.
    # main: Alt-Super+L Super+SPACE S K and 1 stray release
    ('own_key_owns_one_of_two_held_keys',
        '+RIGHT_CTRL +SPACE -SPACE +LEFT_META +SPACE -SPACE -RIGHT_CTRL +S -S -LEFT_META +K -K',
        {"other": '+LEFT_META +LEFT_ALT +L -L +LEFT_META +SPACE -SPACE -LEFT_ALT +S -S -LEFT_META +K -K',
         "toshy": '+RIGHT_CTRL -RIGHT_CTRL +LEFT_META +LEFT_ALT +L -L +LEFT_META +SPACE -SPACE -LEFT_ALT +S -S -LEFT_META +K -K'}, 'LEFT_ALT'),
    # a holder the output also carries (Alt), the other holder released first: the bind
    #   ends, Alt stays with the physical key and goes up at its release.
    # main: default: Alt-LC+F2 Alt-LC+F2 Alt+K J; toshy: Alt-LC+F2 Alt-LC+F2 Alt+K J and 1
    #   stray release; irregular: Alt-LC+F2 Alt-LC+F2 Alt+K J
    ('holder_in_output_released_last',
        '+LEFT_ALT +LEFT_META +F2 -F2 +F2 -F2 -LEFT_META +K -K -LEFT_ALT +J -J',
        {"other": '+LEFT_ALT +LEFT_CTRL +F2 -F2 +F2 -F2 -LEFT_CTRL +K -K -LEFT_ALT +J -J',
         "toshy": '+LEFT_ALT +LEFT_META -LEFT_META +LEFT_CTRL +F2 -F2 +F2 -F2 -LEFT_CTRL +K -K -LEFT_ALT +J -J'}, None),
    # the same holder released first: the bind ends with it, and Super still held stays off
    #   the output.
    # main: default: Alt-LC+F2 Alt+K J; toshy: Alt-LC+F2 K J and 1 stray release; irregular:
    #   Alt-LC+F2 Alt+K J
    ('holder_in_output_released_first',
        '+LEFT_META +LEFT_ALT +F2 -F2 -LEFT_ALT +K -K -LEFT_META +J -J',
        {"other": '+LEFT_ALT +LEFT_CTRL +F2 -F2 -LEFT_CTRL -LEFT_ALT +LEFT_META +K -K -LEFT_META +J -J',
         "toshy": '+LEFT_META +LEFT_ALT -LEFT_META +LEFT_CTRL +F2 -F2 -LEFT_CTRL -LEFT_ALT +LEFT_META +K -K -LEFT_META +J -J'}, None),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected, kept_down", [row[1:] for row in ROWS],
                         ids=[row[0] for row in ROWS])
async def test_bind_pairing(steps, expected, kept_down, setting):
    configure(setting)
    await play(steps + " w1.2")
    out = sent()
    assert out == pick(expected, setting)
    if kept_down:
        # held from its press until the bind ends: pressed once, released
        # once
        assert out.count(f"+{kept_down}") == 1
        assert out.count(f"-{kept_down}") == 1
    assert transform._sticky == {}
    assert transform._after_bind == []
    assert transform._key_states == {}
    assert not transform.is_suspended()


# ─── The rule's invariants over the bind combos of Toshy's config ───────────

# Every distinct (input, output) pair of a `bind` command in Toshy's
# default-toshy-config/toshy_config.py, extracted with a regular expression
# over its non-comment lines (C("...") : [ ... bind, C("...") ...]) on
# 2026-12-13. A copy, so that a config change does not change this test.
TOSHY_BIND_PAIRS = [
    ("RC-Tab", "Alt-Tab"),
    ("Shift-RC-Tab", "Shift-Alt-Tab"),
    ("RC-Grave", "Alt-Grave"),
    ("Shift-RC-Grave", "Shift-Alt-Grave"),
    ("RC-Alt-Left", "C-Page_Up"),
    ("RC-Alt-Right", "C-Page_Down"),
    ("Shift-RC-Left_Brace", "C-Shift-Tab"),
    ("Shift-RC-Right_Brace", "C-Tab"),
    ("Shift-RC-Left", "C-Shift-Tab"),
    ("Shift-RC-Right", "C-Tab"),
    ("Shift-RC-Left_Brace", "Shift-C-Tab"),
    ("Shift-RC-Left", "Shift-C-Tab"),
    ("RC-Page_Up", "C-Shift-Tab"),
    ("RC-Page_Down", "C-Tab"),
    ("Shift-RC-Left_Brace", "C-Page_Up"),
    ("Shift-RC-Right_Brace", "C-Page_Down"),
    ("Shift-RC-Left", "C-Page_Up"),
    ("Shift-RC-Right", "C-Page_Down"),
    ("Shift-RC-Left_Brace", "C-Alt-Page_Up"),
    ("Shift-RC-Right_Brace", "C-Alt-Page_Down"),
    ("Shift-LC-Tab", "Shift-Left"),
    ("LC-Tab", "Shift-Right"),
    ("LC-Grave", "Shift-Left"),
    ("Shift-RC-Left_Brace", "Shift-Left"),
    ("Shift-RC-Right_Brace", "Shift-Right"),
    ("Shift-LC-Tab", "Shift-C-Left"),
    ("LC-Grave", "Shift-C-Left"),
    ("LC-Tab", "Shift-C-Right"),
    ("Shift-LC-Tab", "Shift-C-Tab"),
    ("LC-Tab", "C-Tab"),
    ("LC-Right", "Super-C-Up"),
    ("LC-Left", "Super-C-Down"),
    ("LC-Right", "Super-Page_Down"),
    ("LC-Left", "Super-Page_Up"),
    ("LC-Right", "C-Alt-Right"),
    ("LC-Left", "C-Alt-Left"),
    ("LC-Space", "Super-Space"),
    ("Shift-LC-Space", "Super-Shift-Space"),
    ("LC-Space", "Super-Alt-L"),
    ("Shift-LC-Space", "Super-Alt-K"),
    ("LC-Right", "Super-Right"),
    ("LC-Left", "Super-Left"),
    ("RC-Grave", "Super-Tab"),
    ("Shift-RC-Grave", "Super-Shift-Tab"),
    ("LC-Right", "C-Alt-Home"),
    ("LC-Left", "C-Alt-End"),
    ("Alt-Tab", "C-Tab"),
    ("Alt-Shift-Tab", "C-Shift-Tab"),
    ("Alt-Grave", "C-Shift-Tab"),
    ("Super-Tab", "C-Tab"),
    ("Super-Shift-Tab", "Shift-C-Tab"),
    ("Super-Right", "Super-Page_Down"),
    ("Super-Left", "Super-Page_Up"),
    ("Super-Right", "Super-C-Up"),
    ("Super-Left", "Super-C-Down"),
    ("Super-Space", "Super-Alt-L"),
    ("Shift-Super-Space", "Super-Alt-K"),
    ("Shift-RC-Tab", "Alt-Shift-Tab"),
    ("Shift-RC-Grave", "Alt-Shift-Grave"),
]
MODIFIER_KEYS = {"RC": Key.RIGHT_CTRL, "LC": Key.LEFT_CTRL, "C": Key.LEFT_CTRL, "Shift": Key.LEFT_SHIFT,
                 "LShift": Key.LEFT_SHIFT, "Alt": Key.LEFT_ALT, "Super": Key.LEFT_META}
KIND = {"C": "CTRL", "Ctrl": "CTRL", "RC": "CTRL", "LC": "CTRL", "Alt": "ALT",
        "Super": "META", "Shift": "SHIFT", "LShift": "SHIFT", "RShift": "SHIFT"}
SHIFTS = (Key.LEFT_SHIFT, Key.RIGHT_SHIFT)


def kind_of(key):
    return key.name.split('_')[1]


def table_sequences(source):
    """Per press order of the input modifiers: the gesture with two presses,
    the same with the first-pressed modifier released before the second
    press, released and pressed again, or released with the others let go
    after a wait and no key, and the same with the modifiers autorepeating
    in between."""
    parts = source.split('-')
    key = Key[parts[-1].upper()]
    for order in itertools.permutations([MODIFIER_KEYS[name] for name in parts[:-1]]):
        presses = [('+', mod) for mod in order]
        releases = [('-', mod) for mod in reversed(order)]
        tap = [('+', key), ('-', key)]
        yield order, presses + tap + tap + releases
        if len(order) > 1:
            first_up = [('-', order[0])]
            yield order, presses + tap + first_up + tap + releases[:-1]
            yield order, presses + tap + first_up + [('+', order[0])] + tap + tap + releases
            yield order, presses + tap + first_up + [('w', 1.2)] + releases[:-1]
            yield order, presses + tap + [('r', order[-1]), ('r', order[0])] + tap + releases


def lone_taps(events):
    """Modifiers pressed and released with nothing pressed in between and no
    other modifier down at the press. Not counted, as on main and outside the
    bind: the holder lifted at the bind's start (released right before the
    held key goes down), and send_combo() lifting a modifier for a combo's
    key or pressing it back after one, each within the handling of one
    input event. events: (action, key, input step number) in order."""
    taps, open_taps, down = [], {}, set()
    previous = None
    for index, (action, key, step) in enumerate(events):
        if action == 1:
            open_taps = {held: (False, after_key) for held, (_, after_key) in open_taps.items()}
            if key in MODIFIER_SET:
                pressed_back = (previous is not None and previous[0] == 0
                                and previous[1] not in MODIFIER_SET and previous[2] == step)
                open_taps[key] = (not (down - {key}), pressed_back)
                down.add(key)
        elif action == 0:
            down.discard(key)
            alone, pressed_back = open_taps.pop(key, (False, False))
            following = events[index + 1] if index + 1 < len(events) else None
            before_press = (following is not None and following[0] == 1
                            and following[2] == step)
            if alone and not pressed_back and not before_press:
                taps.append(key)
        previous = (action, key, step)
    return taps


def check_row(source, target, steps, events):
    """events: (input step, output events sent while it was handled).
    Returns the problems found, against the rule's invariants: while every
    holding modifier is down, the output's held modifiers stay down between
    presses; once one is released, a key goes out with exactly the modifiers
    physically held; no modifier is tapped alone on the output unless the
    user tapped it."""
    problems = []
    in_kinds = [KIND.get(name, name) for name in source.split('-')[:-1]]
    out_kinds = [KIND[name] for name in target.split('-')[:-1]]
    in_keys = [MODIFIER_KEYS[name] for name in source.split('-')[:-1]]
    holding = {key for key in in_keys if key not in SHIFTS} or set(in_keys)
    held_kinds = {kind for kind in out_kinds if kind != "SHIFT"}
    shift_is_direction = "SHIFT" in in_kinds and any(kind != "SHIFT" for kind in in_kinds)
    if not held_kinds and not shift_is_direction:
        held_kinds = set(out_kinds)
    flat = [(action, key, step) for step, (_, sent_events) in enumerate(events)
            for action, key in sent_events]
    held_out, held_in = set(), set()
    gap = None          # kinds held continuously since the last key release
    bound = False       # a mapped press happened with every holder down
    for (kind, key), sent_events in events:
        if key in MODIFIER_SET:
            if kind == '+':
                held_in.add(key)
            elif kind == '-':
                held_in.discard(key)
        chord_held = holding <= held_in
        if not chord_held:
            bound = False
        for action, out_key in sent_events:
            if out_key in MODIFIER_SET:
                if action == 1:
                    held_out.add(out_key)
                elif action == 0:
                    held_out.discard(out_key)
                    if gap is not None:
                        gap &= {kind_of(k) for k in held_out}
            elif action == 1:
                if bound and chord_held and gap is not None and held_kinds - gap:
                    problems.append("a held modifier dropped between presses")
                if not chord_held and held_out != held_in:
                    problems.append("a key after the chord broke went out without the physical modifiers")
                if chord_held and held_kinds:
                    bound = True
                gap = None
            elif action == 0:
                gap = {kind_of(k) for k in held_out}
    physical = [(1 if kind == '+' else 0, key, step) for step, (kind, key) in enumerate(steps)
                if kind in '+-']
    taps = lone_taps(flat)
    for key in lone_taps(physical):
        if key in taps:
            taps.remove(key)
    if taps:
        problems.append(f"a lone tap of {sorted(k.name for k in taps)}")
    return problems


MODIFIER_SET = {Key.LEFT_SHIFT, Key.RIGHT_SHIFT, Key.LEFT_CTRL, Key.RIGHT_CTRL,
                Key.LEFT_ALT, Key.RIGHT_ALT, Key.LEFT_META, Key.RIGHT_META}


@pytest.mark.looptime
@each_setting
async def test_toshy_binds_keep_the_gesture(setting, monkeypatch):
    """For every bind pair of Toshy's config and of the rows above, in each
    press order: nothing is left held; while every holding modifier is down
    the held modifiers stay down between presses; once one is released, a
    key carries exactly the modifiers physically held; no lone modifier tap
    the user did not make."""
    monkeypatch.setattr(output, "sleep_ms", lambda msec: None)
    global _out
    failures = []
    for source, target in TOSHY_BIND_PAIRS + COMBO_PAIRS:
        for order, steps in table_sequences(source):
            _out = UInputStub()
            setup_uinput(_out)
            reset_configuration()
            reset_transform()
            timeouts(**SETTINGS[setting])
            keymap("default", {C(source): [bind, C(target)]})
            boot_config()
            events = []
            for kind, key in steps:
                before = len(_out.keys())
                if kind == 'w':
                    await asyncio.sleep(key)
                    continue
                {'+': press, '-': release, 'r': repeat}[kind](key)
                await asyncio.sleep(0.01)
                events.append(((kind, key), [(int(a), k) for a, k in _out.keys()[before:]]))
            await asyncio.sleep(1.2)
            problems = check_row(source, target, steps, events)
            held = sorted(Key(code).name for code in _out.held())
            if held:
                problems.append(f"held {held}")
            if transform._sticky or transform._key_states or transform._after_bind:
                problems.append("bind or key state left")
            if problems:
                text = ' '.join(f"{kind}{getattr(key, 'name', key)}" for kind, key in steps)
                failures.append(f"{source} => {target}: {text}: {sorted(set(problems))}")
    assert failures == []

# End of File #
