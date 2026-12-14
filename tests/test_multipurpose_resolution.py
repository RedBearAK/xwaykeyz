"""
When a multipurpose key resolves as its tap or its hold identity, and in
what order its output goes out relative to the keys around it.

The rules under test: a pressed multipurpose key waits in front of the
pipeline. Its own release makes it the tap; another key's press while it
waits, its own timeout (measured from its press), pointer use and shutdown
make it the hold. A release of some other key decides nothing. Its own
repeats are dropped while it waits. A modifier released while it waits is
held back and sent right after its press, so the output keeps the physical
order of events. Once decided, it behaves as a plain key of its identity:
the same sequence typed with a plain key gives the same output.

Every test also checks that nothing is left held down on the output.
"""
import asyncio
import warnings

import pytest
from evdev.ecodes import EV_REL, REL_WHEEL
from evdev.events import InputEvent
from lib.api import _kb, press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz import transform
from xwaykeyz import pointer_monitor
from xwaykeyz.config_api import (
    C, MultiTap, bind, escape_next_key, keymap, modmap, multipurpose_modmap, reset_configuration, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, on_event, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

# Taps and holds: Enter is Enter or RCtrl, Caps is Esc or LCtrl, Backslash is
# Backslash or RAlt, and Left Meta (a tap identity that is itself a modifier,
# handled on the modifier path) is Left Meta or RCtrl. Right Alt is a plain
# modmap to Left Shift.
MULTI_KEYS = {
    Key.ENTER:      [Key.ENTER, Key.RIGHT_CTRL],
    Key.CAPSLOCK:   [Key.ESC, Key.LEFT_CTRL],
    Key.BACKSLASH:  [Key.BACKSLASH, Key.RIGHT_ALT],
    Key.LEFT_META:  [Key.LEFT_META, Key.RIGHT_CTRL],
}


# Timeout settings every table and timer test runs under: the defaults, the
# pair Toshy ships, and an irregular pair. Expected outputs that differ
# between them are given per setting.
SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
each_setting = pytest.mark.parametrize("setting", list(SETTINGS))


def pick(expected, setting):
    """An expected output: one string for every setting, or a dict by setting
    ('other' for the settings not named)."""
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


def configure(multi=None, timeout_values=None, combos=None, plain=None):
    """plain: extra plain modmaps, used to type a multipurpose key's identity
    as a plain key (pass multi={} then)"""
    # copies: multipurpose_modmap() extends the lists it is given
    chosen = MULTI_KEYS if multi is None else multi
    if chosen:
        multipurpose_modmap("default", {key: list(ids) for key, ids in chosen.items()})
    plain_maps = {Key.RIGHT_ALT: Key.LEFT_SHIFT, Key.KPENTER: Key.ENTER}
    plain_maps.update(plain or {})
    modmap("default", plain_maps)
    if timeout_values:
        timeouts(**timeout_values)
    if combos:
        keymap("default", combos)
    boot_config()


async def play(steps):
    """Steps: +KEY press, -KEY release, rKEY repeat, wSECONDS wait (timers
    fire). Steps joined by ',' arrive as one batch, as from one evdev read:
    no timer runs between them."""
    for group in steps.split():
        for step in group.split(','):
            kind, rest = step[0], step[1:]
            if kind == 'w':
                await asyncio.sleep(float(rest))
            elif kind == '+':
                press(Key[rest])
            elif kind == 'r':
                repeat(Key[rest])
            else:
                release(Key[rest])
        await asyncio.sleep(0.01)


def sent():
    """The output: +KEY press, -KEY release, rKEY repeat."""
    return ' '.join({0: '-', 1: '+', 2: 'r'}[int(action)] + key.name
                    for action, key in _out.keys())


# (name, steps, expected output); all with the configuration above
ROWS = [
    # tap alone, three keys
    ("tap_enter", "+ENTER -ENTER", "+ENTER -ENTER"),
    ("tap_caps", "+CAPSLOCK -CAPSLOCK", "+ESC -ESC"),
    ("tap_meta_on_modifier_path", "+LEFT_META -LEFT_META", "+LEFT_META -LEFT_META"),
    # held past the timeout, then released
    ("timeout_backslash", "+BACKSLASH w1.2 -BACKSLASH", "+RIGHT_ALT -RIGHT_ALT"),
    ("timeout_caps", "+CAPSLOCK w1.2 -CAPSLOCK", "+LEFT_CTRL -LEFT_CTRL"),
    ("timeout_meta", "+LEFT_META w1.2 -LEFT_META", "+RIGHT_CTRL -RIGHT_CTRL"),
    # another key down and up inside the hold
    ("hold_caps_a", "+CAPSLOCK +A -A -CAPSLOCK", "+LEFT_CTRL +A -A -LEFT_CTRL"),
    ("hold_enter_j", "+ENTER +J -J -ENTER", "+RIGHT_CTRL +J -J -RIGHT_CTRL"),
    ("hold_meta_k", "+LEFT_META +K -K -LEFT_META", "+RIGHT_CTRL +K -K -RIGHT_CTRL"),
    # modifier first, nested: the modifier plus the tap
    ("nested_shift_enter", "+RIGHT_SHIFT +ENTER -ENTER -RIGHT_SHIFT",
        "+RIGHT_SHIFT +ENTER -ENTER -RIGHT_SHIFT"),
    ("nested_modmapped_caps", "+RIGHT_ALT +CAPSLOCK -CAPSLOCK -RIGHT_ALT",
        "+LEFT_SHIFT +ESC -ESC -LEFT_SHIFT"),
    ("nested_alt_backslash", "+LEFT_ALT +BACKSLASH -BACKSLASH -LEFT_ALT",
        "+LEFT_ALT +BACKSLASH -BACKSLASH -LEFT_ALT"),
    # modifier first, rolling release: still the modifier plus the tap, in order
    ("rolling_shift_backslash", "+RIGHT_SHIFT +BACKSLASH -RIGHT_SHIFT -BACKSLASH",
        "+RIGHT_SHIFT +BACKSLASH -RIGHT_SHIFT -BACKSLASH"),
    ("rolling_modmapped_enter", "+RIGHT_ALT +ENTER -RIGHT_ALT -ENTER",
        "+LEFT_SHIFT +ENTER -LEFT_SHIFT -ENTER"),
    ("rolling_ctrl_caps", "+LEFT_CTRL +CAPSLOCK -LEFT_CTRL -CAPSLOCK",
        "+LEFT_CTRL +ESC -LEFT_CTRL -ESC"),
    ("rolling_shift_meta", "+RIGHT_SHIFT +LEFT_META -RIGHT_SHIFT -LEFT_META",
        "+RIGHT_SHIFT +LEFT_META -RIGHT_SHIFT -LEFT_META"),
    # modifier pressed after the multipurpose key: the press makes it the hold
    ("after_nested_shift_enter", "+ENTER +RIGHT_SHIFT -RIGHT_SHIFT -ENTER",
        "+RIGHT_CTRL +RIGHT_SHIFT -RIGHT_SHIFT -RIGHT_CTRL"),
    ("after_rolling_modmapped_caps", "+CAPSLOCK +RIGHT_ALT -CAPSLOCK -RIGHT_ALT",
        "+LEFT_CTRL +LEFT_SHIFT -LEFT_CTRL -LEFT_SHIFT"),
    ("after_rolling_alt_backslash", "+BACKSLASH +LEFT_ALT -BACKSLASH -LEFT_ALT",
        "+RIGHT_ALT +LEFT_ALT -RIGHT_ALT -LEFT_ALT"),
    # modifier first, released, then another key while the multipurpose key
    # is held: the key's press decides hold, after the modifier's release
    ("rolling_then_key_shift_enter", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT +A -A -ENTER",
        "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT +A -A -RIGHT_CTRL"),
    ("rolling_then_key_alt_caps", "+LEFT_ALT +CAPSLOCK -LEFT_ALT +Q -Q -CAPSLOCK",
        "+LEFT_ALT +LEFT_CTRL -LEFT_ALT +Q -Q -LEFT_CTRL"),
    ("rolling_then_key_modmapped_meta", "+RIGHT_ALT +LEFT_META -RIGHT_ALT +W -W -LEFT_META",
        "+LEFT_SHIFT +RIGHT_CTRL -LEFT_SHIFT +W -W -RIGHT_CTRL"),
    # a plain key pressed before the multipurpose key, released while it is
    # undecided: its release passes at once
    ("plain_before_enter_tap", "+A +ENTER -A -ENTER", "+A -A +ENTER -ENTER"),
    ("plain_before_caps_timeout", "+Z +CAPSLOCK -Z w1.2 -CAPSLOCK",
        "+Z -Z +LEFT_CTRL -LEFT_CTRL"),
    ("plain_before_backslash_hold", "+M +BACKSLASH -M +N -N -BACKSLASH",
        "+M -M +RIGHT_ALT +N -N -RIGHT_ALT"),
    # two multipurpose keys: the second one's press makes the first the hold
    ("two_multi_nested", "+ENTER +CAPSLOCK -CAPSLOCK -ENTER",
        "+RIGHT_CTRL +ESC -ESC -RIGHT_CTRL"),
    ("two_multi_rolling", "+ENTER +CAPSLOCK -ENTER -CAPSLOCK",
        "+RIGHT_CTRL +ESC -RIGHT_CTRL -ESC"),
    ("two_multi_rolling_mirrored", "+CAPSLOCK +ENTER -CAPSLOCK -ENTER",
        "+LEFT_CTRL +ENTER -LEFT_CTRL -ENTER"),
    ("two_multi_held_then_plain", "+ENTER +CAPSLOCK +A -A -CAPSLOCK -ENTER",
        "+RIGHT_CTRL +LEFT_CTRL +A -A -LEFT_CTRL -RIGHT_CTRL"),
    # rolling release held past the timeout: the timeout decides hold
    ("rolling_past_timeout_shift_enter", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT w1.2 -ENTER",
        "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT -RIGHT_CTRL"),
    ("rolling_past_timeout_modmapped_caps", "+RIGHT_ALT +CAPSLOCK -RIGHT_ALT w1.2 -CAPSLOCK",
        "+LEFT_SHIFT +LEFT_CTRL -LEFT_SHIFT -LEFT_CTRL"),
    # a modifier released and pressed again while undecided: both edges, in order
    ("shift_up_down_while_undecided",
        "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT +RIGHT_SHIFT -ENTER -RIGHT_SHIFT",
        "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT +RIGHT_SHIFT -RIGHT_CTRL -RIGHT_SHIFT"),
    # irregular: a resolved hold released while a second multipurpose key is
    # undecided, a modifier between them, then a plain key
    ("irregular_mixed",
        "+BACKSLASH +RIGHT_SHIFT +ENTER -RIGHT_SHIFT -BACKSLASH +F -F -ENTER",
        "+RIGHT_ALT +RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT -RIGHT_ALT +F -F -RIGHT_CTRL"),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected",
                         [row[1:] for row in ROWS], ids=[row[0] for row in ROWS])
async def test_resolution(steps, expected, setting):
    configure(timeout_values=SETTINGS[setting])
    await play(steps)
    await asyncio.sleep(1.1)
    assert sent() == pick(expected, setting)
    assert not transform.is_suspended()


# A tap whose identity has a combo in the keymaps goes through them as a press
# and then a release, as a plain key does: the combo fires once and the raw
# tap is never left down on the output. Tab is an extra multipurpose key here
# (Tab or Left Meta), and Keypad Enter is modmapped to Enter.
TAP_COMBOS = {
    C("Enter"):         C("F2"),
    C("Esc"):           C("C-Shift-k"),
    C("Backslash"):     C("Alt-F4"),
    C("Shift-Enter"):   C("F5"),
    C("C-Backslash"):   C("F6"),
    C("Alt-Esc"):       C("F10"),
    C("Tab"):           [C("F8"), C("F9")],
    C("C-Esc"):         {C("A"): C("F7")},
}
TAP_MULTI_KEYS = dict(MULTI_KEYS)
TAP_MULTI_KEYS[Key.TAB] = [Key.TAB, Key.LEFT_META]

TAP_ROWS = [
    # a combo on the tap key alone, three keys
    ("combo_enter", "+ENTER -ENTER", "+F2 -F2"),
    ("combo_caps_to_modifier_combo", "+CAPSLOCK -CAPSLOCK",
        "+LEFT_CTRL +LEFT_SHIFT +K -K -LEFT_SHIFT -LEFT_CTRL"),
    ("combo_backslash_to_modifier_combo", "+BACKSLASH -BACKSLASH",
        "+LEFT_ALT +F4 -F4 -LEFT_ALT"),
    # a combo on modifier plus tap, nested and rolling
    # (with suspend 0 the modifier is out before the tap, and the combo lifts
    # it around its output, as for a plain Enter)
    ("combo_shift_enter_nested", "+RIGHT_SHIFT +ENTER -ENTER -RIGHT_SHIFT",
        {"other": "+F5 -F5",
         "toshy": "+RIGHT_SHIFT -RIGHT_SHIFT +F5 -F5 +RIGHT_SHIFT -RIGHT_SHIFT"}),
    ("combo_shift_enter_rolling", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT -ENTER",
        {"other": "+F5 -F5", "toshy": "+RIGHT_SHIFT -RIGHT_SHIFT +F5 -F5 -RIGHT_SHIFT"}),
    ("combo_modmapped_shift_enter_rolling", "+RIGHT_ALT +ENTER -RIGHT_ALT -ENTER",
        {"other": "+F5 -F5", "toshy": "+LEFT_SHIFT -LEFT_SHIFT +F5 -F5 -LEFT_SHIFT"}),
    ("combo_ctrl_backslash_nested", "+LEFT_CTRL +BACKSLASH -BACKSLASH -LEFT_CTRL",
        {"other": "+F6 -F6",
         "toshy": "+LEFT_CTRL -LEFT_CTRL +F6 -F6 +LEFT_CTRL -LEFT_CTRL"}),
    ("combo_alt_caps_rolling", "+LEFT_ALT +CAPSLOCK -LEFT_ALT -CAPSLOCK",
        {"other": "+F10 -F10", "toshy": "+LEFT_ALT -LEFT_ALT +F10 -F10 -LEFT_ALT"}),
    # a multi-stroke command and a nested keymap on the tap
    ("multi_stroke_tab", "+TAB -TAB", "+F8 -F8 +F9 -F9"),
    ("nested_keymap_ctrl_caps", "+LEFT_CTRL +CAPSLOCK -CAPSLOCK -LEFT_CTRL +A -A",
        {"other": "+F7 -F7", "toshy": "+LEFT_CTRL -LEFT_CTRL +F7 -F7"}),
    # a key with a plain modmap to a multipurpose key
    ("modmapped_kpenter_tap", "+KPENTER -KPENTER", "+F2 -F2"),
    ("modmapped_kpenter_hold", "+KPENTER +A -A -KPENTER", "+RIGHT_CTRL +A -A -RIGHT_CTRL"),
    # no combo for this tap: unchanged
    ("no_combo_shift_tab_rolling", "+RIGHT_SHIFT +TAB -RIGHT_SHIFT -TAB",
        "+RIGHT_SHIFT +TAB -RIGHT_SHIFT -TAB"),
    ("no_combo_hold_past_timeout", "+ENTER w1.2 -ENTER", "+RIGHT_CTRL -RIGHT_CTRL"),
    # irregular: rolling combo, plain tap combo, then a hold
    ("irregular_combos_then_hold",
        "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT -ENTER +ENTER -ENTER +CAPSLOCK +J -J -CAPSLOCK",
        {"other": "+F5 -F5 +F2 -F2 +LEFT_CTRL +J -J -LEFT_CTRL",
         "toshy": "+RIGHT_SHIFT -RIGHT_SHIFT +F5 -F5 -RIGHT_SHIFT +F2 -F2 +LEFT_CTRL +J -J -LEFT_CTRL"}),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected",
                         [row[1:] for row in TAP_ROWS], ids=[row[0] for row in TAP_ROWS])
async def test_tap_through_keymap(steps, expected, setting):
    configure(TAP_MULTI_KEYS, timeout_values=SETTINGS[setting], combos=dict(TAP_COMBOS))
    await play(steps)
    # a window left by a combo with a modifier ends at its own timeout
    await asyncio.sleep(1.1)
    assert sent() == pick(expected, setting)
    assert not transform.is_suspended()


ISSUE_720_SETTINGS = dict(SETTINGS, issue={"suspend": 1.0, "multipurpose": 0.15})


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(ISSUE_720_SETTINGS))
async def test_issue_720_shift_then_multi_then_key(setting):
    """Toshy issue #720: Shift, then the multipurpose key, then C must give
    Ctrl+Shift+C, in the order pressed, and leave the key working as a hold
    afterwards."""
    values = ISSUE_720_SETTINGS[setting]
    configure({Key.LEFT_ALT: [Key.MUHENKAN, Key.RIGHT_CTRL],
               Key.RIGHT_ALT: [Key.HENKAN, Key.RIGHT_CTRL]}, values)
    held_past = values["multipurpose"] + 0.15
    await play(f"+LEFT_SHIFT +LEFT_ALT +C -C -LEFT_ALT -LEFT_SHIFT +LEFT_ALT w{held_past} -LEFT_ALT")
    assert sent() == ("+LEFT_SHIFT +RIGHT_CTRL +C -C -RIGHT_CTRL -LEFT_SHIFT "
                      "+RIGHT_CTRL -RIGHT_CTRL")


