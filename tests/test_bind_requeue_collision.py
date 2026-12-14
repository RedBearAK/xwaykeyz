"""
A bind whose command list sends output before the bind: Toshy's escape for
a pending dead key, `[getDK(), bind, C("Alt-Tab"), setDK(None)]` on Cmd+Tab,
types the accent and then opens the task switcher.

The accent's combos lift the held Cmd modifier (Right Ctrl) off the output
and queue it to be pressed again when the command list ends. The bind then
takes Right Ctrl off the output for the switcher's Alt. Right Ctrl used to
stay in that queue, came back on the output at the end of the list, and
nothing released it when Cmd was released: Ctrl stayed down.

The rule under test: a modifier the bind takes off the output also leaves the
queue, so the output and the keymapper's records agree. Each row runs under
three suspend timeouts, asserts the whole output stream, and checks that
nothing is left held on the output.
"""
import asyncio
import warnings

import pytest
from lib.api import press, release
from lib.uinput_stub import UInputStub

from xwaykeyz import transform
from xwaykeyz.config_api import C, bind, keymap, modmap, reset_configuration, timeouts
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

SUSPEND = {"toshy": 0.0, "irregular": 0.3, "default": 1.0}
each_setting = pytest.mark.parametrize("setting", list(SUSPEND))

# The dead key's pending accent, as Toshy keeps it between two key presses
_dead = {"accent": None}


def set_accent(value):
    def _set():
        _dead["accent"] = value
    return _set


def get_accent():
    """Stands in for Toshy's getDK(): a callable that returns the accent's
    output, the Unicode entry sequence (Shift+Ctrl+U, hex digits, Enter)."""
    def _get():
        return [C("Shift-C-U"), C("B"), C("4"), C("Enter")]
    return _get


def setup_function(module):
    global _out
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _out = UInputStub()
    setup_uinput(_out)
    _dead["accent"] = None
    reset_configuration()
    reset_transform()


def teardown_function(module):
    held = sorted(Key(code).name for code in _out.held())
    assert held == [], f"left held down on the output: {held}"


def configure(setting):
    timeouts(suspend=SUSPEND[setting], multipurpose=1)
    # Toshy on a Windows keyboard: either Alt is Cmd (Right Ctrl), the
    # Windows key is Option (Alt)
    modmap("default", {
        Key.LEFT_ALT: Key.RIGHT_CTRL,
        Key.RIGHT_ALT: Key.RIGHT_CTRL,
        Key.LEFT_META: Key.LEFT_ALT,
    })
    keymap("Escape actions for dead keys", {
        C("RC-Tab"):            [get_accent(), bind, C("Alt-Tab"), set_accent(None)],
        C("Shift-RC-Tab"):      [get_accent(), bind, C("Shift-Alt-Tab"), set_accent(None)],
        C("RC-Grave"):          [get_accent(), bind, C("Alt-Grave"), set_accent(None)],
        # output after the bound combo as well: it lifts the bound Alt for
        # Right, and Alt comes back when the list ends
        C("RC-Backslash"):      [get_accent(), bind, C("Alt-Tab"), C("Right"), set_accent(None)],
    }, when=lambda _: _dead["accent"] is not None)
    keymap("Dead keys", {
        C("Alt-E"):             [get_accent(), set_accent(0x00B4)],
    })
    keymap("Task switcher", {
        C("RC-Tab"):            [bind, C("Alt-Tab")],
        C("Shift-RC-Tab"):      [bind, C("Shift-Alt-Tab")],
        C("RC-Grave"):          [bind, C("Alt-Grave")],
    })
    boot_config()


async def play(steps):
    for step in steps.split():
        kind, rest = step[0], step[1:]
        if kind == 'w':
            await asyncio.sleep(float(rest))
        else:
            {'+': press, '-': release}[kind](Key[rest])
        await asyncio.sleep(0.01)


def sent():
    return ' '.join({0: '-', 1: '+', 2: 'r'}[int(action)] + key.name
                    for action, key in _out.keys())


DEAD_KEY = "+LEFT_META +E -E -LEFT_META w0.4 "
ACCENT = "+LEFT_SHIFT +LEFT_CTRL +U -U -LEFT_CTRL -LEFT_SHIFT +B -B +KEY_4 -KEY_4 +ENTER -ENTER"
# The accent typed while Right Ctrl (Cmd) is on the output: Right Ctrl
# stands in for Ctrl in Shift+Ctrl+U, and the next combo lifts it
ACCENT_UNDER_CMD = "+LEFT_SHIFT +U -U -LEFT_SHIFT -RIGHT_CTRL +B -B +KEY_4 -KEY_4 +ENTER -ENTER"


