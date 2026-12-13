"""
A bind (a keymap command with `bind`) keeps the output gesture's modifiers
held for as long as the input chord is held, so a task switcher stays open
between presses of Tab (the rule is in simple_sticky()'s docstring). The
rule under test here: a modifier bound away from the output produces no
output events of its own until the bind ends. Its repeats do not
go out; they used to put it on the output beside its bound key, where its
silent release left it held.

Holding is by identity: another key with a holding identity (a key
modmapped to it, or a multipurpose key held as it) holds the bind too, so its
press is held back like the holder's, and the bind lasts until the last key
with that identity is released.

Each row runs under three timeout settings, and every test checks that
nothing is left held on the output.
"""
import asyncio
import random
import warnings

import pytest
from lib.api import press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz import output, transform
from xwaykeyz.config_api import (
    C, bind, keymap, modmap, multipurpose_modmap, reset_configuration, timeouts)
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

# The switcher binds as Toshy writes them, and binds with more unpaired
# modifiers on one side than the other.
COMBOS = {
    C("RC-Tab"):                [bind, C("Alt-Tab")],
    C("Shift-RC-Tab"):          [bind, C("Shift-Alt-Tab")],
    C("Super-RC-Grave"):        [bind, C("Alt-Grave")],
    C("RC-Space"):              [bind, C("Super-Alt-L")],
    C("Shift-RC-Right_Brace"):  [bind, C("Alt-RShift-Tab")],
    C("Shift-RC-Left_Brace"):   [bind, C("C-Shift-Tab")],
    C("Shift-RC-Left"):         [bind, C("C-Tab")],
}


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


# (name, steps, expected output, bound output key that must stay down from
# its press to the end, or None)
ROWS = [
    # a bound modifier's own repeats stay off the output (its release is silent)
    ("bound_modifier_repeats", "+RIGHT_CTRL +TAB -TAB w1.2 rRIGHT_CTRL rRIGHT_CTRL +TAB -TAB w0.3 +TAB -TAB -RIGHT_CTRL",
        {"other": "+LEFT_ALT +TAB -TAB +TAB -TAB +TAB -TAB -LEFT_ALT",
         "toshy": "+RIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +TAB -TAB +TAB -TAB -LEFT_ALT"},
        "LEFT_ALT"),
    ("bound_multipurpose_hold_repeats", "+ENTER +TAB -TAB w0.5 rENTER rENTER +TAB -TAB -ENTER",
        "+LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT", "LEFT_ALT"),
    # a repeat before the bind goes out as a plain modifier's does
    ("multipurpose_hold_repeats_before_and_after_bind",
        "+ENTER w1.2 rENTER +TAB -TAB rENTER +TAB -TAB -ENTER",
        "+RIGHT_CTRL rRIGHT_CTRL -RIGHT_CTRL +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT", "LEFT_ALT"),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected, kept_down", [row[1:] for row in ROWS],
                         ids=[row[0] for row in ROWS])
async def test_bound_modifier(steps, expected, kept_down, setting):
    configure(setting, multi={Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]})
    await play(steps + " w1.2")
    out = sent()
    assert out == pick(expected, setting)
    if kept_down:
        # pressed once and released once, at the end
        assert out.count(f"+{kept_down}") == 1
        assert out.split()[-1] == f"-{kept_down}"
    assert transform._sticky == {}
    assert transform._key_states == {}
    assert not transform.is_suspended()


# Two physical keys with the identity of the key that holds a bind (Right
# Ctrl): Caps Lock modmapped to Right Ctrl, or Enter held as Right Ctrl, beside
# the real Right Ctrl. Holding is by identity: either key holds the bind, its
# press and repeats stay off the output, and the bind ends when the last of
# them is released. HOLDER and OTHER stand for the two keys, either way round.
SECOND_KEY_PAIRS = {
    "capslock":     ({Key.CAPSLOCK: Key.RIGHT_CTRL}, None,
                        {"CAPSLOCK": "+CAPSLOCK", "RIGHT_CTRL": "+RIGHT_CTRL"}),
    "enter_hold":   (None, {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]},
                        {"ENTER": "+ENTER w1.2", "RIGHT_CTRL": "+RIGHT_CTRL"}),
}