# The property that replaces the special cases: once decided, a multipurpose
# key behaves as a plain key of its identity pressed at the decision point.
# Each row is a sequence with the multipurpose keys above and the same
# sequence typed with plain keys modmapped to the identities they were
# decided as. The plain press sits where the decision put it, in the same
# batch as the deciding event: after the releases that passed while the key
# waited, before the modifier releases it held back. A hold decided by its
# timeout goes out at once, as suspended keys do when their window ends, so
# its plain press is placed where a plain modifier's own suspend window ends
# at the decision: multipurpose timeout minus suspend timeout after the press
# (at the press for the default pair, at the deadline for Toshy's pair).
EQUAL_COMBOS = {
    C("RC-a"):          C("Home"),
    C("C-Shift-z"):     C("F7"),
    C("Shift-a"):       C("F3"),
    C("Alt-f"):         C("Right"),
    C("Esc"):           C("C-Shift-k"),
    C("Shift-Enter"):   C("F5"),
    C("RC-Tab"):        [bind, C("Alt-Tab")],
}

ENTER_HOLD = {Key.ENTER: Key.RIGHT_CTRL}

EQUAL_ROWS = [
    # decided as the tap: the plain press goes with its release
    ("tap_alone", "+ENTER -ENTER", "+ENTER,-ENTER", {},
        "+ENTER -ENTER"),
    ("tap_caps_combo", "+CAPSLOCK -CAPSLOCK", "+CAPSLOCK,-CAPSLOCK",
        {Key.CAPSLOCK: Key.ESC},
        "+LEFT_CTRL +LEFT_SHIFT +K -K -LEFT_SHIFT -LEFT_CTRL"),
    ("tap_rolling_shift_combo", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT -ENTER",
        "+RIGHT_SHIFT +ENTER,-RIGHT_SHIFT,-ENTER", {},
        {"other": "+F5 -F5",
         "toshy": "+RIGHT_SHIFT -RIGHT_SHIFT +F5 -F5 -RIGHT_SHIFT"}),
    ("tap_after_plain_release", "+J +ENTER -J -ENTER", "+J -J +ENTER,-ENTER", {},
        "+J -J +ENTER -ENTER"),
    ("tap_meta_next_to_shift_combo", "+LEFT_SHIFT +LEFT_META -LEFT_META +A -A -LEFT_SHIFT",
        "+LEFT_SHIFT +LEFT_META,-LEFT_META +A -A -LEFT_SHIFT", {},
        "+LEFT_SHIFT +LEFT_META -LEFT_META -LEFT_SHIFT +F3 -F3 +LEFT_SHIFT -LEFT_SHIFT"),
    ("tap_ends_held_combo", "+LEFT_ALT +F +ENTER -ENTER -F -LEFT_ALT",
        "+LEFT_ALT +F +ENTER,-ENTER -F -LEFT_ALT", {},
        {"other": "+RIGHT -RIGHT +LEFT_ALT +ENTER -ENTER -LEFT_ALT",
         "toshy": "+LEFT_ALT -LEFT_ALT +RIGHT -RIGHT +LEFT_ALT +ENTER -ENTER -LEFT_ALT"}),
    ("tap_own_repeats_dropped", "+CAPSLOCK rCAPSLOCK rCAPSLOCK -CAPSLOCK",
        "+CAPSLOCK,-CAPSLOCK", {Key.CAPSLOCK: Key.ESC},
        "+LEFT_CTRL +LEFT_SHIFT +K -K -LEFT_SHIFT -LEFT_CTRL"),
    ("tap_other_key_repeat_passes", "+A +ENTER rA -A -ENTER", "+A rA -A +ENTER,-ENTER", {},
        "+A rA -A +ENTER -ENTER"),
    ("tap_then_plain_key_repeats", "+ENTER -ENTER +K rK rK -K", "+ENTER,-ENTER +K rK rK -K",
        {}, "+ENTER -ENTER +K rK rK -K"),
    # decided as the hold by another key's press: the plain press goes with it
    # (with suspend 0 the hold's window ends while the combo key is held: the
    # hold goes out when the combo ends, as for a plain Right Ctrl)
    ("hold_combo_no_lone_ctrl", "+ENTER +A -A -ENTER", "+ENTER,+A -A -ENTER",
        ENTER_HOLD, {"other": "+HOME -HOME", "toshy": "+HOME -HOME +RIGHT_CTRL -RIGHT_CTRL"}),
    ("hold_shift_first_combo", "+RIGHT_SHIFT +ENTER +Z -Z -ENTER -RIGHT_SHIFT",
        "+RIGHT_SHIFT +ENTER,+Z -Z -ENTER -RIGHT_SHIFT", ENTER_HOLD,
        {"other": "+F7 -F7",
         "toshy": "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT -RIGHT_CTRL +F7 -F7 "
                  "+RIGHT_CTRL +RIGHT_SHIFT -RIGHT_CTRL -RIGHT_SHIFT"}),
    ("hold_shift_after_combo", "+ENTER +LEFT_SHIFT +Z -Z -LEFT_SHIFT -ENTER",
        "+ENTER,+LEFT_SHIFT +Z -Z -LEFT_SHIFT -ENTER", ENTER_HOLD,
        {"other": "+F7 -F7",
         "toshy": "+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT -RIGHT_CTRL +F7 -F7 "
                  "+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT -RIGHT_CTRL"}),
    ("hold_issue_720_order", "+LEFT_SHIFT +BACKSLASH +C -C -BACKSLASH -LEFT_SHIFT",
        "+LEFT_SHIFT +BACKSLASH,+C -C -BACKSLASH -LEFT_SHIFT", {Key.BACKSLASH: Key.RIGHT_ALT},
        "+LEFT_SHIFT +RIGHT_ALT +C -C -RIGHT_ALT -LEFT_SHIFT"),
    ("hold_after_held_back_release", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT +K -K -ENTER",
        "+RIGHT_SHIFT +ENTER,-RIGHT_SHIFT,+K -K -ENTER", ENTER_HOLD,
        "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT +K -K -RIGHT_CTRL"),
    ("hold_after_plain_release", "+M +BACKSLASH -M +N -N -BACKSLASH",
        "+M -M +BACKSLASH,+N -N -BACKSLASH", {Key.BACKSLASH: Key.RIGHT_ALT},
        "+M -M +RIGHT_ALT +N -N -RIGHT_ALT"),
    ("hold_modifier_pressed_again",
        "+LEFT_ALT +CAPSLOCK -LEFT_ALT +LEFT_ALT +Q -Q -LEFT_ALT -CAPSLOCK",
        "+LEFT_ALT +CAPSLOCK,-LEFT_ALT,+LEFT_ALT +Q -Q -LEFT_ALT -CAPSLOCK",
        {Key.CAPSLOCK: Key.LEFT_CTRL},
        "+LEFT_ALT +LEFT_CTRL -LEFT_ALT +LEFT_ALT +Q -Q -LEFT_ALT -LEFT_CTRL"),
    ("hold_then_tap_rolling", "+ENTER +CAPSLOCK -ENTER -CAPSLOCK",
        "+ENTER +CAPSLOCK,-ENTER,-CAPSLOCK", {Key.ENTER: Key.RIGHT_CTRL, Key.CAPSLOCK: Key.ESC},
        "+RIGHT_CTRL +ESC -RIGHT_CTRL -ESC"),
    ("three_keys_hold_hold_tap", "+ENTER +CAPSLOCK +BACKSLASH -BACKSLASH -CAPSLOCK -ENTER",
        "+ENTER,+CAPSLOCK,+BACKSLASH,-BACKSLASH -CAPSLOCK -ENTER",
        {Key.ENTER: Key.RIGHT_CTRL, Key.CAPSLOCK: Key.LEFT_CTRL},
        "+RIGHT_CTRL +LEFT_CTRL +BACKSLASH -BACKSLASH -LEFT_CTRL -RIGHT_CTRL"),
    ("hold_mouse_button", "+ENTER +BTN_LEFT -BTN_LEFT -ENTER",
        "+ENTER,+BTN_LEFT -BTN_LEFT -ENTER", ENTER_HOLD,
        "+RIGHT_CTRL +BTN_MOUSE -BTN_MOUSE -RIGHT_CTRL"),
    ("hold_repeats_after_decision", "+ENTER +J -J rENTER rENTER -ENTER",
        "+ENTER,+J -J rENTER rENTER -ENTER", ENTER_HOLD,
        "+RIGHT_CTRL +J -J rRIGHT_CTRL rRIGHT_CTRL -RIGHT_CTRL"),
    ("hold_then_plain_key_repeats", "+ENTER +J rJ rJ -J -ENTER", "+ENTER,+J rJ rJ -J -ENTER",
        ENTER_HOLD, "+RIGHT_CTRL +J rJ rJ -J -RIGHT_CTRL"),
    ("hold_combo_repeats_held", "+ENTER +A rA rA rA -A -ENTER", "+ENTER,+A rA rA rA -A -ENTER",
        ENTER_HOLD, {"other": "+HOME -HOME", "toshy": "+HOME -HOME +RIGHT_CTRL -RIGHT_CTRL"}),
    ("hold_sticky_bind", "+ENTER +TAB -TAB +TAB -TAB -ENTER",
        "+ENTER,+TAB -TAB +TAB -TAB -ENTER", ENTER_HOLD,
        "+LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT"),
    ("other_modifier_repeat_while_waiting", "+LEFT_SHIFT w1.2 +ENTER rLEFT_SHIFT -ENTER -LEFT_SHIFT",
        "+LEFT_SHIFT w1.2 rLEFT_SHIFT +ENTER,-ENTER -LEFT_SHIFT", {},
        "+LEFT_SHIFT rLEFT_SHIFT -LEFT_SHIFT +F5 -F5 +LEFT_SHIFT -LEFT_SHIFT"),
    # decided as the hold by its timeout
    ("timeout_then_combo", "+ENTER w1.2 +A -A -ENTER",
        {"default": "+ENTER w1.2 +A -A -ENTER",
         "toshy": "w1.0 +ENTER w0.2 +A -A -ENTER",
         "irregular": "w0.4 +ENTER w0.8 +A -A -ENTER"},
        ENTER_HOLD, "+RIGHT_CTRL -RIGHT_CTRL +HOME -HOME +RIGHT_CTRL -RIGHT_CTRL"),
    ("timeout_after_held_back_shift", "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT w1.2 +Z -Z -ENTER",
        {"default": "+RIGHT_SHIFT +ENTER,-RIGHT_SHIFT w1.2 +Z -Z -ENTER",
         "toshy": "+RIGHT_SHIFT w1.0 +ENTER,-RIGHT_SHIFT w0.2 +Z -Z -ENTER",
         "irregular": "+RIGHT_SHIFT w0.4 +ENTER,-RIGHT_SHIFT w0.8 +Z -Z -ENTER"},
        ENTER_HOLD, "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT +Z -Z -RIGHT_CTRL"),
    ("timeout_own_repeats", "+CAPSLOCK w0.5 rCAPSLOCK w0.6 rCAPSLOCK -CAPSLOCK",
        {"default": "+CAPSLOCK w0.5 rCAPSLOCK w0.6 rCAPSLOCK -CAPSLOCK",
         "toshy": "w1.0 +CAPSLOCK w0.1 rCAPSLOCK -CAPSLOCK",
         "irregular": "w0.4 +CAPSLOCK w0.1 rCAPSLOCK w0.6 rCAPSLOCK -CAPSLOCK"},
        {Key.CAPSLOCK: Key.LEFT_CTRL}, "+LEFT_CTRL rLEFT_CTRL -LEFT_CTRL"),
]


