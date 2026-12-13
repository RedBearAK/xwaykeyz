"""
Leftover holders: the holders of a bind that no held output modifier stands
for (Opt in Cmd+Opt+Right => Ctrl+Page_Down). One goes down on the output as
itself before a key, a button or a wheel notch that is not the bind's own,
and stays down until a mapped combo (the bind's own press is one) lifts it,
its physical key is released, or the bind ends, where it carries on as the
modifier physically held that it is. Wheel events count only when the
virtual device carries their code: a partial notch (only the
high-resolution code) needs nothing.

Rows compare binds held by Fn, a Hyper key (setup_hyper) and a modifier from
add_modifier with main; each row's comment gives main's non-modifier key
presses, with the modifiers held for each, where they differ. Then the
leftover holder's release, foreign keys that are modmapped or a
multipurpose tap, a fuzz test over kernel-shaped wheel frames, and a bind
whose engagement fails part way.
"""
import asyncio
import itertools
import random
import warnings

import pytest
from evdev.ecodes import EV_KEY, EV_REL
from lib.api import press, release, repeat
from lib.uinput_stub import UInputStub
from lib.wheel_frames import scroll, scroll_partial

from xwaykeyz import transform
from xwaykeyz.config_api import (C, add_modifier, bind, keymap, modmap, multipurpose_modmap,
                                 reset_configuration, setup_hyper, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.models.modifier import Modifier
from xwaykeyz.output import output_carries, setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
each_setting = pytest.mark.parametrize("setting", list(SETTINGS))
MODIFIER_WORDS = {"LSHIFT", "RSHIFT", "LCTRL", "RCTRL", "LALT", "RALT", "LMETA", "RMETA",
                  "KEY_FN", "V_HYPER", "F24"}


def drop_modifier(name):
    """Forget a modifier made by setup_hyper or add_modifier, which a new
    configuration does not."""
    mod = Modifier._MODIFIERS.pop(name, None)
    if mod is None:
        return
    for key in mod.keys:
        Modifier._BY_KEY.pop(key, None)
        Modifier._KEY_TO_NAME.pop(key, None)
    if hasattr(Modifier, name):
        delattr(Modifier, name)


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    global _out
    asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setattr(Modifier, "_IDS", itertools.count(1000))
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()
    drop_modifier("HYPER")
    drop_modifier("LAYER")
    yield
    drop_modifier("HYPER")
    drop_modifier("LAYER")
    held = sorted(Key(code).name for code in _out.held())
    assert held == [], f"left held down on the output: {held}"


def configure(setting, mapping, setup=None, modmaps=None, multipurpose=None):
    """mapping: {input: output}, an output starting with '=' a plain combo,
    anything else a bind. setup: "hyper" (Caps Lock as Hyper) or "layer"
    (F24 as a modifier from add_modifier)."""
    timeouts(**SETTINGS[setting])
    if setup == "hyper":
        setup_hyper(Key.CAPSLOCK)
    elif setup == "layer":
        add_modifier("LAYER", aliases=["Layer"], key=Key.F24)
    if modmaps:
        modmap("default", modmaps)
    if multipurpose:
        multipurpose_modmap("default", multipurpose)
    keymap("default", {C(source): (C(target[1:]) if target[0] == '=' else [bind, C(target)])
                       for source, target in mapping.items()})
    boot_config()


async def play(steps):
    for step in steps.split():
        if step == "WHEEL":
            scroll(1)
        elif step == "WHEELS":
            scroll(3)
        elif step == "HWHEEL":
            scroll(-1, horizontal=True)
        elif step == "PARTIAL":
            scroll_partial(60)
        elif step[0] == 'w':
            await asyncio.sleep(float(step[1:]))
            continue
        else:
            {'+': press, '-': release, 'r': repeat}[step[0]](Key[step[1:]])
        await asyncio.sleep(0.01)


def words():
    found = []
    for event_type, code, value in _out.queue:
        if event_type == EV_KEY:
            name = Key(code).name.replace("LEFT_", "L").replace("RIGHT_", "R")
            found.append({0: '-', 1: '+', 2: 'r'}[value] + name)
        elif event_type == EV_REL and output_carries(event_type, code):
            found.append("~wheel")
    return found


def sent():
    return ' '.join(words())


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


def nothing_carried_pairs(found, names):
    """Press and release pairs of these modifiers with no key, button or
    carried wheel event between them."""
    pairs = []
    for i, word in enumerate(found):
        if word[0] != '+' or word[1:] not in names:
            continue
        for later in found[i + 1:]:
            if later == '-' + word[1:]:
                pairs.append(word)
                break
            if later == "~wheel" or (later[0] == '+' and later[1:] not in MODIFIER_WORDS):
                break
    return pairs


# ─── Binds held by Fn, Hyper or a modifier from add_modifier ─────────────────

# Each kind alone (no leftover: as on main), and with Cmd beside it, in both
# press orders. Output modifiers stand in for Ctrl, Super, Alt, Shift holders
# first, so the other kind is the leftover holder: main sent the
# second-pressed holder instead and left releases of keys not down.
CUSTOM_ROWS = [
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | T', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +T -T +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('Fn-Tab => Alt-Tab | KEY_FN first | Q', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +Q -Q +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | DOWN', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +DOWN -DOWN +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +DOWN -DOWN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +DOWN -DOWN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | ESC', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +ESC -ESC +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | ENTER', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +ENTER -ENTER +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | BTN_LEFT', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | WHEEL', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB WHEEL +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Tab => Alt-Tab | KEY_FN first | PARTIAL', None,
        {'Fn-Tab': 'Alt-Tab', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +TAB -TAB PARTIAL +TAB -TAB -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | T', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +T -T +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +T -T +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +T -T +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | Q', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | DOWN', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +DOWN -DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +DOWN -DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | ESC', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +ESC -ESC +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +ESC -ESC +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | ENTER', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +ENTER -ENTER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +ENTER -ENTER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | BTN_LEFT', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | WHEEL', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Fn-Right => C-Page_Down | KEY_FN first | PARTIAL', None,
        {'Fn-Right': 'C-Page_Down', 'Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -KEY_FN +J -J',
        {"toshy": '+KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:T LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:T LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | T', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +T -T +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN +T -T -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +T -T -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LSHIFT+RCTRL:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | Q', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +Q -Q +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | DOWN', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +DOWN -DOWN +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN +DOWN -DOWN -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +DOWN -DOWN -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | ESC', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +ESC -ESC +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN +ESC -ESC -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +ESC -ESC -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | ENTER', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +ENTER -ENTER +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN +ENTER -ENTER -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +ENTER -ENTER -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | BTN_LEFT', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | WHEEL', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB WHEEL +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +KEY_FN ~wheel -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN ~wheel -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | KEY_FN first | PARTIAL', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +TAB -TAB PARTIAL +TAB -TAB -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN -RCTRL +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | T', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +T -T +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN +T -T -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +T -T -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | Q', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +Q -Q +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | DOWN', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +DOWN -DOWN +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN +DOWN -DOWN -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +DOWN -DOWN -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | ESC', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +ESC -ESC +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN +ESC -ESC -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +ESC -ESC -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | ENTER', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +ENTER -ENTER +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN +ENTER -ENTER -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +ENTER -ENTER -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | BTN_LEFT', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | WHEEL', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB WHEEL +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +KEY_FN ~wheel -KEY_FN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +KEY_FN ~wheel -KEY_FN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Tab => Alt-Tab | RIGHT_CTRL first | PARTIAL', None,
        {'RC-Fn-Tab': 'Alt-Tab', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +TAB -TAB PARTIAL +TAB -TAB -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -RCTRL -KEY_FN +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | T', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +T -T +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +T -T -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +T -T -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | Q', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | DOWN', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +DOWN -DOWN -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +DOWN -DOWN -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | ESC', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ESC -ESC -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ESC -ESC -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | ENTER', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ENTER -ENTER -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ENTER -ENTER -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | BTN_LEFT', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | WHEEL', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN ~wheel -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN ~wheel -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Fn-Right => C-Page_Down | KEY_FN first | PARTIAL', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+KEY_FN +RIGHT_CTRL +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -RIGHT_CTRL -KEY_FN +J -J',
        {"toshy": '+KEY_FN +RCTRL -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | T', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +T -T +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +T -T -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +T -T -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | Q', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | DOWN', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +DOWN -DOWN -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +DOWN -DOWN -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | ESC', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ESC -ESC -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ESC -ESC -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | ENTER', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ENTER -ENTER -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +ENTER -ENTER -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | BTN_LEFT', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN +BTN_MOUSE -BTN_MOUSE -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | WHEEL', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN ~wheel -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +KEY_FN ~wheel -KEY_FN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Fn-Right => C-Page_Down | RIGHT_CTRL first | PARTIAL', None,
        {'RC-Fn-Right': 'C-Page_Down', 'RC-Fn-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +KEY_FN +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -KEY_FN -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +KEY_FN -KEY_FN +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | T', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +T -T +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +T -T -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +T -T -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | Q', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +Q -Q +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | DOWN', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +DOWN -DOWN +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +DOWN -DOWN -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +DOWN -DOWN -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | ESC', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +ESC -ESC +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +ESC -ESC -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +ESC -ESC -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | ENTER', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +ENTER -ENTER +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +ENTER -ENTER -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +LSHIFT +LCTRL +LMETA +ENTER -ENTER -LMETA -LCTRL -LSHIFT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | BTN_LEFT', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | WHEEL', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB WHEEL +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Tab => Alt-Tab | CAPSLOCK first | PARTIAL', 'hyper',
        {'Hyper-Tab': 'Alt-Tab', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +TAB -TAB PARTIAL +TAB -TAB -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | T', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +T -T +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +T -T -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +T -T -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | Q', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | DOWN', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +DOWN -DOWN -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +DOWN -DOWN -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | ESC', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +ESC -ESC -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +ESC -ESC -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | ENTER', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +ENTER -ENTER -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +LALT +LMETA +ENTER -ENTER -LMETA -LALT -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | BTN_LEFT', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | WHEEL', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Hyper-Right => C-Page_Down | CAPSLOCK first | PARTIAL', 'hyper',
        {'Hyper-Right': 'C-Page_Down', 'Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:T LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:T LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | T', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +T -T +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER +T -T -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +T -T -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LSHIFT+RCTRL:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | Q', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +Q -Q +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | DOWN', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +DOWN -DOWN +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER +DOWN -DOWN -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +DOWN -DOWN -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | ESC', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +ESC -ESC +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER +ESC -ESC -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +ESC -ESC -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | ENTER', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +ENTER -ENTER +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER +ENTER -ENTER -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +ENTER -ENTER -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | BTN_LEFT', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | WHEEL', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB WHEEL +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +V_HYPER ~wheel -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER ~wheel -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | CAPSLOCK first | PARTIAL', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +TAB -TAB PARTIAL +TAB -TAB -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER -RCTRL +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | T', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +T -T +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER +T -T -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +T -T -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | Q', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +Q -Q +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | DOWN', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +DOWN -DOWN +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER +DOWN -DOWN -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +DOWN -DOWN -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | ESC', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +ESC -ESC +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER +ESC -ESC -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +ESC -ESC -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | ENTER', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +ENTER -ENTER +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER +ENTER -ENTER -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +ENTER -ENTER -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | BTN_LEFT', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | WHEEL', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB WHEEL +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +V_HYPER ~wheel -V_HYPER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +V_HYPER ~wheel -V_HYPER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Tab => Alt-Tab | RIGHT_CTRL first | PARTIAL', 'hyper',
        {'RC-Hyper-Tab': 'Alt-Tab', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +TAB -TAB PARTIAL +TAB -TAB -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -RCTRL -V_HYPER +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | T', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +T -T +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +T -T -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +T -T -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | Q', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | DOWN', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +DOWN -DOWN -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +DOWN -DOWN -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | ESC', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ESC -ESC -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ESC -ESC -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | ENTER', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ENTER -ENTER -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ENTER -ENTER -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | BTN_LEFT', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | WHEEL', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER ~wheel -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER ~wheel -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Hyper-Right => C-Page_Down | CAPSLOCK first | PARTIAL', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+CAPSLOCK +RIGHT_CTRL +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -RIGHT_CTRL -CAPSLOCK +J -J',
        {"toshy": '+V_HYPER +RCTRL -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | T', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +T -T +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +T -T -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +T -T -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | Q', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | DOWN', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +DOWN -DOWN -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +DOWN -DOWN -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | ESC', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ESC -ESC -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ESC -ESC -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | ENTER', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ENTER -ENTER -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +ENTER -ENTER -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | BTN_LEFT', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER +BTN_MOUSE -BTN_MOUSE -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | WHEEL', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER ~wheel -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +V_HYPER ~wheel -V_HYPER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Hyper-Right => C-Page_Down | RIGHT_CTRL first | PARTIAL', 'hyper',
        {'RC-Hyper-Right': 'C-Page_Down', 'RC-Hyper-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +CAPSLOCK +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -CAPSLOCK -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +V_HYPER -V_HYPER +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | T', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +T -T +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +T -T +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('Layer-Tab => Alt-Tab | F24 first | Q', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +Q -Q +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | DOWN', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +DOWN -DOWN +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +DOWN -DOWN +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +DOWN -DOWN +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | ESC', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +ESC -ESC +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ESC -ESC +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | ENTER', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +ENTER -ENTER +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +ENTER -ENTER +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | BTN_LEFT', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +BTN_MOUSE -BTN_MOUSE +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | WHEEL', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB WHEEL +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB ~wheel +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Tab => Alt-Tab | F24 first | PARTIAL', 'layer',
        {'Layer-Tab': 'Alt-Tab', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +TAB -TAB PARTIAL +TAB -TAB -F24 +J -J',
        {"toshy": '+F24 -F24 +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | T', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +T -T +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +T -T +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +T -T +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | Q', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | DOWN', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +DOWN -DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +DOWN -DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | ESC', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +ESC -ESC +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +ESC -ESC +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | ENTER', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +ENTER -ENTER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +ENTER -ENTER +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | BTN_LEFT', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +BTN_MOUSE -BTN_MOUSE +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | WHEEL', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN ~wheel +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('Layer-Right => C-Page_Down | F24 first | PARTIAL', 'layer',
        {'Layer-Right': 'C-Page_Down', 'Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -F24 +J -J',
        {"toshy": '+F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:T LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:T LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | T', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +T -T +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 +T -T -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +T -T -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LSHIFT+RCTRL:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Layer-Tab => Alt-Tab | F24 first | Q', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +Q -Q +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:DOWN LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | DOWN', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +DOWN -DOWN +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 +DOWN -DOWN -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +DOWN -DOWN -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ESC LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | ESC', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +ESC -ESC +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 +ESC -ESC -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +ESC -ESC -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:ENTER LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | ENTER', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +ENTER -ENTER +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 +ENTER -ENTER -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +ENTER -ENTER -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:BTN_MOUSE LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | BTN_LEFT', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 +BTN_MOUSE -BTN_MOUSE -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +BTN_MOUSE -BTN_MOUSE -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J; default: main LALT:TAB LALT+RCTRL:wheel LALT:TAB :J
    ('RC-Layer-Tab => Alt-Tab | F24 first | WHEEL', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB WHEEL +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +F24 ~wheel -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 ~wheel -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | F24 first | PARTIAL', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +TAB -TAB PARTIAL +TAB -TAB -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 -RCTRL +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | T', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +T -T +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 +T -T -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +T -T -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT); default: main LALT:TAB LCTRL+LSHIFT:Q LALT:TAB :J (releases of keys not down: LEFT_ALT)
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | Q', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +Q -Q +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB -LALT +LCTRL +LSHIFT +Q -Q -LSHIFT -LCTRL +LALT +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | DOWN', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +DOWN -DOWN +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 +DOWN -DOWN -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +DOWN -DOWN -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | ESC', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +ESC -ESC +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 +ESC -ESC -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +ESC -ESC -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | ENTER', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +ENTER -ENTER +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 +ENTER -ENTER -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +ENTER -ENTER -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | BTN_LEFT', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB +BTN_LEFT -BTN_LEFT +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 +BTN_MOUSE -BTN_MOUSE -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 +BTN_MOUSE -BTN_MOUSE -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | WHEEL', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB WHEEL +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +F24 ~wheel -F24 +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +F24 ~wheel -F24 +TAB -TAB -LALT +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Tab => Alt-Tab | RIGHT_CTRL first | PARTIAL', 'layer',
        {'RC-Layer-Tab': 'Alt-Tab', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +TAB -TAB PARTIAL +TAB -TAB -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -RCTRL -F24 +LALT +TAB -TAB +TAB -TAB -LALT +J -J',
         "default": '+LALT +TAB -TAB +TAB -TAB -LALT +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:T LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | T', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +T -T +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +T -T -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +T -T -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | F24 first | Q', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | DOWN', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +DOWN -DOWN -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +DOWN -DOWN -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ESC LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | ESC', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ESC -ESC -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ESC -ESC -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:ENTER LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | ENTER', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ENTER -ENTER -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ENTER -ENTER -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:BTN_MOUSE LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | BTN_LEFT', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +BTN_MOUSE -BTN_MOUSE -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +BTN_MOUSE -BTN_MOUSE -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: main LCTRL+RCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:wheel LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | WHEEL', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 ~wheel -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 ~wheel -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: main LCTRL:PAGE_DOWN LCTRL+RCTRL:PAGE_DOWN :J
    ('RC-Layer-Right => C-Page_Down | F24 first | PARTIAL', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+F24 +RIGHT_CTRL +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -RIGHT_CTRL -F24 +J -J',
        {"toshy": '+F24 +RCTRL -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | T', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +T -T +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +T -T -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +T -T -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | Q', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +LSHIFT +Q -Q -LSHIFT +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | DOWN', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +DOWN -DOWN +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +DOWN -DOWN -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +DOWN -DOWN -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | ESC', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +ESC -ESC +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ESC -ESC -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ESC -ESC -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | ENTER', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +ENTER -ENTER +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ENTER -ENTER -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +ENTER -ENTER -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | BTN_LEFT', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT +BTN_LEFT -BTN_LEFT +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +BTN_MOUSE -BTN_MOUSE -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 +BTN_MOUSE -BTN_MOUSE -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | WHEEL', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT WHEEL +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +F24 ~wheel -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +F24 ~wheel -F24 +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
    # toshy: keys as on main; default: keys as on main
    ('RC-Layer-Right => C-Page_Down | RIGHT_CTRL first | PARTIAL', 'layer',
        {'RC-Layer-Right': 'C-Page_Down', 'RC-Layer-Q': '=C-Shift-Q'},
        '+RIGHT_CTRL +F24 +RIGHT -RIGHT PARTIAL +RIGHT -RIGHT -F24 -RIGHT_CTRL +J -J',
        {"toshy": '+RCTRL +F24 -F24 +LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL -RCTRL +J -J',
         "default": '+LCTRL +PAGE_DOWN -PAGE_DOWN +PAGE_DOWN -PAGE_DOWN -LCTRL +J -J'}),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("setup, mapping, steps, expected", [row[1:] for row in CUSTOM_ROWS],
                         ids=[row[0] for row in CUSTOM_ROWS])
async def test_custom_modifier_holders(setup, mapping, steps, expected, setting):
    configure(setting, mapping, setup)
    await play(steps + " w1.5")
    assert sent() == expected.get(setting, expected["default"])
    assert releases_of_keys_not_down() == []
    assert transform._sticky == {}


# ─── The leftover holder's own release ────────────────────────────────────────

THUNDERBIRD = {"RC-Alt-Right": "C-Page_Down", "RC-Alt-Q": "=C-Shift-Q"}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, alt_releases", [
    # down on the output for T, released during the bind: one release
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +T -T -LEFT_ALT +RIGHT -RIGHT -RIGHT_CTRL", 1),
    # down for a wheel notch, released after the bind ended: one release
    ("+LEFT_ALT +RIGHT_CTRL +RIGHT -RIGHT WHEEL -RIGHT_CTRL +K -K -LEFT_ALT", 1),
    # lifted again by the bind's own press (that is the one release), then
    # released: nothing more
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +T -T +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL", 1),
    # never down (only a partial notch): none
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT PARTIAL -LEFT_ALT -RIGHT_CTRL", 0),
    # two physical keys as Opt, down for T: one release, at the second's
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT_ALT +RIGHT -RIGHT +T -T -LEFT_ALT +K -K -RIGHT_ALT "
     "-RIGHT_CTRL", 1),
], ids=["during_the_bind", "after_the_bind", "lifted_first", "never_down", "two_keys"])
async def test_leftover_holder_release(steps, alt_releases, setting):
    configure(setting, THUNDERBIRD, modmaps={Key.RIGHT_ALT: Key.LEFT_ALT})
    await play(steps + " w1.5")
    found = words()
    # from the bind's first press on (under suspend 0 Opt reaches the
    # output before the bind starts and lifts it)
    found = found[found.index("+PAGE_DOWN"):]
    assert found.count("-LALT") == alt_releases, sent()
    assert releases_of_keys_not_down() == []
    assert nothing_carried_pairs(found, {"LALT"}) == []


# ─── Foreign keys that are not themselves on the input ────────────────────────

# A modmapped key and a multipurpose tap (Caps Lock as Escape) as the key
# inside Cmd+Opt+Right: Opt goes down before it and nothing stays down.
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, key_out", [
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +Q -Q +RIGHT -RIGHT -LEFT_ALT -RIGHT_CTRL", "+W"),
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +CAPSLOCK -CAPSLOCK +RIGHT -RIGHT -LEFT_ALT "
     "-RIGHT_CTRL", "+ESC"),
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +Q +CAPSLOCK -Q -CAPSLOCK -LEFT_ALT -RIGHT_CTRL",
     "+W"),
], ids=["modmapped", "multipurpose_tap", "both_overlapping"])
async def test_foreign_key_with_another_identity(steps, key_out, setting):
    configure(setting, {"RC-Alt-Right": "C-Page_Down"}, modmaps={Key.Q: Key.W},
              multipurpose={Key.CAPSLOCK: [Key.ESC, Key.LEFT_CTRL]})
    await play(steps + " w1.5")
    found = words()
    at = found.index(key_out)
    held = set()
    for word in found[:at]:
        if word[1:] in MODIFIER_WORDS:
            (held.add if word[0] == '+' else held.discard)(word[1:])
    assert "LALT" in held, sent()
    assert releases_of_keys_not_down() == []
    assert transform._sticky == {}


# escape_next_combo during Cmd+Opt+Right sends the physical combo: Opt goes
# with the escaped key
@pytest.mark.looptime
@each_setting
async def test_escape_next_combo_carries_the_leftover(setting):
    from xwaykeyz.config_api import escape_next_combo
    timeouts(**SETTINGS[setting])
    keymap("default", {C("RC-Alt-Right"): [bind, C("C-Page_Down")],
                       C("RC-Alt-Slash"): escape_next_combo})
    boot_config()
    await play("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +SLASH -SLASH +K -K -LEFT_ALT -RIGHT_CTRL w1.5")
    found = words()
    at = found.index("+K")
    held = set()
    for word in found[:at]:
        if word[1:] in MODIFIER_WORDS:
            (held.add if word[0] == '+' else held.discard)(word[1:])
    assert "LALT" in held, sent()
    assert releases_of_keys_not_down() == []


# Two holders of one kind where one is the output's own key (LC-RC-Tab =>
# RC-F5): that holder is never the leftover, so the bind's own press does
# not lift the held output Ctrl between presses (Shift, the direction, goes
# down and up with each press; a holder the output does not carry leaves)
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("order", ["LEFT_CTRL RIGHT_CTRL", "RIGHT_CTRL LEFT_CTRL"])
@pytest.mark.parametrize("output", ["RC-F5", "RC-Shift-F5", "C-F5"])
async def test_holder_that_is_the_output_key_is_not_left_over(setting, order, output):
    timeouts(**SETTINGS[setting])
    keymap("default", {C("LC-RC-Tab"): [bind, C(output)]})
    boot_config()
    first, second = order.split()
    await play(f"+{first} +{second} +TAB -TAB +TAB -TAB +TAB -TAB +J -J -{second} -{first} w1.5")
    found = words()
    presses = [i for i, word in enumerate(found) if word == "+F5"]
    assert len(presses) == 3, sent()
    between = found[presses[0]:presses[-1]]
    held = "-LCTRL" if output == "C-F5" else "-RCTRL"
    assert held not in between, sent()
    assert releases_of_keys_not_down() == []


# escape_next_key's trigger combo held inside Cmd+Opt+Right (Cmd+Opt+\\):
# its modifiers stay stripped from the escaped key, the leftover Opt too
@pytest.mark.looptime
@each_setting
async def test_escape_next_key_leaves_the_spent_leftover_off(setting):
    from xwaykeyz.config_api import escape_next_key
    timeouts(**SETTINGS[setting])
    keymap("default", {C("RC-Alt-Right"): [bind, C("C-Page_Down")],
                       C("RC-Alt-Backslash"): escape_next_key})
    boot_config()
    await play("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT +BACKSLASH -BACKSLASH +K -K -LEFT_ALT "
               "-RIGHT_CTRL w1.5")
    found = words()
    at = found.index("+K")
    held = set()
    for word in found[:at]:
        if word[1:] in MODIFIER_WORDS:
            (held.add if word[0] == '+' else held.discard)(word[1:])
    assert "LALT" not in held, sent()
    assert releases_of_keys_not_down() == []


# ─── Wheel frames ─────────────────────────────────────────────────────────────

@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("pointer", ["WHEELS", "PARTIAL WHEEL", "HWHEEL PARTIAL WHEEL"])
async def test_notches_in_a_row_press_the_leftover_once(pointer, setting):
    configure(setting, THUNDERBIRD)
    await play(f"+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT {pointer} +RIGHT -RIGHT -LEFT_ALT "
               "-RIGHT_CTRL w1.5")
    found = words()
    first, last = found.index("~wheel"), len(found) - 1 - found[::-1].index("~wheel")
    between = found[found.index("-PAGE_DOWN"):first]
    assert between.count("+LALT") == 1, sent()
    assert not any(w.endswith("LALT") for w in found[first:last + 1]), sent()
    assert releases_of_keys_not_down() == []


@pytest.mark.looptime
@each_setting
async def test_partial_notch_alone_presses_nothing(setting):
    configure(setting, THUNDERBIRD)
    await play("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT w0.1")
    before = sent()
    await play("PARTIAL PARTIAL")
    assert sent() == before
    await play("-LEFT_ALT -RIGHT_CTRL w1.5")
    assert releases_of_keys_not_down() == []


# Random sequences over binds with a leftover holder: holders pressed and
# released in any order, foreign keys, buttons, mapped combos, full and
# partial notches both ways. Nothing is held once every key is up, no key
# goes up that is not down, and a leftover holder never goes down and up
# again with nothing carried between.
FUZZ_BINDS = {"RC-Alt-Right": "C-Page_Down", "RC-Alt-Left": "C-Page_Up",
              "Super-RC-Grave": "Alt-Grave", "RC-Alt-Q": "=C-Shift-Q", "RC-K": "=C-K"}
FUZZ_GESTURES = [(["RIGHT_CTRL", "LEFT_ALT"], ["RIGHT", "LEFT"]),
                 (["LEFT_META", "RIGHT_CTRL"], ["GRAVE"])]
FUZZ_FOREIGN = ["T", "Q", "K", "J", "BTN_LEFT"]
FUZZ_POINTER = ["WHEEL", "WHEELS", "HWHEEL", "PARTIAL"]


def fuzz_steps(rng):
    """One to three gestures: holders pressed in either order, the bind's
    keys, foreign keys (some repeating), buttons, notches, waits, and a
    holder released and pressed again part way."""
    steps = []
    for _ in range(rng.randint(1, 3)):
        holders, triggers = rng.choice(FUZZ_GESTURES)
        down = list(holders)
        rng.shuffle(down)
        steps += ["+" + key for key in down]
        for _ in range(rng.randint(3, 9)):
            roll = rng.random()
            if roll < 0.3:
                key = rng.choice(triggers)
                steps += ["+" + key, "-" + key]
            elif roll < 0.55:
                key = rng.choice(FUZZ_FOREIGN)
                steps += (["+" + key, "-" + key] if rng.random() < 0.7
                          else ["+" + key, "r" + key, "-" + key])
            elif roll < 0.8:
                steps.append(rng.choice(FUZZ_POINTER))
            elif roll < 0.9:
                steps.append(f"w{rng.choice([0.05, 0.4, 1.1])}")
            else:
                key = rng.choice(holders)
                if key in down:
                    steps.append("-" + key); down.remove(key)
                else:
                    steps.append("+" + key); down.append(key)
        rng.shuffle(down)
        steps += ["-" + key for key in down]
    return steps


@pytest.mark.looptime
@each_setting
async def test_random_sequences_with_wheel_frames(setting, monkeypatch):
    rng = random.Random(20261213 + len(setting))
    real_press, real_lift = transform._press_leftover_holders, transform._lift_leftover_holders
    leftover_presses = 0
    for _ in range(150):
        _out.queue.clear()
        reset_configuration()
        reset_transform()
        configure(setting, FUZZ_BINDS)
        pressed_at = []
        lifts_with_nothing = []

        def press_spy(*args, **kwargs):
            before = len(_out.queue)
            real_press(*args, **kwargs)
            if len(_out.queue) > before:
                pressed_at.append(before)

        def lift_spy(*args, **kwargs):
            if pressed_at and len(_out.queue) > pressed_at[-1]:
                tail = _out.queue[pressed_at[-1]:]
                carried = [e for e in tail
                           if (e[0] == EV_KEY and e[2] == 1 and not Modifier.is_key_modifier(Key(e[1])))
                           or (e[0] == EV_REL and output_carries(e[0], e[1]))]
                before = len(_out.queue)
                real_lift(*args, **kwargs)
                if len(_out.queue) > before and not carried:
                    lifts_with_nothing.append(sent())
            else:
                real_lift(*args, **kwargs)

        monkeypatch.setattr(transform, "_press_leftover_holders", press_spy)
        monkeypatch.setattr(transform, "_lift_leftover_holders", lift_spy)
        steps = " ".join(fuzz_steps(rng))
        await play(steps + " w1.5")
        assert sorted(Key(c).name for c in _out.held()) == [], steps
        assert releases_of_keys_not_down() == [], steps
        assert lifts_with_nothing == [], steps
        assert transform._sticky == {} and transform._bind_leftover == [], steps
        leftover_presses += len(pressed_at)
    # the sequences do reach the mechanism
    assert leftover_presses >= 100


# ─── Touchpad touches ─────────────────────────────────────────────────────────

# A grabbed touchpad's touch and finger-count events are not clicks (a tap
# becomes a click only in libinput, which cannot read one through the
# virtual device): they carry no modifiers, neither the leftover holder
# during a bind nor a modifier held off the output after one
@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("touch", ["+BTN_TOUCH +BTN_TOOL_FINGER -BTN_TOOL_FINGER -BTN_TOUCH",
                                   "+BTN_TOOL_DOUBLETAP -BTN_TOOL_DOUBLETAP"])
@pytest.mark.parametrize("before, after", [
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT", "-LEFT_ALT -RIGHT_CTRL"),
    ("+RIGHT_CTRL +LEFT_ALT +RIGHT -RIGHT -RIGHT_CTRL", "-LEFT_ALT"),
], ids=["during_the_bind", "after_the_bind"])
async def test_touches_carry_no_modifiers(touch, before, after, setting):
    configure(setting, THUNDERBIRD)
    await play(before + " w0.1")
    alt_events = [w for w in words() if w.endswith("LALT")]
    await play(touch + " " + after + " w1.5")
    assert [w for w in words() if w.endswith("LALT")] == alt_events, sent()
    assert releases_of_keys_not_down() == []


# ─── A bind whose engagement fails ────────────────────────────────────────────

# An error while a bind engages leaves no bind record and the output as it
# was: the combo goes out as a plain combo and the next key is untouched.
def failing(real, at_call, fired):
    calls = []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == at_call:
            fired.append(True)
            raise RuntimeError("engagement step failed on purpose")
        return real(*args, **kwargs)
    return wrapper


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("seam, at_call", [
    ("simple_sticky", 1), ("_leftover_holders", 1),
    ("send_key_action", 1), ("send_key_action", 2), ("send_key_action", 3),
], ids=["working_out", "leftover", "first_output", "second_output", "third_output"])
async def test_engagement_error_leaves_no_bind(seam, at_call, setting, monkeypatch):
    configure(setting, {"Super-RC-Grave": "Alt-Grave", "RC-Alt-Right": "C-Page_Down"})
    await play("+LEFT_ALT +RIGHT_CTRL w0.1")
    before = sorted(transform._output._pressed_modifier_keys)
    fired = []
    if seam == "send_key_action":
        # the output's sends made while the bind engages, not the combo's
        real_engage, real_send = transform._engage_bind, transform._output.send_key_action

        def engage(*args):
            transform._output.send_key_action = failing(real_send, at_call, fired)
            try:
                real_engage(*args)
            finally:
                transform._output.send_key_action = real_send
        monkeypatch.setattr(transform, "_engage_bind", engage)
    else:
        monkeypatch.setattr(transform, seam, failing(getattr(transform, seam), at_call, fired))
    await play("+RIGHT")
    monkeypatch.undo()
    if fired:
        assert transform._sticky == {}
        assert transform._bind_out == [] and transform._bind_leftover == []
        # the combo went out as a plain combo over what was there before
        assert sorted(transform._output._pressed_modifier_keys) == before
    else:
        # the engagement has fewer output steps here: it completed
        assert transform._sticky
    await play("-RIGHT +K -K -RIGHT_CTRL -LEFT_ALT +J -J w1.5")
    assert releases_of_keys_not_down() == []
    assert sent().endswith("+J -J")

# End of File #
