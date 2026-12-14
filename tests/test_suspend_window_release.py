"""
The suspend window: a modifier pressed with no other modifier held stays off
the output for the suspend timeout, so a quick combo does not put it out
alone (in VS Code or Firefox a lone Alt opens the menu bar). The timeout is
taken at the press, from the application in front then, and Toshy sets a
longer one for VS Code and Firefox than its global 0.

The rule under test: the window lasts until the last pressed modifier is
released, by whichever path. A bind holder (Cmd+Tab) and a modifier a mapped
combo used (Cmd+C) used to leave the window's timer running after their
release, and the next modifier press, in another application, joined that
window and stayed off the output under the old application's timeout.

A modifier still held when another one is released keeps the window open.
"""
import asyncio
import warnings

import pytest
from lib.api import press, release, window
from lib.uinput_stub import UInputStub

from xwaykeyz import transform
from xwaykeyz.config_api import C, bind, keymap, modmap, reset_configuration, timeouts
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None

# suspend timeouts by application, declared as Toshy declares its menu
# guards; any other application gets the global 0
APP_SUSPEND = {"code": 1.0, "firefox": 0.6, "gedit": 0.3}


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


def configure():
    timeouts(suspend=0, multipurpose=1)
    for app, value in APP_SUSPEND.items():
        timeouts(suspend=value, when=lambda ctx, app=app: ctx.wm_class == app,
                 name=f"{app}_menu_guard")
    # Toshy on a Windows keyboard: left Alt is Cmd (Right Ctrl)
    modmap("default", {Key.LEFT_ALT: Key.RIGHT_CTRL})
    keymap("default", {
        C("RC-Tab"):        [bind, C("Alt-Tab")],
        C("RC-C"):          C("C-Insert"),
        C("Shift-RC-Z"):    C("C-Y"),
    })
    boot_config()


async def play(steps):
    """Steps: +KEY / -KEY press and release, w<seconds> wait, @<app> the
    focused application changes, | marks the output stream at that moment
    ('|held' while a suspend window is open)."""
    marks = []
    for step in steps.split():
        kind, rest = step[0], step[1:]
        if kind == 'w':
            await asyncio.sleep(float(rest))
            continue
        if kind == '@':
            window(rest)
            continue
        if kind == '|':
            marks.append((len(_out.keys()), "|held" if transform.is_suspended() else "|"))
            continue
        {'+': press, '-': release}[kind](Key[rest])
        await asyncio.sleep(0.01)
    return marks


def sent(marks):
    tokens = []
    for n, (action, key) in enumerate(_out.keys()):
        tokens.extend(mark for at, mark in marks if at == n)
        tokens.append({0: '-', 1: '+', 2: 'r'}[int(action)] + key.name)
    tokens.extend(mark for at, mark in marks if at == len(_out.keys()))
    return ' '.join(tokens)


# (name, first application, steps, expected output with marks)
ROWS = [
    # Cmd+Tab in VS Code (1 s), Cmd 0.2 s later in a terminal (0): Cmd goes
    # out at its press
    ("bind_in_code_then_cmd_in_konsole", "code",
        "+LEFT_ALT +TAB -TAB w0.1 +TAB -TAB -LEFT_ALT @konsole w0.2 +LEFT_ALT | w0.3 -LEFT_ALT",
        "+LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT +RIGHT_CTRL | -RIGHT_CTRL"),
    # a mapped Cmd+C in Firefox (0.6 s), Cmd 0.1 s later in a text editor
    # (0): Cmd goes out at its press and Cmd+V passes through
    ("mapped_combo_in_firefox_then_cmd_in_kate", "firefox",
        "+LEFT_ALT +C -C -LEFT_ALT @kate w0.1 +LEFT_ALT | w0.2 +V -V -LEFT_ALT",
        "+LEFT_CTRL +INSERT -INSERT -LEFT_CTRL +RIGHT_CTRL | +V -V -RIGHT_CTRL"),
    # the first application's timeout shorter than the second's: Cmd
    # pressed in VS Code waits out VS Code's full second from its press
    ("bind_in_gedit_then_cmd_in_code", "gedit",
        "+LEFT_ALT +TAB -TAB -LEFT_ALT @code w0.1 +LEFT_ALT | w0.9 | w0.2 | -LEFT_ALT",
        "+LEFT_ALT +TAB -TAB -LEFT_ALT |held |held +RIGHT_CTRL | -RIGHT_CTRL"),
    # Shift released while Cmd stays held: the window stays open for Cmd,
    # which goes out when it ends; Cmd in a terminal afterwards goes out at once
    ("shift_released_cmd_still_held", "code",
        "+LEFT_ALT w0.1 +LEFT_SHIFT +Z -Z -LEFT_SHIFT | w0.5 +C -C | w1.2 | -LEFT_ALT"
        " @konsole w0.1 +LEFT_ALT | -LEFT_ALT",
        "+LEFT_CTRL +Y -Y -LEFT_CTRL |held +LEFT_CTRL +INSERT -INSERT -LEFT_CTRL |held"
        " +RIGHT_CTRL | -RIGHT_CTRL +RIGHT_CTRL | -RIGHT_CTRL"),
    # Cmd released first while Shift stays held: the window stays open;
    # Shift's release ends it, and Cmd in a terminal goes out at once
    ("cmd_released_shift_still_held", "code",
        "+LEFT_SHIFT w0.1 +LEFT_ALT +Z -Z -LEFT_ALT | w0.2 -LEFT_SHIFT | @konsole w0.2 +LEFT_ALT | -LEFT_ALT",
        "+LEFT_CTRL +Y -Y -LEFT_CTRL |held | +RIGHT_CTRL | -RIGHT_CTRL"),
]


@pytest.mark.looptime
@pytest.mark.parametrize("start, steps, expected", [row[1:] for row in ROWS],
                         ids=[row[0] for row in ROWS])
async def test_suspend_window_ends_with_the_last_modifier(start, steps, expected):
    window(start)
    configure()
    marks = await play(steps + " w1.2")
    assert sent(marks) == expected
    assert transform._sticky == {}
    assert transform._key_states == {}
    assert not transform.is_suspended()


# End of File #