async def _fresh(multi=None, plain=None, combos=None, timeout_values=None):
    """Start over inside one test: new output stub, configuration, state."""
    global _out
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()
    configure(multi, timeout_values=timeout_values,
              combos=dict(combos) if combos else None, plain=plain)


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("multi_steps, plain_steps, plain_maps, expected",
                         [row[1:] for row in EQUAL_ROWS], ids=[row[0] for row in EQUAL_ROWS])
async def test_same_as_plain_key(multi_steps, plain_steps, plain_maps, expected, setting):
    configure(timeout_values=SETTINGS[setting], combos=dict(EQUAL_COMBOS))
    await play(multi_steps + " w1.1")
    multi_out = sent()
    assert sorted(Key(code).name for code in _out.held()) == []
    assert not transform.is_suspended()
    await _fresh(multi={}, plain=plain_maps, combos=EQUAL_COMBOS,
                 timeout_values=SETTINGS[setting])
    await play(pick(plain_steps, setting) + " w1.1")
    assert multi_out == sent()
    assert multi_out == pick(expected, setting)


@pytest.mark.looptime
async def test_hold_identity_that_is_not_a_modifier():
    """A hold identity that is not a modifier is released by its own key's
    release, as a plain key modmapped to it would be."""
    configure({Key.F: [Key.F, Key.F13]})
    await play("+F +A -A -F")
    multi_out = sent()
    await _fresh(multi={}, plain={Key.F: Key.F13})
    await play("+F +A -A -F")
    assert multi_out == sent() == "+F13 +A -A -F13"


