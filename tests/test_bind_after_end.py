"""
What a bind leaves on the output when it ends, read against the output's own
state. A held output key that a pressed physical key has as its identity
goes to that key, on the output only if the output still holds it (a plain
combo run during the bind lifts the bind's keys). Input modifiers still down
and off the output come back for the next key, button or wheel scroll, and
not for pointer motion: restored and then released with nothing in
between, they would be a lone modifier tap.

Each row runs under three timeout settings, and every test checks that
nothing is left held on the output.
"""
import asyncio
import warnings

import pytest
from evdev.ecodes import (BTN_LEFT, EV_ABS, EV_KEY, EV_REL, ABS_X, REL_HWHEEL,
                          REL_WHEEL, REL_X, REL_Y)
from evdev.events import InputEvent
from lib.api import _kb, press, release, repeat
from lib.wheel_frames import (REL_HWHEEL_HI_RES, REL_WHEEL_HI_RES, notch_events,
                               partial_events)
from lib.uinput_stub import UInputStub

from xwaykeyz import pointer_monitor, transform
from xwaykeyz.config_api import C, bind, keymap, reset_configuration, timeouts
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, on_event, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)


_out = None

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
each_setting = pytest.mark.parametrize("setting", list(SETTINGS))

COMBOS = {
    C("RC-Tab"):            [bind, C("Alt-Tab")],
    C("Super-RC-Grave"):    [bind, C("Alt-Grave")],
    C("Alt-RC-F2"):         [bind, C("C-Alt-F2")],
    C("Shift-RC-Right_Brace"): [bind, C("C-Tab")],
    C("RC-A"):              C("C-A"),
    C("RC-C"):              C("C-C"),
    C("RC-Q"):              C("Alt-F4"),
}

POINTER = {
    "wheel":        notch_events(-1),
    "wheels":       notch_events(3),
    "hwheel":       notch_events(1, horizontal=True),
    "hires":        partial_events(60),
    "motion":       [(EV_REL, REL_X, 4), (EV_REL, REL_Y, -3)],
    "abs":          [(EV_ABS, ABS_X, 517)],
}
# The high-resolution codes, which the virtual device does not carry, are
# left out (as are REL_Y and a frame's SYN_REPORT)
POINTER_WORDS = {REL_WHEEL: "~wheel", REL_HWHEEL: "~hwheel", REL_WHEEL_HI_RES: None,
                 REL_HWHEEL_HI_RES: None, REL_X: "~motion", REL_Y: None}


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


def configure(setting):
    timeouts(**SETTINGS[setting])
    keymap("default", dict(COMBOS))
    boot_config()


async def play(steps):
    for step in steps.split():
        if step in POINTER:
            for event_type, code, value in POINTER[step]:
                on_event(InputEvent(0, 0, event_type, code, value), _kb)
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
            words.append({0: '-', 1: '+', 2: 'r'}[value] + Key(code).name)
        elif event_type == EV_REL and POINTER_WORDS.get(code):
            words.append(POINTER_WORDS[code])
        elif event_type == EV_ABS:
            words.append("~abs")
    return ' '.join(words)


def releases_of_keys_not_down():
    """Releases the output sends for a key it does not hold."""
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


