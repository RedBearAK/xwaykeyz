"""
A keyboard removed (unplugged, gone with ENODEV, or dropped by the registry)
while keys on it are held: their releases will never reach the keymapper, so
the registry releases them through the normal path when it lets the device
go. A bind held by such a key ends and its modifier leaves the output; a key
code another keyboard still holds is kept. At exit (ungrab_all) nothing is
released this way: the transform's shutdown already lifted the output.
"""
import asyncio
import warnings

import pytest
from lib.fake_keyboard import FakeKeyboard, FakeLoop
from lib.uinput_stub import UInputStub

from xwaykeyz import input as xinput
from xwaykeyz import transform
from xwaykeyz.config_api import C, bind, keymap, modmap, reset_configuration, timeouts
from xwaykeyz.devices import DeviceFilter, DeviceRegistry
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None
_registry = None
_keyboards = {}


def setup_function(module):
    global _out, _registry
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()
    _keyboards.clear()
    xinput._held_by_device.clear()
    xinput._drop_log.clear()
    _registry = DeviceRegistry(FakeLoop(), xinput.receive_input, DeviceFilter([]),
                               release_cb=xinput.release_keys_of_removed_device)
    modmap("default", {Key.LEFT_META: Key.RIGHT_CTRL})
    timeouts(suspend=0.0, multipurpose=1.0)
    keymap("default", {
        C("RC-Tab"):        [bind, C("Alt-Tab")],
        C("RC-Grave"):      [bind, C("Alt-Grave")],
    })
    boot_config()


def teardown_function(module):
    xinput._held_by_device.clear()
    xinput._drop_log.clear()


def keyboard(name):
    if name not in _keyboards:
        kb = FakeKeyboard(f"Fake Keyboard {name.title()}", f"/dev/input/event-fake-{name}")
        _keyboards[name] = kb
        _registry._devices.append(kb)
    return _keyboards[name]


async def play(steps):
    for step in steps.split():
        name = "one"
        if "@" in step:
            step, name = step.split("@")
        kb = keyboard(name)
        value = {"+": 1, "-": 0, "r": 2}[step[0]]
        code = Key[step[1:]]
        kb.key(code, value)
        _registry._safe_input_cb(kb)
        await asyncio.sleep(0.01)


def held_on_output():
    return sorted(Key(code).name for code in _out.held())


def assert_nothing_held():
    assert held_on_output() == []
    assert transform._key_states == {}
    assert transform._sticky == {}
    assert all(not held for held in xinput._held_by_device.values())


def remove_by_ungrab(kb):
    _registry.ungrab(kb)


def remove_by_enodev(kb):
    kb.gone = True
    _registry._safe_input_cb(kb)


def remove_by_filename(kb):
    _registry.ungrab_by_filename(kb.path)


REMOVALS = {"ungrab": remove_by_ungrab, "enodev": remove_by_enodev,
            "filename": remove_by_filename}

# (steps on keyboard one, what the removal line releases, what stays held on
# the output because keyboard two still holds it, keyboard two's finish)
REMOVAL_ROWS = {
    "cmd_in_bind":          ("+LEFT_META +TAB -TAB +TAB -TAB",
                                "released LEFT_META", [], ""),
    "shift_and_plain_key":  ("+LEFT_SHIFT +W rW rW",
                                "released W, LEFT_SHIFT", [], ""),
    # keyboard two holds Shift as well; Grave is held inside a bind
    "shared_shift":         ("+LEFT_SHIFT@two +LEFT_SHIFT +LEFT_META +GRAVE +RIGHT_ALT",
                                "released GRAVE, RIGHT_ALT, LEFT_META; kept LEFT_SHIFT "
                                "(held on another device)",
                                ["LEFT_SHIFT"], "-LEFT_SHIFT@two"),
}


@pytest.mark.looptime
@pytest.mark.parametrize("how", list(REMOVALS))
@pytest.mark.parametrize("row", list(REMOVAL_ROWS))
async def test_removed_keyboard_releases_its_keys(row, how, capsys):
    steps, released, still_held, finish = REMOVAL_ROWS[row]
    await play(steps)
    await asyncio.sleep(1.2)
    capsys.readouterr()
    kb = keyboard("one")
    REMOVALS[how](kb)
    await asyncio.sleep(1.2)
    out = capsys.readouterr().out
    assert f"Device 'Fake Keyboard One' went away with keys held: {released}" in out
    assert kb not in _registry._devices and kb.closed
    assert held_on_output() == still_held
    assert "/dev/input/event-fake-one" not in xinput._held_by_device
    if finish:
        await play(finish)
        await asyncio.sleep(1.2)
    assert_nothing_held()


@pytest.mark.looptime
async def test_removed_keyboard_with_nothing_held_logs_no_release(capsys):
    await play("+A -A +LEFT_META -LEFT_META +K@two")
    await asyncio.sleep(1.2)
    capsys.readouterr()
    remove_by_ungrab(keyboard("one"))
    assert "went away with keys held" not in capsys.readouterr().out
    assert held_on_output() == ["K"]
    await play("-K@two")
    assert_nothing_held()


@pytest.mark.looptime
async def test_ungrab_all_at_exit_releases_nothing(capsys):
    await play("+LEFT_META +TAB -TAB +Y@two")
    await asyncio.sleep(1.2)
    capsys.readouterr()
    _registry.ungrab_all()
    assert "went away with keys held" not in capsys.readouterr().out
    # the transform's shutdown lifts these at exit, not the registry
    assert held_on_output() == ["LEFT_ALT", "Y"]
    assert transform._sticky != {}

# End of File #