async def test_multitap_on_the_tap_identity():
    """A MultiTap on the tap identity counts each tap once (real time: the
    multi-tap filter reads the wall clock)."""
    combos = {C("Enter"): MultiTap(tap_1_action=C("F1"), tap_2_action=C("F2"))}
    configure(combos=combos)
    await play("+ENTER -ENTER w0.1 +ENTER -ENTER w0.5")
    assert sent() == "+F2 -F2"


@pytest.mark.looptime
async def test_ignore_repeating_keys_still_drops_own_repeats(monkeypatch):
    """The blind repeat passthrough never sends a waiting key's repeats."""
    monkeypatch.setattr(transform, "ignore_repeating_keys", True)
    configure()
    await play("+ENTER rENTER rENTER -ENTER")
    assert sent() == "+ENTER -ENTER"


@pytest.mark.looptime
async def test_recent_pointer_use_makes_the_press_a_hold(monkeypatch):
    """Pointer used just before the press (a motionless click to come): the
    key is the hold at once, as on a modifier press."""
    monkeypatch.setattr(pointer_monitor, "recent_activity_within", lambda *args: True)
    configure()
    await play("+ENTER")
    assert sent() == "+RIGHT_CTRL"
    assert transform._pending_multi is None
    await play("-ENTER")
    assert sent() == "+RIGHT_CTRL -RIGHT_CTRL"


