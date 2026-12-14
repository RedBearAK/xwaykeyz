import asyncio
import warnings

import pytest
import pytest_asyncio
from lib.api import PRESS, RELEASE, hit, press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz.config_api import modmap, multipurpose_modmap, reset_configuration
from xwaykeyz.lib import logger
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

logger.VERBOSE = True

warnings.filterwarnings("ignore", category=DeprecationWarning)


_out = None


def setup_function(module):
    global _out
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()


def teardown_function(module):
    # A multipurpose key must never leave a key held down on the output
    held = sorted(Key(code).name for code in _out.held())
    assert held == [], f"left held down on the output: {held}"


async def test_weird_abc_to_ctrl_alt_del():
    multipurpose_modmap(
        "default",
        {
            Key.A: [Key.A, Key.LEFT_CTRL],
            Key.B: [Key.B, Key.LEFT_ALT],
        })
    modmap(
        "default",
        {Key.C : Key.DELETE}
    )

    boot_config()

    press(Key.A)  # ctrl
    press(Key.B)  # alt
    press(Key.C)  # del
    release(Key.C)
    release(Key.B)
    release(Key.A)
    assert _out.keys() == [
        (PRESS, Key.LEFT_CTRL),
        (PRESS, Key.LEFT_ALT),
        (PRESS, Key.DELETE),
        (RELEASE, Key.DELETE),
        (RELEASE, Key.LEFT_ALT),
        (RELEASE, Key.LEFT_CTRL)
    ]


async def test_enter_is_enter_and_control():
    multipurpose_modmap(
        "default",
        # Enter is enter when pressed and released. Control when held down.
        {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]}
    )

    boot_config()

    hit(Key.ENTER)
    #
    press(Key.ENTER)
    press(Key.F)
    release(Key.F)
    release(Key.ENTER)

    assert _out.keys() == [
        # first enter should register as enter
        (PRESS, Key.ENTER),
        (RELEASE, Key.ENTER),
        # next is a control sequence
        (PRESS, Key.RIGHT_CTRL),
        (PRESS, Key.F),
        (RELEASE, Key.F),
        (RELEASE, Key.RIGHT_CTRL),
    ]

@pytest.mark.looptime
async def test_held_enter_is_mod_after_timeout():

    multipurpose_modmap(
        "default",
        # Enter is enter when pressed and released. Control when held down.
        {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]}
    )

    boot_config()

    press(Key.ENTER)
    await asyncio.sleep(2)
    release(Key.ENTER)

    assert _out.keys() == [
        (PRESS, Key.RIGHT_CTRL),
        (RELEASE, Key.RIGHT_CTRL),
    ]


@pytest.mark.looptime
async def test_shift_multi_modifier():

    multipurpose_modmap(
        "default",
        # Enter is enter when pressed and released. Control when held down.
        {Key.BACKSLASH: [Key.BACKSLASH, Key.RIGHT_CTRL]}
    )

    boot_config()

    press(Key.RIGHT_SHIFT)
    press(Key.BACKSLASH)
    release(Key.RIGHT_SHIFT)
    release(Key.BACKSLASH)

    assert _out.keys() == [
        (PRESS, Key.RIGHT_SHIFT),
        (PRESS, Key.BACKSLASH),
        (RELEASE, Key.RIGHT_SHIFT),
        (RELEASE, Key.BACKSLASH),
    ]


@pytest.mark.looptime
async def test_hold_multi_normal_by_itself():

    multipurpose_modmap(
        "default",
        {Key.BACKSLASH: [Key.BACKSLASH, Key.RIGHT_CTRL]}
    )

    boot_config()

    press(Key.BACKSLASH)
    repeat(Key.BACKSLASH)
    repeat(Key.BACKSLASH)
    repeat(Key.BACKSLASH)
    release(Key.BACKSLASH)

    assert _out.keys() == [
        (PRESS, Key.BACKSLASH),
        # repeats are dropped because key is suspended
        (RELEASE, Key.BACKSLASH),
    ]
