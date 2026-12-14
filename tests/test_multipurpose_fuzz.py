"""
Random key sequences through the keymapper with multipurpose keys, plain
modifiers, combos, a bind, a nested keymap, pointer use and wheel events,
under each timeout setting. Fixed seeds. Only invariants are checked: no
exception, and once every key is released and the timers have run, nothing
is held down on the output, no key state is left, no multipurpose key waits
and no suspend window is open.
"""
import asyncio
import random
import warnings

import pytest
from evdev.ecodes import EV_KEY, EV_REL, REL_WHEEL
from evdev.events import InputEvent
from lib.api import _kb
from lib.uinput_stub import UInputStub

from xwaykeyz import output, pointer_monitor, transform
from xwaykeyz.config_api import (
    C, bind, keymap, modmap, multipurpose_modmap, reset_configuration, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, on_event, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
SEEDS_PER_SETTING = 200

KEYS = [Key.ENTER, Key.CAPSLOCK, Key.LEFT_META, Key.F, Key.LEFT_SHIFT, Key.RIGHT_ALT,
        Key.LEFT_CTRL, Key.RIGHT_CTRL, Key.A, Key.J, Key.TAB, Key.LEFT_BRACE, Key.BTN_LEFT]
COMBOS = {
    C("RC-a"):              C("Home"),
    C("RC-Tab"):            [bind, C("Alt-Tab")],
    C("RC-Left_Brace"):     C("Alt-Left"),
    C("Shift-Enter"):       C("F5"),
    C("C-j"):               {C("A"): C("F7"), C("Esc"): C("F8")},
    C("Esc"):               [C("F2"), C("F3")],
    C("RC-Shift-j"):        C("End"),
    C("LC-f13"):            C("F9"),
}


def make_sequence(seed):
    """Steps: ('+'|'-'|'r', key), ('w', seconds), ('W', None) a wheel event,
    ('P', None) pointer use. Every key pressed is released at the end."""
    rng = random.Random(seed)
    down = []
    events = []
    for _ in range(rng.randint(3, 12)):
        roll = rng.random()
        if roll < 0.45 or not down:
            choices = [k for k in KEYS if k not in down]
            key = rng.choice(choices)
            down.append(key)
            events.append(('+', key))
        elif roll < 0.75:
            key = rng.choice(down)
            down.remove(key)
            events.append(('-', key))
        elif roll < 0.82:
            events.append(('r', rng.choice(down)))
        elif roll < 0.86:
            events.append(('W', None))
        elif roll < 0.90:
            events.append(('P', None))
        else:
            events.append(('w', rng.choice([0.05, 0.3, 1.1, 0.02])))
    rng.shuffle(down)
    for key in down:
        events.append(('-', key))
    events.append(('w', 2.5))
    return events


async def play(events):
    errors = []
    for kind, key in events:
        try:
            if kind == 'w':
                await asyncio.sleep(key)
                continue
            if kind == 'W':
                on_event(InputEvent(0, 0, EV_REL, REL_WHEEL, 1), _kb)
            elif kind == 'P':
                if pointer_monitor._window_active:
                    pointer_monitor._resume_fn()
            else:
                on_event(InputEvent(0, 0, EV_KEY, key, {'+': 1, '-': 0, 'r': 2}[kind]), _kb)
        except Exception as exc:
            errors.append(f"{kind}{key}: {exc!r}")
        await asyncio.sleep(0.01)
    return errors


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
async def test_random_sequences_leave_nothing_behind(setting, monkeypatch):
    # the output's throttle sleeps are wall-clock time and decide nothing here
    monkeypatch.setattr(output, "sleep_ms", lambda msec: None)
    failures = []
    for seed in range(SEEDS_PER_SETTING):
        out = UInputStub()
        setup_uinput(out)
        reset_configuration()
        reset_transform()
        multipurpose_modmap("default", {
            Key.ENTER:      [Key.ENTER, Key.RIGHT_CTRL],
            Key.CAPSLOCK:   [Key.ESC, Key.LEFT_CTRL],
            Key.LEFT_META:  [Key.LEFT_META, Key.RIGHT_CTRL],
            Key.F:          [Key.F, Key.F13],
        })
        modmap("default", {Key.RIGHT_ALT: Key.LEFT_SHIFT})
        timeouts(**SETTINGS[setting])
        keymap("default", dict(COMBOS))
        boot_config()
        events = make_sequence(seed)
        errors = await play(events)
        problems = []
        if errors:
            problems.append(f"errors {errors}")
        held = sorted(Key(code).name for code in out.held())
        if held:
            problems.append(f"held {held}")
        if transform._key_states:
            problems.append(f"key states {sorted(k.name for k in transform._key_states)}")
        if transform._pending_multi is not None:
            problems.append("a multipurpose key still waits")
        if transform.is_suspended():
            problems.append("a suspend window is open")
        if problems:
            steps = ' '.join(kind + (key.name if isinstance(key, Key) else '' if key is None else str(key))
                             for kind, key in events)
            failures.append(f"seed {seed}: {steps}: {'; '.join(problems)}")
    assert failures == []

# End of File #