@pytest.mark.looptime
async def test_wheel_decides_hold_with_no_suspend_window():
    configure()
    await play("+CAPSLOCK")
    assert not transform.is_suspended()
    on_event(InputEvent(0, 0, EV_REL, REL_WHEEL, 1), _kb)
    assert sent() == "+LEFT_CTRL"
    await play("-CAPSLOCK")
    assert sent() == "+LEFT_CTRL -LEFT_CTRL"


@pytest.mark.looptime
async def test_held_combo_ends_at_the_multipurpose_press():
    """A held combo ends when the multipurpose key goes down, as for any key
    press, not later when the key is decided."""
    configure(combos={C("Alt-f"): C("Right")})
    await play("+LEFT_ALT +F +ENTER")
    assert sent() == "+RIGHT -RIGHT"
    await play("-ENTER -F -LEFT_ALT")
    assert sent() == "+RIGHT -RIGHT +LEFT_ALT +ENTER -ENTER -LEFT_ALT"


@pytest.mark.looptime
async def test_reset_cancels_the_waiting_timer():
    configure()
    await play("+ENTER")
    record = transform._pending_multi
    reset_transform()
    assert record.timer.cancelled()
    assert transform._pending_multi is None


# ─── Timers, under each timeout setting ─────────────────────────────────────


@pytest.mark.looptime
@each_setting
async def test_held_back_release_goes_out_at_the_deadline(setting):
    """Shift released right after the multipurpose press, nothing else: the
    Shift release waits for the hold decision at the deadline, not longer,
    and no timer is left set afterwards."""
    suspend, multi = SETTINGS[setting]["suspend"], SETTINGS[setting]["multipurpose"]
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +ENTER -RIGHT_SHIFT")      # Enter pressed at 0.01 s
    await asyncio.sleep(multi - 0.07)                   # 0.04 s before the deadline
    # Shift's own window may have ended: Shift is out, its release is not
    assert sent() == ("+RIGHT_SHIFT" if suspend < multi - 0.05 else "")
    await asyncio.sleep(0.1)                            # past the deadline
    assert sent() == "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT"
    assert not transform.is_suspended()
    await play("-ENTER")
    assert sent() == "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_SHIFT -RIGHT_CTRL"
    assert not transform.is_suspended()