def dead_key_out(setting):
    """Option+E: with no suspend window Option (Alt) goes out at its press
    and is lifted for the accent; with one, it is spent and stays off."""
    if SUSPEND[setting] == 0:
        return f"+LEFT_ALT -LEFT_ALT {ACCENT} +LEFT_ALT -LEFT_ALT"
    return ACCENT


def cmd_then(setting, held_for, rest):
    """Cmd held for `held_for` seconds, then the escape combo: Cmd reaches
    the output once its suspend window ends, and the accent lifts it."""
    if SUSPEND[setting] < held_for:
        return f"{dead_key_out(setting)} +RIGHT_CTRL {ACCENT_UNDER_CMD} {rest}"
    return f"{dead_key_out(setting)} {ACCENT} {rest}"


# (name, steps, expected output for a setting)
ROWS = [
    ("left_alt_tab",
        DEAD_KEY + "+LEFT_ALT w0.5 +TAB -TAB w0.2 -LEFT_ALT +D -D",
        lambda setting: cmd_then(setting, 0.5, "+LEFT_ALT +TAB -TAB -LEFT_ALT +D -D")),
    ("right_alt_grave_held_long",
        DEAD_KEY + "+RIGHT_ALT w1.3 +GRAVE -GRAVE w0.1 +GRAVE -GRAVE -RIGHT_ALT +D -D",
        lambda setting: cmd_then(setting, 1.3, "+LEFT_ALT +GRAVE -GRAVE +GRAVE -GRAVE -LEFT_ALT +D -D")),
    # The bind joins Cmd to the first output modifier, Shift (as without a
    # dead key), and the switcher's Alt goes with the combo. Shift, lifted by
    # the accent, is pressed by the bind and again when the list ends; its
    # physical release and the bind's end both release it.
    ("shift_left_alt_tab",
        DEAD_KEY + "+LEFT_ALT w0.5 +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT -LEFT_ALT +D -D",
        lambda setting: cmd_then(setting, 0.5,
            "+LEFT_SHIFT +LEFT_ALT +TAB -TAB -LEFT_ALT +LEFT_SHIFT -LEFT_SHIFT -LEFT_SHIFT +D -D"
            if SUSPEND[setting] < 0.5 else
            "+LEFT_SHIFT +LEFT_ALT +TAB -TAB -LEFT_ALT -LEFT_SHIFT +D -D")),
    # Right lifts the bound Alt, which comes back when the list ends; the
    # second Tab, with the dead key cleared, goes through the bind that holds
    ("output_before_and_after_the_bind",
        DEAD_KEY + "+LEFT_ALT w0.5 +BACKSLASH -BACKSLASH w0.2 +TAB -TAB -LEFT_ALT +D -D",
        lambda setting: cmd_then(setting, 0.5,
            "+LEFT_ALT +TAB -TAB -LEFT_ALT +RIGHT -RIGHT +LEFT_ALT +TAB -TAB -LEFT_ALT +D -D")),
]


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("steps, expected", [row[1:] for row in ROWS],
                         ids=[row[0] for row in ROWS])
async def test_output_before_bind(steps, expected, setting):
    configure(setting)
    await play(steps + " w1.2")
    assert sent() == expected(setting)
    assert _dead["accent"] is None
    assert transform._sticky == {}
    assert transform._key_states == {}
    assert transform._output._suspended_mod_keys == []
    assert not transform.is_suspended()



# The fence at the bind's end: with the queue fix undone (the holder stays
# queued and comes back on the output), the holder's release still lifts the
# holder's key, since no pressed key holds it once the bind is over.
@pytest.mark.looptime
@each_setting
async def test_fence_lifts_the_holder_key_left_on_the_output(setting, monkeypatch):
    monkeypatch.setattr(transform._output.__class__, "withdraw_suspended_mod",
                        lambda self, key: False)
    configure(setting)
    await play(DEAD_KEY + "+LEFT_ALT w1.1 +TAB -TAB w0.1 +TAB -TAB w0.2 -LEFT_ALT +D -D w1.2")
    out = sent()
    # Right Ctrl came back on the output during the switch (the defect the
    # queue fix removes); the holder's release lifts it with the bind's Alt
    assert out.endswith("+LEFT_ALT +TAB -TAB +RIGHT_CTRL -RIGHT_CTRL +TAB -TAB +RIGHT_CTRL"
                        " -LEFT_ALT -RIGHT_CTRL +D -D")
    assert transform._sticky == {}
    assert transform._key_states == {}


# End of File #
