"""
A modifier's raw autorepeat goes out only while that modifier is on the
output. Outside any bind, main sent the repeats of a modifier a combo had
consumed (a held combo such as Cmd+Q => Alt+F4 or Cmd+Tab => Alt+Tab, with
the modifier held past the suspend timeout or resumed): the output then
counted it as pressed with nothing to lift it, so it stayed held after
every key was up, or the combo's teardown released a key that was not
down. Rows from a random comparison of main with and without the guard;
the guard changed nothing else in it.
"""
import asyncio
import warnings

import pytest
from evdev.ecodes import EV_KEY
from lib.api import press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz.config_api import C, keymap, multipurpose_modmap, reset_configuration, timeouts
from xwaykeyz.models.key import Key
from xwaykeyz.models.modifier import Modifier
from xwaykeyz.output import setup_uinput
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
    asyncio.set_event_loop(asyncio.new_event_loop())
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()


def configure(setting):
    timeouts(**SETTINGS[setting])
    multipurpose_modmap("default", {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]})
    keymap("default", {C("RC-Q"): C("Alt-F4"), C("RC-Tab"): C("Alt-Tab"), C("RC-A"): C("C-A")})
    boot_config()


async def play(steps):
    for step in steps.split():
        if step[0] == 'w':
            await asyncio.sleep(float(step[1:]))
            continue
        {'+': press, '-': release, 'r': repeat}[step[0]](Key[step[1:]])
        await asyncio.sleep(0.01)


def faults():
    down, found = set(), []
    for event_type, code, value in _out.queue:
        if event_type != EV_KEY:
            continue
        name = Key(code).name
        if value == 1:
            down.add(code)
        elif value == 0:
            if code not in down:
                found.append("release of " + name + " not down")
            down.discard(code)
        elif Modifier.is_key_modifier(Key(code)) and code not in down:
            found.append("repeat of " + name + " not down")
    return found


@pytest.mark.looptime
@pytest.mark.parametrize("steps, setting", [
    # Enter held as Right Ctrl repeats while Cmd+Q => Alt+F4 is held: main
    # left Right Ctrl held under suspend 0
    ("+ENTER rENTER w0.35 rENTER rENTER +Q rENTER -ENTER -Q", "toshy"),
    ("+ENTER rENTER w0.35 rENTER rENTER +Q rENTER -ENTER -Q", "default"),
    ("+ENTER rENTER w0.35 rENTER rENTER +Q rENTER -ENTER -Q", "irregular"),
    # Cmd held through Cmd+Tab => Alt+Tab, repeating past the suspend
    # timeout: main sent repeats of Right Ctrl, which was not down
    ("+RIGHT_CTRL +TAB rRIGHT_CTRL w0.35 w1.2 rRIGHT_CTRL rRIGHT_CTRL +A -A -TAB -RIGHT_CTRL",
        "default"),
    ("+RIGHT_CTRL +TAB rRIGHT_CTRL w0.35 w1.2 rRIGHT_CTRL rRIGHT_CTRL +A -A -TAB -RIGHT_CTRL",
        "irregular"),
], ids=["multipurpose_under_a_held_combo-toshy", "multipurpose_under_a_held_combo-default",
        "multipurpose_under_a_held_combo-irregular", "held_switch-default",
        "held_switch-irregular"])
async def test_repeats_of_a_modifier_off_the_output(steps, setting):
    configure(setting)
    await play(steps + " w1.5")
    assert faults() == []
    assert sorted(Key(code).name for code in _out.held()) == []

# End of File #