# (name, steps, expected output). Physical Left Alt pressed during an Alt
# bind after a plain Cmd combo (run as a held combo) lifted the bind's Alt:
# at the bind's end the output does not hold Alt, so Left Alt waits off the
# output and comes back for the next key, and its release lifts what it put
# down. Main sends Alt with the next key and then a second release of Alt.
OWNER_ROWS = [
    ("cold_review_sequence",
        "+RIGHT_CTRL +TAB -TAB +A -A +LEFT_ALT -RIGHT_CTRL +S -S -LEFT_ALT",
        {"other": "+LEFT_ALT +TAB -TAB -LEFT_ALT +LEFT_CTRL +A -A -LEFT_CTRL "
                  "+LEFT_ALT +S -S -LEFT_ALT",
         "toshy": "+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_ALT +LEFT_CTRL +A -A "
                  "-LEFT_CTRL +LEFT_ALT +S -S -LEFT_ALT"}),
    ("other_combo_repeating_owner_repeats_before_the_end",
        "+RIGHT_CTRL +TAB -TAB +C rC rC -C +LEFT_ALT rLEFT_ALT -RIGHT_CTRL +S -S w0.4 "
        "+K -K -LEFT_ALT +J -J",
        {"other": "+LEFT_ALT +TAB -TAB -LEFT_ALT +LEFT_CTRL +C -C -LEFT_CTRL "
                  "+LEFT_ALT +S -S +K -K -LEFT_ALT +J -J",
         "toshy": "+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB -LEFT_ALT +LEFT_CTRL +C -C "
                  "-LEFT_CTRL +LEFT_ALT rLEFT_ALT +S -S +K -K -LEFT_ALT +J -J"}),
    # the holder released before the owner's press: the bind has ended, and
    # the owner is an ordinary modifier
    ("holder_released_before_the_owner",
        "+RIGHT_CTRL +TAB -TAB +Q -Q -RIGHT_CTRL +LEFT_ALT +S -S -LEFT_ALT +J -J",
        {"other": "+LEFT_ALT +TAB -TAB +F4 -F4 -LEFT_ALT +LEFT_ALT +S -S -LEFT_ALT +J -J",
         "toshy": "+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +F4 -F4 -LEFT_ALT "
                  "+LEFT_ALT +S -S -LEFT_ALT +J -J"}),
    # the output still holds Alt: the owner keeps it as it is
    ("owner_with_the_key_still_down",
        "+RIGHT_CTRL +TAB -TAB +LEFT_ALT w1.2 +TAB -TAB -RIGHT_CTRL +S -S -LEFT_ALT +J -J",
        {"other": "+LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB +S -S -LEFT_ALT +J -J",
         "toshy": "+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +LEFT_ALT +TAB -TAB "
                  "+S -S -LEFT_ALT +J -J"}),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [row[1:] for row in OWNER_ROWS],
                         ids=[row[0] for row in OWNER_ROWS])
async def test_owner_takes_what_the_output_holds(steps, expected, setting):
    configure(setting)
    await play(steps + " w1.2")
    assert sent() == pick(expected, setting)
    assert releases_of_keys_not_down() == []
    assert transform._key_states == {}
    assert transform._after_bind == []