# (name, steps, the modifiers on the output at each key press). A tap of a
# key, a click or a different key between the steps shows what is held.
SECOND_KEY_ROWS = [
    ("holder_released_first",
        "+HOLDER +TAB -TAB +A -A +OTHER +S -S rOTHER rOTHER +BTN_LEFT -BTN_LEFT -HOLDER +K -K -OTHER +A -A",
        "Alt+TAB Alt+A Alt+S Alt+BTN_MOUSE Alt+K A"),
    ("other_released_first",
        "+HOLDER +TAB -TAB +A -A +OTHER rOTHER +S -S -OTHER +K -K +TAB -TAB w0.4 +A -A -HOLDER +S -S",
        "Alt+TAB Alt+A Alt+S Alt+K Alt+TAB Alt+A S"),
    ("other_pressed_again",
        "+HOLDER +TAB -TAB +OTHER +A -A -OTHER +S -S +OTHER rOTHER +BTN_LEFT -BTN_LEFT -HOLDER +K -K -OTHER",
        "Alt+TAB Alt+A Alt+S Alt+BTN_MOUSE Alt+K"),
    # the other key still holds the bind: the holder's second press is held
    # back, and the next Tab is the same bind
    ("holder_pressed_again_after_bind",
        "+HOLDER +TAB -TAB +OTHER -HOLDER +A -A +HOLDER rHOLDER +S -S +TAB -TAB +K -K -HOLDER +A -A -OTHER +S -S",
        "Alt+TAB Alt+A Alt+S Alt+TAB Alt+K Alt+A S"),
    ("holder_repeats_with_other_down",
        "+HOLDER +TAB -TAB rHOLDER +OTHER rHOLDER +A -A rOTHER rHOLDER -OTHER +S -S -HOLDER +K -K",
        "Alt+TAB Alt+A Alt+S K"),
    ("both_down_other_released_first",
        "+OTHER +HOLDER +TAB -TAB +A -A -OTHER +S -S rHOLDER +TAB -TAB -HOLDER +K -K",
        "Alt+TAB Alt+A Alt+S Alt+TAB K"),
    ("both_down_holder_released_first",
        "+OTHER +HOLDER +TAB -TAB +A -A -HOLDER +S -S rOTHER +BTN_LEFT -BTN_LEFT -OTHER +K -K",
        "Alt+TAB Alt+A Alt+S Alt+BTN_MOUSE K"),
    ("shift_turns_with_other_down",
        "+HOLDER +TAB -TAB +OTHER +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +A -A -HOLDER +S -S -OTHER",
        "Alt+TAB Alt-Shift+TAB Alt+A Alt+S"),
]
SHORT_NAMES = {"LEFT_ALT": "Alt", "RIGHT_CTRL": "RC", "LEFT_CTRL": "LC", "LEFT_SHIFT": "Shift",
               "LEFT_META": "Super"}


def modifiers_at_each_press():
    """ The output modifiers held at each press of another key; a release of
    a key the output does not hold is listed as a problem. """
    held, presses, problems = set(), [], []
    for action, key in _out.keys():
        name = key.name
        if name in SHORT_NAMES:
            if action == 1:
                held.add(SHORT_NAMES[name])
            elif action == 0:
                if SHORT_NAMES[name] not in held:
                    problems.append(f"release of {name} not held")
                held.discard(SHORT_NAMES[name])
        elif action == 1:
            presses.append("-".join(sorted(held)) + "+" + name if held else name)
    return " ".join(presses), problems


def second_key_cases():
    for pair, (_, _, downs) in SECOND_KEY_PAIRS.items():
        first, second = list(downs)
        for holder, other in ((first, second), (second, first)):
            for name, steps, expected in SECOND_KEY_ROWS:
                yield pytest.param(pair, holder, other, steps, expected,
                                    id=f"{pair}-{holder.lower()}-holds-{name}")


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("pair, holder, other, steps, expected", list(second_key_cases()))
async def test_second_key_with_holder_identity(pair, holder, other, steps, expected, setting):
    key_modmap, multi, downs = SECOND_KEY_PAIRS[pair]
    if key_modmap:
        modmap("default", key_modmap)
    configure(setting, multi=multi)
    played = []
    for step in steps.split():
        for role, key in (("HOLDER", holder), ("OTHER", other)):
            if step == f"+{role}":
                step = downs[key]
            elif step[1:] == role:
                step = step[0] + key
        played.append(step)
    await play(" ".join(played) + " w1.2")
    presses, problems = modifiers_at_each_press()
    assert presses == expected
    assert problems == []
    assert transform._sticky == {}
    assert transform._key_states == {}
    assert transform._after_bind == []


# The review's two sequences: the second key with the holder's identity keeps
# the bind after the first is released, and nothing is left held or released
# twice.
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("key_modmap, multi, steps, expected", [
    ({Key.CAPSLOCK: Key.RIGHT_CTRL}, None,
        "+CAPSLOCK +TAB -TAB +RIGHT_CTRL -CAPSLOCK +A -A -RIGHT_CTRL", "Alt+TAB Alt+A"),
    (None, {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]},
        "+RIGHT_CTRL +TAB -TAB +ENTER w1.2 -RIGHT_CTRL +BTN_LEFT -BTN_LEFT -ENTER",
        "Alt+TAB Alt+BTN_MOUSE"),
], ids=["capslock_as_right_ctrl_then_right_ctrl", "right_ctrl_then_enter_held_for_click"])
async def test_second_key_keeps_the_bind(key_modmap, multi, steps, expected, setting):
    if key_modmap:
        modmap("default", key_modmap)
    configure(setting, multi=multi)
    await play(steps + " w1.2")
    presses, problems = modifiers_at_each_press()
    assert presses == expected
    assert problems == []