@pytest.mark.looptime
@each_setting
async def test_three_modifier_releases_do_not_move_the_deadline(setting):
    """Shift, Ctrl and Alt pressed first, then Enter; the three are released
    one after another while Enter waits. Enter is the hold at its own
    deadline, not later; the modifiers' own window ends before it and sends
    their presses only. The releases keep their order."""
    multi = SETTINGS[setting]["multipurpose"]
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +LEFT_CTRL +LEFT_ALT")     # ends about 0.03 s
    await asyncio.sleep(0.27)
    await play("+ENTER")                                # at 0.30 s
    await play("w0.1 -RIGHT_SHIFT w0.1 -LEFT_CTRL w0.1 -LEFT_ALT")
    await asyncio.sleep(multi - 0.38)                   # 0.04 s before the deadline
    assert sent() == "+RIGHT_SHIFT +LEFT_CTRL +LEFT_ALT"
    await asyncio.sleep(0.1)
    assert sent() == ("+RIGHT_SHIFT +LEFT_CTRL +LEFT_ALT +RIGHT_CTRL "
                      "-RIGHT_SHIFT -LEFT_CTRL -LEFT_ALT")
    await play("-ENTER")
    assert not transform.is_suspended()


@pytest.mark.looptime
@each_setting
async def test_earlier_modifier_timer_does_not_decide_the_multi_key(setting):
    """Shift's own suspend window ends before Enter's deadline. That sends
    Shift but leaves Enter waiting until its own deadline."""
    suspend, multi = SETTINGS[setting]["suspend"], SETTINGS[setting]["multipurpose"]
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT")                          # at 0 s
    await asyncio.sleep(suspend / 2)
    await play("+ENTER")                                # deadline: multi after this
    await asyncio.sleep(multi - 0.06)
    assert sent() == "+RIGHT_SHIFT"
    await asyncio.sleep(0.1)
    assert sent() == "+RIGHT_SHIFT +RIGHT_CTRL"
    await play("-ENTER -RIGHT_SHIFT")
    assert sent() == "+RIGHT_SHIFT +RIGHT_CTRL -RIGHT_CTRL -RIGHT_SHIFT"
    assert not transform.is_suspended()


@pytest.mark.looptime
@each_setting
async def test_decided_key_timer_does_not_decide_the_next_one(setting):
    """Each multipurpose press has its own timer, cancelled when it is
    decided: an earlier key's timer never decides a later key early."""
    multi = SETTINGS[setting]["multipurpose"]
    configure(timeout_values=SETTINGS[setting])
    await play("+ENTER +A -A -ENTER")                   # decided at about 0.01 s
    await asyncio.sleep(multi / 2 - 0.04)
    await play("+CAPSLOCK")                             # deadline 1.5 x multi
    await asyncio.sleep(multi / 2 + 0.1)                # past Enter's own deadline
    assert sent() == "+RIGHT_CTRL +A -A -RIGHT_CTRL"
    await asyncio.sleep(multi / 2 - 0.16)               # 0.05 s before Caps's deadline
    assert sent() == "+RIGHT_CTRL +A -A -RIGHT_CTRL"
    await asyncio.sleep(0.1)
    assert sent() == "+RIGHT_CTRL +A -A -RIGHT_CTRL +LEFT_CTRL"
    await play(f"-CAPSLOCK +ENTER -ENTER w{multi / 3:.2f} +ENTER")   # a tap, then held again
    await asyncio.sleep(multi - 0.06)
    assert sent() == "+RIGHT_CTRL +A -A -RIGHT_CTRL +LEFT_CTRL -LEFT_CTRL +ENTER -ENTER"
    await play("w0.1 -ENTER")
    assert sent().endswith("+ENTER -ENTER +RIGHT_CTRL -RIGHT_CTRL")


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("ending", ["release", "press", "pointer", "wheel", "shutdown", "timeout"])
async def test_timer_cancelled_on_every_exit(ending, setting):
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +BACKSLASH -RIGHT_SHIFT")
    record = transform._pending_multi
    assert record is not None and not record.timer.cancelled()
    if ending == "release":
        await play("-BACKSLASH")
    elif ending == "press":
        await play("+X -X -BACKSLASH")
    elif ending == "pointer":
        transform._on_pointer_use()
        await play("-BACKSLASH")
    elif ending == "wheel":
        on_event(InputEvent(0, 0, EV_REL, REL_WHEEL, -1), _kb)
        await play("-BACKSLASH")
    elif ending == "shutdown":
        transform.shutdown()
    else:
        await play("w1.1 -BACKSLASH")
    assert transform._pending_multi is None
    if ending != "timeout":
        assert record.timer.cancelled()
    out_before = sent()
    await asyncio.sleep(1.2)
    assert sent() == out_before
    assert not transform.is_suspended()


@pytest.mark.looptime
@each_setting
async def test_pointer_window_stays_open_while_waiting(setting):
    """Shift's suspend window ends while the multipurpose key waits: the
    pointer window stays open for the waiting key, and closes once it is
    decided."""
    suspend = SETTINGS[setting]["suspend"]
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT")
    await asyncio.sleep(suspend / 2)
    await play("+CAPSLOCK")
    await asyncio.sleep(suspend / 2 + 0.05)             # Shift's window has ended
    assert sent() == "+RIGHT_SHIFT"
    assert not transform.is_suspended()
    assert pointer_monitor._listening
    await play("-CAPSLOCK -RIGHT_SHIFT")
    assert sent() == "+RIGHT_SHIFT +ESC -ESC -RIGHT_SHIFT"
    assert not pointer_monitor._listening


@pytest.mark.looptime
@each_setting
async def test_pointer_use_decides_hold_and_sends_held_back_release(setting):
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_ALT +BACKSLASH -RIGHT_ALT")
    assert sent() == ("" if SETTINGS[setting]["suspend"] > 0.05 else "+LEFT_SHIFT")
    transform._on_pointer_use()     # what the pointer monitor calls
    assert sent() == "+LEFT_SHIFT +RIGHT_ALT -LEFT_SHIFT"
    await play("-BACKSLASH")
    assert sent() == "+LEFT_SHIFT +RIGHT_ALT -LEFT_SHIFT -RIGHT_ALT"


@pytest.mark.looptime
@each_setting
async def test_wheel_on_grabbed_device_decides_hold(setting):
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +CAPSLOCK -RIGHT_SHIFT")
    on_event(InputEvent(0, 0, EV_REL, REL_WHEEL, 1), _kb)
    assert sent() == "+RIGHT_SHIFT +LEFT_CTRL -RIGHT_SHIFT"
    await play("-CAPSLOCK")
    assert sent() == "+RIGHT_SHIFT +LEFT_CTRL -RIGHT_SHIFT -LEFT_CTRL"