# (name, steps, expected output). Super still held when the bind on
# Super+Cmd+Grave ends: a key, a button or a wheel scroll (vertical,
# horizontal, or a high-resolution event alone) brings it back, pointer
# motion and absolute events do not, and its release then sends nothing.
AFTER_BIND_ROWS = [
    ("wheel", "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL motion wheel motion -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT ~motion +LEFT_META ~wheel ~motion -LEFT_META",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT ~motion +LEFT_META ~wheel ~motion -LEFT_META"}),
    ("horizontal_wheel_after_a_wait",
        "+RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -RIGHT_CTRL w0.5 abs hwheel hwheel -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT ~abs +LEFT_META ~hwheel ~hwheel -LEFT_META",
         "toshy": "+RIGHT_CTRL +LEFT_META -RIGHT_CTRL -LEFT_META +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT ~abs +LEFT_META ~hwheel ~hwheel -LEFT_META"}),
    # A partial notch is a frame with only the high-resolution code, which
    # the virtual device does not carry: it reaches nobody and restores
    # nothing. Main put Super back for it, a lone Super tap at the release
    # (all three settings).
    ("high_resolution_event_alone",
        "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE +GRAVE -GRAVE -RIGHT_CTRL hires -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_ALT",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "+GRAVE -GRAVE -LEFT_ALT"}),
    # a partial notch, then three full ones: Super goes down once, before the
    # first notch, and stays down
    ("partial_then_full_notches",
        "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL hires wheels -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +LEFT_META ~wheel ~wheel ~wheel -LEFT_META",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT +LEFT_META ~wheel ~wheel ~wheel -LEFT_META"}),
    ("button", "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL motion +BTN_LEFT -BTN_LEFT -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT ~motion +LEFT_META +BTN_MOUSE -BTN_MOUSE "
                  "-LEFT_META",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT ~motion +LEFT_META +BTN_MOUSE -BTN_MOUSE -LEFT_META"}),
    ("button_after_super_repeats",
        "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL rLEFT_META rLEFT_META +BTN_RIGHT "
        "-BTN_RIGHT -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT +LEFT_META +BTN_RIGHT -BTN_RIGHT -LEFT_META",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT +LEFT_META +BTN_RIGHT -BTN_RIGHT -LEFT_META"}),
    # Shift held off the output by a bind that does not carry it: a later
    # press of the bind's key (a combo, which resuspends the held keys) must
    # not let the suspend timer bring it back, mid-bind or after it
    ("shift_waits_through_a_suspend_timeout_mid_bind",
        "+RIGHT_CTRL +LEFT_SHIFT +RIGHT_BRACE -RIGHT_BRACE +RIGHT_BRACE -RIGHT_BRACE w1.2 "
        "+RIGHT_BRACE rRIGHT_BRACE -RIGHT_BRACE -RIGHT_CTRL w0.5 -LEFT_SHIFT +J -J",
        {"other": "+LEFT_CTRL +TAB -TAB +TAB -TAB +TAB -TAB +TAB -TAB -LEFT_CTRL +J -J",
         "toshy": "+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT +LEFT_CTRL +TAB -TAB +TAB -TAB "
                  "+TAB -TAB +TAB -TAB -LEFT_CTRL -RIGHT_CTRL +J -J"}),
    ("shift_waits_through_a_suspend_timeout_after_the_bind",
        "+RIGHT_CTRL +LEFT_SHIFT +RIGHT_BRACE -RIGHT_BRACE +RIGHT_BRACE -RIGHT_BRACE "
        "+RIGHT_BRACE -RIGHT_BRACE -RIGHT_CTRL w1.4 motion +K -K -LEFT_SHIFT",
        {"other": "+LEFT_CTRL +TAB -TAB +TAB -TAB +TAB -TAB -LEFT_CTRL ~motion "
                  "+LEFT_SHIFT +K -K -LEFT_SHIFT",
         "toshy": "+RIGHT_CTRL +LEFT_SHIFT -LEFT_SHIFT +LEFT_CTRL +TAB -TAB +TAB -TAB "
                  "+TAB -TAB -LEFT_CTRL -RIGHT_CTRL ~motion +LEFT_SHIFT +K -K -LEFT_SHIFT"}),
    ("motion_only", "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL motion abs motion -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT ~motion ~abs ~motion",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT ~motion ~abs ~motion"}),
    ("motion_then_a_key", "+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL motion +K -K motion -LEFT_META",
        {"other": "+LEFT_ALT +GRAVE -GRAVE -LEFT_ALT ~motion +LEFT_META +K -K ~motion -LEFT_META",
         "toshy": "+LEFT_META +RIGHT_CTRL -LEFT_META -RIGHT_CTRL +LEFT_ALT +GRAVE -GRAVE "
                  "-LEFT_ALT ~motion +LEFT_META +K -K ~motion -LEFT_META"}),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [row[1:] for row in AFTER_BIND_ROWS],
                         ids=[row[0] for row in AFTER_BIND_ROWS])
async def test_modifiers_after_bind_come_back_for_what_needs_them(steps, expected, setting):
    configure(setting)
    await play(steps + " w1.2")
    assert sent() == pick(expected, setting)
    assert releases_of_keys_not_down() == []
    assert transform._key_states == {}
    assert transform._after_bind == []


class UngrabbedPointer:
    """A pointer the keymapper does not grab, as the pointer monitor reads it."""
    name, path = "ungrabbed test pointer", "/dev/input/ungrabbed-test-pointer"

    def __init__(self, events):
        self.events = [InputEvent(0, 0, *event) for event in events]

    def read_one(self):
        return self.events.pop(0) if self.events else None


# A pointer the keymapper does not grab reaches the compositor directly; the
# pointer monitor sees its events only alongside it, so a restore would come
# after the click or scroll it was for. Decided: none of its events brings
# back the modifiers held off the output after a bind, so none can turn
# their release into a lone modifier tap. The monitor's window is held open
# here, as it is while a key is suspended, so the callback does run.
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("events", [
    [(EV_KEY, BTN_LEFT, 1), (EV_KEY, BTN_LEFT, 0)],
    notch_events(2) + notch_events(-1, horizontal=True),
    [(EV_REL, REL_X, 7), (EV_REL, REL_Y, 2), (EV_ABS, ABS_X, 311)],
], ids=["click", "wheel", "motion"])
@pytest.mark.parametrize("gesture, still_held", [
    ("+LEFT_META +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL", "LEFT_META"),
    # the second press resuspends the held keys, Shift among them
    ("+RIGHT_CTRL +LEFT_SHIFT +RIGHT_BRACE -RIGHT_BRACE +RIGHT_BRACE -RIGHT_BRACE -RIGHT_CTRL",
        "LEFT_SHIFT"),
], ids=["super_after_grave", "shift_after_tab_navigation"])
async def test_ungrabbed_pointer_does_not_bring_modifiers_back(events, gesture, still_held,
                                                                setting, monkeypatch):
    configure(setting)
    await play(gesture)
    bind_part = sent()
    assert len(transform._after_bind) == 1
    called = []
    monkeypatch.setattr(pointer_monitor, "_PASSIVE_WATCH_ENABLED", False)
    monkeypatch.setattr(pointer_monitor, "_listening", True)
    monkeypatch.setattr(pointer_monitor, "_resume_fn",
                        lambda: (called.append(True), transform._on_pointer_use()))
    pointer_monitor._on_readable(UngrabbedPointer(events))
    assert called == [True]
    await play(f"w0.3 -{still_held} w1.2")
    assert sent() == bind_part
    assert transform._after_bind == []
    assert transform._key_states == {}


# The held keys go up in the reverse of the order they went down. Under a
# suspend timeout of 0, Alt is on the output as the holder itself before the
# bind presses Ctrl, so Ctrl goes up first; with Alt suspended, the bind
# presses both in the output's order. Right Ctrl, which the output's Ctrl
# names, stays down for the key pressed after the bind while it is held.
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [
    ("+LEFT_ALT +RIGHT_CTRL +F2 -F2 +F2 -F2 -LEFT_ALT -RIGHT_CTRL +K -K",
        {"other": "+LEFT_CTRL +LEFT_ALT +F2 -F2 +F2 -F2 -LEFT_ALT -LEFT_CTRL +K -K",
         "toshy": "+LEFT_ALT +RIGHT_CTRL +LEFT_CTRL +F2 -F2 +F2 -F2 "
                  "-LEFT_CTRL -LEFT_ALT -RIGHT_CTRL +K -K"}),
    ("+LEFT_ALT +RIGHT_CTRL +F2 -F2 rLEFT_ALT w0.4 +F2 -F2 -LEFT_ALT +J -J -RIGHT_CTRL +K -K",
        {"other": "+LEFT_CTRL +LEFT_ALT +F2 -F2 +F2 -F2 -LEFT_ALT -LEFT_CTRL "
                  "+RIGHT_CTRL +J -J -RIGHT_CTRL +K -K",
         "toshy": "+LEFT_ALT +RIGHT_CTRL +LEFT_CTRL +F2 -F2 +F2 -F2 "
                  "-LEFT_CTRL -LEFT_ALT +J -J -RIGHT_CTRL +K -K"}),
], ids=["alt_holder_first", "alt_holder_repeats"])
async def test_held_keys_go_up_in_reverse_order(steps, expected, setting):
    configure(setting)
    await play(steps + " w1.2")
    assert sent() == pick(expected, setting)
    assert releases_of_keys_not_down() == []

# End of File #