# Two keys with the identity of a modifier that is not a holder (Caps Lock
# modmapped to Super beside Super), both still down when the bind ends: they
# stay off the output until a key needs them, which puts Super back once.
# Their releases are handled as main handles two keys of one identity outside
# a bind.
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [
    ("+LEFT_META +CAPSLOCK +RIGHT_CTRL +GRAVE -GRAVE -RIGHT_CTRL +A -A -LEFT_META -CAPSLOCK +K -K",
        "Alt+GRAVE Super+A K"),
    ("+CAPSLOCK +RIGHT_CTRL +LEFT_META +GRAVE -GRAVE -RIGHT_CTRL +A -A -CAPSLOCK +S -S -LEFT_META +K -K",
        "Alt+GRAVE Super+A S K"),
], ids=["super_then_capslock", "capslock_then_super"])
async def test_two_keys_after_bind_come_back_once(steps, expected, setting):
    modmap("default", {Key.CAPSLOCK: Key.LEFT_META})
    configure(setting)
    await play(steps + " w1.2")
    presses, _ = modifiers_at_each_press()
    assert presses == expected
    # between the bind's last key and the key that needs Super
    restored = sent().split("+GRAVE -GRAVE")[-1].split("+A")[0]
    assert restored.count("+LEFT_META") == 1
    assert transform._after_bind == []
    assert transform._key_states == {}


# Random sequences of modifiers (with repeats), switcher keys and waits, with
# the binds above and Enter as a multipurpose Enter or Right Ctrl. Only
# invariants: once all is released and the timers have run, nothing is held
# on the output, no bind, no key state, no waiting key, no suspend window.
FUZZ_KEYS = [Key.RIGHT_CTRL, Key.LEFT_SHIFT, Key.LEFT_META, Key.ENTER, Key.TAB, Key.GRAVE,
             Key.SPACE, Key.RIGHT_BRACE, Key.LEFT_BRACE, Key.LEFT, Key.A]
FUZZ_MODIFIERS = [Key.RIGHT_CTRL, Key.LEFT_SHIFT, Key.LEFT_META, Key.ENTER]
SEEDS_PER_SETTING = 250


def fuzz_sequence(seed):
    rng = random.Random(seed)
    down, steps = [], []
    for _ in range(rng.randint(3, 14)):
        roll = rng.random()
        if roll < 0.42 or not down:
            key = rng.choice([k for k in FUZZ_KEYS if k not in down])
            down.append(key)
            steps.append(f"+{key.name}")
        elif roll < 0.72:
            key = rng.choice(down)
            down.remove(key)
            steps.append(f"-{key.name}")
        elif roll < 0.88:
            held_modifiers = [k for k in down if k in FUZZ_MODIFIERS] or down
            steps.append(f"r{rng.choice(held_modifiers).name}")
        else:
            steps.append(f"w{rng.choice([0.05, 0.4, 1.2, 0.02])}")
    rng.shuffle(down)
    steps += [f"-{key.name}" for key in down]
    return ' '.join(steps)


@pytest.mark.looptime
@each_setting
async def test_random_bind_sequences_leave_nothing_behind(setting, monkeypatch):
    # the output's throttle sleeps are wall-clock time and decide nothing here
    monkeypatch.setattr(output, "sleep_ms", lambda msec: None)
    global _out
    failures = []
    for seed in range(SEEDS_PER_SETTING):
        _out = UInputStub()
        setup_uinput(_out)
        reset_configuration()
        reset_transform()
        configure(setting, multi={Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]})
        steps = fuzz_sequence(seed)
        try:
            await play(steps + " w2.5")
        except Exception as exc:
            failures.append(f"seed {seed}: {steps}: {exc!r}")
            continue
        problems = []
        held = sorted(Key(code).name for code in _out.held())
        if held:
            problems.append(f"held {held}")
        if transform._sticky:
            problems.append(f"bind {transform._sticky}")
        if transform._bind_out or transform._after_bind:
            problems.append(f"bind keys {transform._bind_out}, waiting {len(transform._after_bind)}")
        if transform._key_states:
            problems.append(f"key states {sorted(k.name for k in transform._key_states)}")
        if transform._pending_multi is not None or transform.is_suspended():
            problems.append("waiting key or suspend window")
        if problems:
            failures.append(f"seed {seed}: {steps}: {'; '.join(problems)}")
    assert failures == []

# End of File #