# ─── Shutdown: a waiting key is dropped, undecided ──────────────────────────


@pytest.mark.looptime
@each_setting
async def test_shutdown_while_waiting_after_held_back_release(setting):
    """Shift released while Enter waits, then shutdown: Enter is dropped, its
    hold never goes out, and Shift is lifted if it is on the output."""
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +ENTER -RIGHT_SHIFT")
    transform.shutdown()
    assert sent() == ("" if SETTINGS[setting]["suspend"] > 0.05
                      else "+RIGHT_SHIFT -RIGHT_SHIFT")
    assert transform._pending_multi is None
    assert not transform.is_suspended()
    await asyncio.sleep(1.2)
    assert "RIGHT_CTRL" not in sent()


@pytest.mark.looptime
@each_setting
async def test_shutdown_with_shift_held_then_waiting_key(setting):
    configure(timeout_values=SETTINGS[setting])
    await play("+RIGHT_SHIFT +CAPSLOCK")
    transform.shutdown()
    transform.shutdown()                                # a second call is harmless
    await asyncio.sleep(1.2)
    assert "LEFT_CTRL" not in sent() and "ESC" not in sent()
    assert sent() in ("", "+RIGHT_SHIFT -RIGHT_SHIFT")


@pytest.mark.looptime
async def test_shutdown_with_alt_on_the_output_then_waiting_key():
    configure()
    await play("+LEFT_ALT w1.2 +CAPSLOCK")
    assert sent() == "+LEFT_ALT"
    transform.shutdown()
    assert sent() == "+LEFT_ALT -LEFT_ALT"


@pytest.mark.looptime
async def test_shutdown_runs_no_command_of_a_waiting_key():
    """A waiting key whose hold identity has a keymap command: shutdown does
    not decide it, so the command is not called."""
    calls = []
    configure({Key.F: [Key.F, Key.F13]}, combos={C("F13"): lambda: calls.append("F13")})
    await play("+RIGHT_SHIFT +F")
    transform.shutdown()
    await asyncio.sleep(1.2)
    assert calls == []
    assert "F13" not in sent()


# ─── A held combo keeps a modifier it consumed off the output ───────────────

# Caps is Esc or Right Ctrl here. While the combo's output key is held down
# (compositor repeat), the Right Ctrl the combo consumed must not go out,
# whatever timer ends its suspend window; it is restored when the held combo
# ends if it is still held.
HELD_COMBO_KEYS = {Key.CAPSLOCK: [Key.ESC, Key.RIGHT_CTRL]}
HELD_COMBOS = {C("RC-Left_Brace"): C("Alt-Left"), C("RC-Right"): C("End"),
               C("RC-Tab"): [bind, C("Alt-Tab")]}

HELD_COMBO_ROWS = [
    ("multi_hold_alt_left", "+CAPSLOCK w0.2 +LEFT_BRACE w0.7 rLEFT_BRACE -LEFT_BRACE -CAPSLOCK",
        {"other": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT",
         "toshy": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL",
         "irregular": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL"}),
    ("multi_hold_end", "+CAPSLOCK w0.2 +RIGHT w0.7 rRIGHT -RIGHT -CAPSLOCK",
        {"other": "+END -END",
         "toshy": "+END -END +RIGHT_CTRL -RIGHT_CTRL",
         "irregular": "+END -END +RIGHT_CTRL -RIGHT_CTRL"}),
    ("plain_ctrl_same_batch", "+RIGHT_CTRL,+LEFT_BRACE w0.7 rLEFT_BRACE -LEFT_BRACE -RIGHT_CTRL",
        {"other": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT",
         "toshy": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL",
         "irregular": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL"}),
    ("outlasting_the_suspend_timeout",
        "+CAPSLOCK w0.2 +LEFT_BRACE w1.5 rLEFT_BRACE -LEFT_BRACE -CAPSLOCK",
        "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL"),
    ("second_combo_while_held",
        "+CAPSLOCK w0.2 +LEFT_BRACE w1.5 +RIGHT -RIGHT -LEFT_BRACE -CAPSLOCK",
        "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL +END -END +RIGHT_CTRL -RIGHT_CTRL"),
    # the restored modifier is known to be on the output: a bind lifts it
    ("bind_after_restore",
        "+CAPSLOCK w0.2 +LEFT_BRACE w1.5 +TAB -TAB -LEFT_BRACE -CAPSLOCK",
        "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_ALT"),
    ("hold_released_before_the_key",
        "+CAPSLOCK w0.2 +LEFT_BRACE w1.5 -CAPSLOCK -LEFT_BRACE",
        "+LEFT_ALT +LEFT -LEFT -LEFT_ALT"),
    ("hold_released_after_the_key",
        "+CAPSLOCK w0.2 +LEFT_BRACE w0.3 -LEFT_BRACE w0.3 -CAPSLOCK",
        {"default": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT",
         "other": "+LEFT_ALT +LEFT -LEFT -LEFT_ALT +RIGHT_CTRL -RIGHT_CTRL"}),
]


def _ctrl_pressed_while_combo_key_down(combo_key):
    """True if Right Ctrl went down on the output while combo_key was down."""
    down = False
    for action, key in _out.keys():
        if key == combo_key:
            down = int(action) != 0
        elif key == Key.RIGHT_CTRL and int(action) == 1 and down:
            return True
    return False


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [row[1:] for row in HELD_COMBO_ROWS],
                         ids=[row[0] for row in HELD_COMBO_ROWS])
async def test_held_combo_keeps_consumed_modifier_off(steps, expected, setting):
    configure(HELD_COMBO_KEYS, SETTINGS[setting], combos=dict(HELD_COMBOS))
    await play(steps + " w1.1")
    assert not _ctrl_pressed_while_combo_key_down(Key.LEFT)
    assert not _ctrl_pressed_while_combo_key_down(Key.END)
    assert sent() == pick(expected, setting)
    assert not transform.is_suspended()


# ─── A keymap command that raises during the decision ───────────────────────


def _raise_on_purpose():
    raise RuntimeError("a keymap command failed on purpose")


async def play_catching(steps):
    """play(), but each event's exception is caught and counted, as the
    dispatcher in input.py does."""
    raised = 0
    for group in steps.split():
        for step in group.split(','):
            kind, rest = step[0], step[1:]
            if kind == 'w':
                await asyncio.sleep(float(rest))
                continue
            try:
                {'+': press, '-': release, 'r': repeat}[kind](Key[rest])
            except RuntimeError:
                raised += 1
        await asyncio.sleep(0.01)
    return raised


RAISING_ROWS = [
    ("tap_rolling", {C("Shift-Enter"): _raise_on_purpose},
        "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT -ENTER"),
    ("tap_nested", {C("Shift-Enter"): _raise_on_purpose},
        "+RIGHT_SHIFT +ENTER -ENTER -RIGHT_SHIFT"),
    ("tap_rolling_alt_then_typing", {C("Alt-Enter"): _raise_on_purpose},
        "+LEFT_ALT +ENTER -LEFT_ALT -ENTER +K -K"),
    ("hold_not_a_modifier_rolling", {C("Shift-F13"): _raise_on_purpose},
        "+RIGHT_SHIFT +F -RIGHT_SHIFT +J -J -F"),
    ("hold_not_a_modifier_nested", {C("Shift-F13"): _raise_on_purpose},
        "+LEFT_SHIFT +F +J -J -F -LEFT_SHIFT"),
    ("hold_combo_raises", {C("RC-a"): _raise_on_purpose},
        "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT +A -A -ENTER"),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("combos, steps", [row[1:] for row in RAISING_ROWS],
                         ids=[row[0] for row in RAISING_ROWS])
async def test_raising_command_leaves_no_modifier_held(combos, steps, setting):
    multi = dict(MULTI_KEYS)
    multi[Key.F] = [Key.F, Key.F13]
    configure(multi, SETTINGS[setting], combos=dict(combos))
    raised = await play_catching(steps + " w1.1")
    assert raised >= 1
    assert transform._pending_multi is None
    assert [k.name for k in transform._key_states] == []
    assert not transform.is_suspended()


# ─── Other paths the redesign meets ─────────────────────────────────────────


@pytest.mark.looptime
@each_setting
async def test_bind_after_a_hold_that_is_not_a_modifier(setting):
    """F held as F13 (not a modifier), Enter held as Right Ctrl with a bind on
    Right Ctrl+Tab: nothing is left down, and the output equals plain F13
    and plain Right Ctrl typed at the decision points."""
    combos = {C("RC-Tab"): [bind, C("Alt-Tab")], C("C-j"): C("F7")}
    steps = "+F +J -J +ENTER +TAB -TAB w0.4 +TAB -TAB -ENTER -F"
    configure({Key.F: [Key.F, Key.F13], Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]},
              SETTINGS[setting], combos=dict(combos))
    await play(steps + " w1.1")
    multi_out = sent()
    assert sorted(Key(code).name for code in _out.held()) == []
    await _fresh(multi={}, plain={Key.F: Key.F13, Key.ENTER: Key.RIGHT_CTRL}, combos=combos,
                 timeout_values=SETTINGS[setting])
    await play("+F,+J -J +ENTER,+TAB -TAB w0.4 +TAB -TAB -ENTER -F w1.1")
    assert multi_out == sent() == "+F13 +J -J +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT -F13"


@pytest.mark.looptime
@each_setting
async def test_modifier_after_a_hold_that_is_not_a_modifier(setting):
    """A hold identity that is not a modifier does not count as a held
    modifier: Ctrl pressed after it is suspended as after a plain F13."""
    combos = {C("C-j"): C("F7")}
    configure({Key.F: [Key.F, Key.F13]}, SETTINGS[setting], combos=dict(combos))
    await play("+F w1.2 +LEFT_CTRL +J -J -LEFT_CTRL -F w1.1")
    multi_out = sent()
    await _fresh(multi={}, plain={Key.F: Key.F13}, combos=combos,
                 timeout_values=SETTINGS[setting])
    await play("w1.0 +F w0.2 +LEFT_CTRL +J -J -LEFT_CTRL -F w1.1")
    assert multi_out == sent()
    assert multi_out == pick({"toshy": "+F13 +LEFT_CTRL -LEFT_CTRL +F7 -F7 +LEFT_CTRL -LEFT_CTRL -F13",
                              "other": "+F13 +F7 -F7 -F13"}, setting)


ESCAPE_COMBOS = {C("C-q"): escape_next_key, C("C-a"): C("Home"), C("Shift-a"): C("F3"),
                 C("RC-a"): C("End")}

# With suspend 0 the trigger's Ctrl is on the output before the trigger, and
# escape_next_key does not lift what is already out (as on main).
ESCAPE_ROWS = [
    # the trigger's own Ctrl stays stripped from the escaped key; it goes out
    # when a later resume sends it, as on main
    ("trigger_ctrl_held", "+LEFT_CTRL +Q -Q +A -A -LEFT_CTRL",
        {"other": "+A -A", "toshy": "+LEFT_CTRL +A -A -LEFT_CTRL"}),
    ("trigger_ctrl_held_shift_after", "+LEFT_CTRL +Q -Q +LEFT_SHIFT +A -A -LEFT_SHIFT -LEFT_CTRL",
        {"other": "+LEFT_SHIFT +A -A +LEFT_CTRL -LEFT_SHIFT -LEFT_CTRL",
         "toshy": "+LEFT_CTRL +LEFT_SHIFT +A -A -LEFT_SHIFT -LEFT_CTRL"}),
    ("plain_ctrl_after", "+LEFT_CTRL +Q -Q -LEFT_CTRL +RIGHT_CTRL +A -A -RIGHT_CTRL",
        {"other": "+RIGHT_CTRL +A -A -RIGHT_CTRL",
         "toshy": "+LEFT_CTRL -LEFT_CTRL +RIGHT_CTRL +A -A -RIGHT_CTRL"}),
    ("multi_hold_after", "+LEFT_CTRL +Q -Q -LEFT_CTRL +ENTER +A -A -ENTER",
        {"other": "+RIGHT_CTRL +A -A -RIGHT_CTRL",
         "toshy": "+LEFT_CTRL -LEFT_CTRL +RIGHT_CTRL +A -A -RIGHT_CTRL"}),
    ("trigger_ctrl_pressed_again", "+LEFT_CTRL +Q -Q -LEFT_CTRL +LEFT_CTRL +A -A -LEFT_CTRL",
        {"other": "+LEFT_CTRL +A -A -LEFT_CTRL",
         "toshy": "+LEFT_CTRL -LEFT_CTRL +LEFT_CTRL +A -A -LEFT_CTRL"}),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [row[1:] for row in ESCAPE_ROWS],
                         ids=[row[0] for row in ESCAPE_ROWS])
async def test_escape_next_key_with_modifiers_pressed_after(steps, expected, setting):
    """escape_next_key: the escaped key goes out without the trigger combo's
    own modifiers, with the modifiers pressed after the trigger."""
    configure(timeout_values=SETTINGS[setting], combos=dict(ESCAPE_COMBOS))
    await play(steps + " w1.1")
    assert sent() == pick(expected, setting)


@pytest.mark.looptime
async def test_modifier_release_held_back_once():
    """A repeated release event of a modifier while a key waits is queued
    once."""
    configure()
    await play("+RIGHT_SHIFT +ENTER -RIGHT_SHIFT")
    release(Key.RIGHT_SHIFT)
    release(Key.RIGHT_SHIFT)
    assert len(transform._pending_multi.queue) == 1
    await play("-ENTER")
    assert sent() == "+RIGHT_SHIFT +ENTER -RIGHT_SHIFT -ENTER"

# End of File #
