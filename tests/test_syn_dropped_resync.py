"""
SYN_DROPPED: the kernel's event queue for a device overflowed and it discarded
the queued events, a key release among them perhaps. The keymapper follows the
kernel's protocol: it ignores the events up to and including the SYN_REPORT
after the marker (the frame the overflow cut), reads the device's key state,
releases each key it holds from that device that was up at the point the cut
frame ends, processes the complete frames read after it as usual, and then
releases what the state shows was released after them (the key events the
state query flushed from the kernel's queue). A key down on the device whose
press it never processed is left alone until its release (no keystroke is
invented). The marker never reaches the output. Each drop is logged, at most
once per interval per device.

The fake keyboards model the kernel's queue (tests/lib/fake_keyboard.py).
Steps:
    +KEY / -KEY / rKEY    the key goes down, up or repeats, and is read
    q+KEY / q-KEY / qrKEY the same, queued: not read yet
    o                     the queue overflows (filler frames without keys):
                          everything queued so far is discarded
    ?+KEY / ?-KEY         a transition right before the next state query,
                          which flushes it from the queue
    !                     the queue is read now
    wSECONDS              wait
A step names its keyboard with '@two' (the default is '@one').
"""
import asyncio
import warnings

import pytest
from evdev import InputEvent, ecodes
from lib.fake_keyboard import BatchDevice, FakeKeyboard, dropped_marker, frame, motion
from lib.uinput_stub import UInputStub

from xwaykeyz import input as xinput
from xwaykeyz import transform
from xwaykeyz.config_api import (
    C, bind, keymap, modmap, multipurpose_modmap, reset_configuration, timeouts)
from xwaykeyz.devices import DeviceFilter, DeviceRegistry
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

_out = None
_keyboards = {}

SETTINGS = {
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
each_setting = pytest.mark.parametrize("setting", list(SETTINGS))

# Cmd on an Apple keyboard (Left Meta) acts as Right Ctrl, as in Toshy
COMBOS = {
    C("RC-Tab"):            [bind, C("Alt-Tab")],
    C("Shift-RC-Tab"):      [bind, C("Shift-Alt-Tab")],
    C("RC-Q"):              C("Alt-F4"),
}
MULTI = {Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL]}


def keyboard(name):
    if name not in _keyboards:
        _keyboards[name] = FakeKeyboard(f"Fake Keyboard {name.title()}",
                                        f"/dev/input/event-fake-{name}")
    return _keyboards[name]


def fresh_state():
    global _out
    _out = UInputStub()
    setup_uinput(_out)
    reset_transform()
    _keyboards.clear()
    xinput._held_by_device.clear()
    xinput._drop_log.clear()


def setup_function(module):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    reset_configuration()
    fresh_state()


def teardown_function(module):
    xinput._held_by_device.clear()
    xinput._drop_log.clear()


def configure(setting, multi=None):
    modmap("default", {Key.LEFT_META: Key.RIGHT_CTRL})
    if multi:
        multipurpose_modmap("default", {key: list(ids) for key, ids in multi.items()})
    timeouts(**SETTINGS[setting])
    keymap("default", dict(COMBOS))
    boot_config()


def read_now(kb):
    try:
        while True:
            xinput.receive_input(kb)
    except BlockingIOError:
        pass


async def play(steps):
    for step in steps.split():
        name = "one"
        if "@" in step:
            step, name = step.split("@")
        kb = keyboard(name)
        if step[0] == "w":
            await asyncio.sleep(float(step[1:]))
            continue
        if step == "o":
            kb.overflow()
        elif step == "!":
            read_now(kb)
        else:
            where = step[0] if step[0] in "q?" else ""
            step = step[len(where):]
            value = {"+": 1, "-": 0, "r": 2}[step[0]]
            code = Key[step[1:]]
            if where == "?":
                kb.on_query.append((code, value))
            else:
                kb.key(code, value)
                if where == "":
                    read_now(kb)
        await asyncio.sleep(0.01)


def sent(since=0):
    return " ".join({0: "-", 1: "+", 2: "r"}[int(action)] + Key(code).name
                    for action, code in _out.keys()[since:])


async def typed(steps):
    """The keys out for these steps, from a fresh start."""
    fresh_state()
    await play(steps + " w1.2")
    return sent()


def held_on_output():
    return sorted(Key(code).name for code in _out.held())


def assert_nothing_held():
    assert held_on_output() == []
    assert transform._key_states == {}
    assert transform._sticky == {}
    assert not transform.is_suspended()
    assert all(not held for held in xinput._held_by_device.values())


def drop_lines(text):
    return [line for line in text.splitlines() if "dropped by the kernel" in line]


def no_marker_out():
    return (ecodes.EV_SYN, ecodes.SYN_DROPPED, 0) not in _out.queue


# ─── A RELEASE LOST ─────────────────────────────────────────────────────────────

# (steps before the drop, keys released by the resync, still held after it)
LOST_RELEASE_ROWS = {
    "cmd":                  ("+LEFT_META +Q -Q q-LEFT_META",
                                ["LEFT_META"], []),
    "cmd_and_shift":        ("+LEFT_SHIFT +LEFT_META +A -A q-LEFT_META q-LEFT_SHIFT",
                                ["LEFT_SHIFT", "LEFT_META"], []),
    # one of three released, Shift still really down, a plain key lost too
    "one_of_three":         ("+LEFT_META +LEFT_SHIFT +RIGHT_ALT +K q-RIGHT_ALT q-K",
                                ["K", "RIGHT_ALT"], ["LEFT_META", "LEFT_SHIFT"]),
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(LOST_RELEASE_ROWS))
async def test_lost_release_is_released(row, setting, capsys):
    steps, released, still_down = LOST_RELEASE_ROWS[row]
    configure(setting)
    await play(steps + " w1.2")
    await play("o ! w1.2")
    log = drop_lines(capsys.readouterr().out)
    assert len(log) == 1
    assert "Input events from 'Fake Keyboard One' were dropped by the kernel" in log[0]
    assert f"released {', '.join(released)} (down in the keymapper, up on the device)" in log[0]
    names = {"LEFT_META": "RIGHT_CTRL"}
    assert held_on_output() == sorted(names.get(k, k) for k in still_down)
    assert sorted(xinput._held_by_device["/dev/input/event-fake-one"]) == \
        sorted(Key[k] for k in still_down)
    assert no_marker_out()
    await play(" ".join(f"-{k}" for k in still_down) + " w1.2")
    assert_nothing_held()


# (steps: a bind engages, then the drop with the holder's release lost)
LOST_BIND_HOLDER_ROWS = {
    "one_tab":              "+LEFT_META +TAB -TAB",
    "tabs_and_shift_tab":   "+LEFT_META +TAB -TAB +TAB -TAB +LEFT_SHIFT +TAB -TAB -LEFT_SHIFT +TAB -TAB",
    # Tab held and repeating, its release delivered, a repeat of Cmd after
    "held_tab_then_repeat": "+LEFT_META +TAB rTAB rTAB rTAB -TAB w0.4 rLEFT_META",
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(LOST_BIND_HOLDER_ROWS))
async def test_lost_release_ends_bind(row, setting):
    configure(setting)
    await play(LOST_BIND_HOLDER_ROWS[row])
    assert "LEFT_ALT" in held_on_output()
    mark = len(_out.keys())
    await play("q-LEFT_META o ! w1.2")
    assert sent(mark).endswith("-LEFT_ALT")
    assert_nothing_held()
    await play("+LEFT_META +TAB -TAB -LEFT_META w1.2")
    assert sent(mark).split()[-4:] == ["+LEFT_ALT", "+TAB", "-TAB", "-LEFT_ALT"]
    assert_nothing_held()


# (frames queued after the overflow; what goes out after the bind ends)
LOST_RELEASE_THEN_FRAMES_ROWS = {
    "h_tap":                ("q+H q-H", "-LEFT_ALT +H -H"),
    # Cmd-Q would close a window: with Cmd released first it is a plain Q
    "q_tap":                ("q+Q q-Q", "-LEFT_ALT +Q -Q"),
    "shift_j_and_click":    ("q+LEFT_SHIFT q+J q-J q-LEFT_SHIFT q+BTN_LEFT q-BTN_LEFT",
                                "-LEFT_ALT +LEFT_SHIFT +J -J -LEFT_SHIFT +BTN_MOUSE -BTN_MOUSE"),
}


@pytest.mark.looptime
@pytest.mark.parametrize("row", list(LOST_RELEASE_THEN_FRAMES_ROWS))
async def test_lost_release_then_complete_frames(row):
    tail, expected = LOST_RELEASE_THEN_FRAMES_ROWS[row]
    configure("toshy")
    await play("+LEFT_META +TAB -TAB")
    mark = len(_out.keys())
    await play(f"q-LEFT_META o {tail} ! w1.2")
    assert sent(mark) == expected
    assert_nothing_held()


# ─── FRAMES AFTER THE MARKER ────────────────────────────────────────────────────

# Frames that reach the queue after the overflow are typed as they would be
# without it (the frame the overflow cut holds only filler here)
AFTER_MARKER_ROWS = {
    "b_tap":                "q+B q-B",
    "cmd_q":                "q+LEFT_META q+Q q-Q q-LEFT_META",
    "mixed":                "q+H q-H q+G q+LEFT_SHIFT q-G q+TAB q-TAB q-LEFT_SHIFT q+H q-H",
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(AFTER_MARKER_ROWS))
async def test_frames_after_the_marker_typed_as_without_it(row, setting):
    configure(setting)
    steps = AFTER_MARKER_ROWS[row]
    without = await typed(steps + " !")
    with_drop = await typed("o " + steps + " !")
    assert with_drop == without and with_drop != ""
    assert no_marker_out()
    assert_nothing_held()


# (frames after the overflow pressing a key and keeping it down, then what
# follows read normally; the key counts as held: the next combo uses it)
PRESS_AFTER_MARKER_ROWS = {
    "cmd_then_tab":         ("o q+LEFT_META !", "+TAB -TAB -LEFT_META"),
    "cmd_with_a_then_tab":  ("o q+LEFT_META q+A q-A !", "+TAB -TAB -LEFT_META"),
    "shift_then_cmd_tab":   ("o q+LEFT_SHIFT q+LEFT_META !", "+TAB -TAB -LEFT_META -LEFT_SHIFT"),
}


@pytest.mark.looptime
@pytest.mark.parametrize("row", list(PRESS_AFTER_MARKER_ROWS))
async def test_press_after_the_marker_counts_as_held(row):
    drop, after = PRESS_AFTER_MARKER_ROWS[row]
    configure("toshy")
    await play(drop + " w0.4")
    assert Key.LEFT_META in xinput._held_by_device["/dev/input/event-fake-one"]
    mark = len(_out.keys())
    await play(after + " w1.2")
    assert "+LEFT_ALT +TAB -TAB -LEFT_ALT" in sent(mark)
    assert_nothing_held()


# A keyboard with a pointer (a combo device): a click and motion after the marker
CLICK_ROWS = {
    "left_drag":            [("m", 3, 1), ("k", "BTN_LEFT", 1), ("m", 5, -2), ("m", 4, 7)],
    "right_click":          [("k", "BTN_RIGHT", 1), ("k", "BTN_RIGHT", 0), ("m", -1, 0)],
    "cmd_click":            [("k", "LEFT_META", 1), ("m", 2, 2), ("k", "BTN_LEFT", 1),
                                ("k", "BTN_LEFT", 0), ("m", 0, -6)],
}


async def play_clicks(items, overflow):
    kb = keyboard("one")
    if overflow:
        kb.overflow()
    for kind, first, second in items:
        kb.emit(motion(first, second) if kind == "m" else frame(Key[first], second))
    read_now(kb)
    await asyncio.sleep(0.4)
    for code in sorted(kb.down):
        kb.key(code, 0)
        read_now(kb)
        await asyncio.sleep(0.01)
    await asyncio.sleep(1.2)


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(CLICK_ROWS))
async def test_click_after_the_marker_on_a_combo_device(row, setting):
    configure(setting)
    fresh_state()
    await play_clicks(CLICK_ROWS[row], overflow=False)
    without = sent()
    fresh_state()
    await play_clicks(CLICK_ROWS[row], overflow=True)
    assert sent() == without and "BTN" in without
    assert [entry for entry in _out.queue if entry[0] == ecodes.EV_REL]
    assert no_marker_out()
    assert_nothing_held()


# ─── THE STATE QUERY AGAINST EVENTS STILL TO COME ───────────────────────────────

# (steps after a bind engaged; what goes out; what the log says)
RACE_ROWS = {
    # the release is in the batch, after the cut frame: processed once
    "release_in_batch":     ("o q-LEFT_META !", "-LEFT_ALT", "no key needed releasing"),
    # the release arrives right before the query, which flushes it
    "release_flushed":      ("o ?-LEFT_META !", "-LEFT_ALT", "released LEFT_META"),
    # released and pressed again in the batch, Tab under it, then released
    # right before the query: the release is found after the batch
    "press_in_batch_release_flushed": ("o q-LEFT_META q+LEFT_META q+TAB q-TAB ?-LEFT_META !",
                                "-LEFT_ALT +LEFT_ALT +TAB -TAB -LEFT_ALT", "released LEFT_META"),
    # released in the batch, pressed again and flushed: unknown until released
    "release_then_press":   ("o q-LEFT_META q+F q-F ?+LEFT_META !",
                                "-LEFT_ALT +F -F",
                                "ignored until released: LEFT_META (down on the device, "
                                "its press never processed)"),
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(RACE_ROWS))
async def test_state_query_racing_a_release(row, setting, capsys):
    steps, expected, logged = RACE_ROWS[row]
    configure(setting)
    await play("+LEFT_META +TAB -TAB")
    capsys.readouterr()
    mark = len(_out.keys())
    await play(steps + " w1.2")
    assert sent(mark) == expected
    assert logged in drop_lines(capsys.readouterr().out)[0]
    kb = keyboard("one")
    await play(" ".join(f"-{Key(code).name}" for code in sorted(kb.down)) + " w1.2")
    assert [t for t in sent(mark).split() if t.startswith("+")] == \
        [t for t in expected.split() if t.startswith("+")]
    assert sent(mark).split().count("-LEFT_ALT") == expected.split().count("-LEFT_ALT")
    assert_nothing_held()


# ─── A PRESS LOST ───────────────────────────────────────────────────────────────

# (steps with a press the overflow discarded, the key lost, the key's release)
LOST_PRESS_ROWS = {
    "plain_key":            ("q+A o !", "A", "-A"),
    "cmd":                  ("q+LEFT_META o !", "LEFT_META", "-LEFT_META"),
    # a known key held across the drop, a lost press beside it, released later
    "beside_held_shift":    ("+LEFT_SHIFT w0.4 q+J o ! +F -F", "J", "-J -LEFT_SHIFT"),
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(LOST_PRESS_ROWS))
async def test_lost_press_invents_nothing(row, setting, capsys):
    steps, lost, later = LOST_PRESS_ROWS[row]
    configure(setting)
    await play(steps)
    log = drop_lines(capsys.readouterr().out)
    assert (f"ignored until released: {lost} (down on the device, its press "
            f"never processed)") in log[0]
    assert Key[lost] not in xinput._held_by_device.get("/dev/input/event-fake-one", set())
    await play(later + " w1.2")
    # the lost key's release sends no press, and leaves no key held (an
    # unknown modifier's release may go out: the kernel ignores a release of
    # a key the output device has up)
    lost_out = "RIGHT_CTRL" if lost == "LEFT_META" else lost
    assert f"+{lost_out}" not in sent().split()
    assert_nothing_held()


# ─── THE FRAME THE OVERFLOW CUT ─────────────────────────────────────────────────

# (batch, the device's state after it, what goes out, events discarded)
CUT_FRAME_ROWS = {
    # the overflow hit H's key event: its frame is cut, J's is whole
    "key_in_cut_frame": (lambda: [dropped_marker()] + frame(Key.H, 1)[1:] + frame(Key.J, 1)
                            + frame(Key.J, 0),
                            {Key.H}, "+J -J", 2),
    # a frame cut before the marker (no SYN_REPORT) after a whole one
    "frame_cut_before": (lambda: frame(Key.E, 1) + frame(Key.E, 0) + frame(Key.M, 1)[:2]
                            + [dropped_marker()] + frame(Key.N, 1)[2:] + frame(Key.R, 1)
                            + frame(Key.R, 0),
                            {Key.M, Key.N}, "+E -E +R -R", 3),
    # the cut frame is whole (the overflow hit its scan code): it goes all
    # the same (C's release then finds nothing to lift), then Cmd-Tab
    "whole_cut_frame": (lambda: [dropped_marker()] + frame(Key.C, 1) + frame(Key.C, 0)
                            + frame(Key.LEFT_META, 1) + frame(Key.TAB, 1) + frame(Key.TAB, 0),
                            {Key.LEFT_META}, "+LEFT_ALT +TAB -TAB", 3),
}


@pytest.mark.looptime
@pytest.mark.parametrize("row", list(CUT_FRAME_ROWS))
async def test_cut_frame_discarded(row, capsys):
    make_batch, state, expected, count = CUT_FRAME_ROWS[row]
    configure("toshy")
    dev = BatchDevice("Batch Keyboard", "/dev/input/event-batch", [make_batch()], state)
    xinput.receive_input(dev)
    await asyncio.sleep(1.2)
    assert sent() == expected
    log = drop_lines(capsys.readouterr().out)
    assert f"{count} event(s) of the frame it cut discarded" in log[0]
    for code in sorted(dev.state):
        dev.state.discard(code)
        dev.batches.append(frame(code, 0))
        xinput.receive_input(dev)
        await asyncio.sleep(0.01)
    await asyncio.sleep(1.2)
    assert no_marker_out()
    assert_nothing_held()


# ─── THE REVIEW'S PROBES ────────────────────────────────────────────────────────

@pytest.mark.looptime
async def test_probe_release_after_marker_reaches_the_stuck_key_repair():
    """K held since before the grab (its press never seen); its release
    arrives in the frame after the marker. The registry's repair must see it."""
    configure("toshy")
    dev = BatchDevice("Return Keyboard", "/dev/input/event-return",
                      [[dropped_marker()] + frame(Key.K, 0)], state=())
    registry = DeviceRegistry(None, xinput.receive_input, DeviceFilter([]))
    registry._held_at_grab[dev.path] = {Key.K}
    returned = xinput.receive_input(dev)
    assert (ecodes.EV_KEY, Key.K, 0) in [(e.type, e.code, e.value) for e in returned]
    registry._repair_stuck_keys(dev, returned)
    assert dev.writes == [(ecodes.EV_KEY, Key.K, 1), (ecodes.EV_SYN, 0, 0),
                          (ecodes.EV_KEY, Key.K, 0), (ecodes.EV_SYN, 0, 0)]
    assert registry._held_at_grab[dev.path] == set()


@pytest.mark.looptime
async def test_probe_tail_after_marker():
    """The review's batch word for word: Cmd's press is the frame right after
    the marker, which the protocol discards (the kernel cannot say whether
    that frame is whole), so Cmd is unknown until released; H and Tab, in the
    frames after it, are typed and not lost."""
    configure("toshy")
    dev = BatchDevice("Tail Keyboard", "/dev/input/event-tail",
                      [[dropped_marker()] + frame(Key.LEFT_META, 1) + frame(Key.H, 1)
                       + frame(Key.H, 0)], state={Key.LEFT_META})
    xinput.receive_input(dev)
    await asyncio.sleep(0.01)
    for code, value in [(Key.TAB, 1), (Key.TAB, 0), (Key.LEFT_META, 0)]:
        dev.batches.append(frame(code, value))
        xinput.receive_input(dev)
        await asyncio.sleep(0.01)
    await asyncio.sleep(1.2)
    presses = [t for t in sent().split() if t.startswith("+")]
    assert presses == ["+H", "+TAB"]
    assert no_marker_out()
    assert_nothing_held()


@pytest.mark.looptime
async def test_probe_click_after_marker():
    """The review's batch word for word: a click and drag start after the
    marker on a combo device, typed as without the overflow."""
    configure("toshy")
    dev = BatchDevice("Click Keyboard", "/dev/input/event-click",
                      [[dropped_marker()] + motion(3, 1)
                       + [InputEvent(0, 0, ecodes.EV_KEY, Key.BTN_LEFT, 1),
                          InputEvent(0, 0, ecodes.EV_SYN, ecodes.SYN_REPORT, 0)]
                       + motion(5, -2) + motion(4, 7)], state={Key.BTN_LEFT})
    xinput.receive_input(dev)
    dev.batches.append(motion(9, 2))
    xinput.receive_input(dev)
    dev.state = set()
    dev.batches.append([InputEvent(0, 0, ecodes.EV_KEY, Key.BTN_LEFT, 0),
                        InputEvent(0, 0, ecodes.EV_SYN, ecodes.SYN_REPORT, 0)])
    xinput.receive_input(dev)
    await asyncio.sleep(0.1)
    assert sent() == "+BTN_MOUSE -BTN_MOUSE"
    moves = [(code, value) for etype, code, value in _out.queue if etype == ecodes.EV_REL]
    assert moves == [(0, 5), (1, -2), (0, 4), (1, 7), (0, 9), (1, 2)]
    assert no_marker_out()
    assert_nothing_held()


# ─── TWO KEYBOARDS ──────────────────────────────────────────────────────────────

# (steps; the drop is on keyboard one, keyboard two holds the same key)
TWO_KEYBOARD_ROWS = {
    "shift_both":           ("+LEFT_SHIFT@one +LEFT_SHIFT@two q-LEFT_SHIFT@one",
                                "LEFT_SHIFT", ["LEFT_SHIFT"], "-LEFT_SHIFT@two"),
    "cmd_both_and_tab":     ("+LEFT_META@two +LEFT_META@one +TAB@one -TAB@one q-LEFT_META@one",
                                "LEFT_META", ["LEFT_ALT"], "+TAB@two -TAB@two -LEFT_META@two"),
    # keyboard one also loses a key only it held: that one is released
    "plain_key_and_ctrl":   ("+P@one +LEFT_CTRL@one +P@two q-P@one q-LEFT_CTRL@one",
                                "P", ["P"], "-P@two"),
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(TWO_KEYBOARD_ROWS))
async def test_two_keyboards_same_key_only_one_dropped(row, setting, capsys):
    steps, shared, still_held, finish = TWO_KEYBOARD_ROWS[row]
    configure(setting)
    await play(steps + " w1.2")
    capsys.readouterr()
    await play("o@one !@one w1.2")
    log = drop_lines(capsys.readouterr().out)
    assert f"kept {shared} (held on another device)" in log[0]
    if row == "plain_key_and_ctrl":
        assert "released LEFT_CTRL" in log[0]
    for name in still_held:
        assert name in held_on_output()
    assert Key[shared] in xinput._held_by_device["/dev/input/event-fake-two"]
    assert not xinput._held_by_device["/dev/input/event-fake-one"]
    await play(finish + " w1.2")
    assert_nothing_held()


@pytest.mark.looptime
@each_setting
async def test_drop_on_one_keyboard_leaves_the_other_alone(setting):
    configure(setting)
    await play("+LEFT_SHIFT@two +LEFT_META@one +TAB@one -TAB@one q-LEFT_META@one w0.4")
    await play("o@one !@one w1.2")
    assert held_on_output() == ["LEFT_SHIFT"]
    await play("+Z@two -Z@two -LEFT_SHIFT@two w1.2")
    assert_nothing_held()


# ─── A MODIFIER STILL DOWN ──────────────────────────────────────────────────────

# (steps: a bind engages, events lost while Cmd stays down, then the gesture goes on)
STILL_DOWN_ROWS = {
    "tab_tap_lost":         "+LEFT_META +TAB -TAB q+TAB q-TAB o !",
    "nothing_lost":         "+LEFT_META +TAB -TAB o !",
    # a Shift tap lost, and Cmd's own repeats after the drop
    "shift_tap_lost":       "+LEFT_META +TAB -TAB q+LEFT_SHIFT q-LEFT_SHIFT o ! rLEFT_META rLEFT_META",
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(STILL_DOWN_ROWS))
async def test_modifier_still_down_keeps_the_gesture(row, setting, capsys):
    configure(setting)
    await play(STILL_DOWN_ROWS[row])
    assert "no key needed releasing" in drop_lines(capsys.readouterr().out)[0]
    assert "LEFT_ALT" in held_on_output()
    mark = len(_out.keys())
    await play("+TAB -TAB")
    assert sent(mark) == "+TAB -TAB"
    await play("-LEFT_META w1.2")
    assert sent(mark) == "+TAB -TAB -LEFT_ALT"
    assert_nothing_held()


# ─── MULTIPURPOSE AND A KEY INSIDE A BIND ───────────────────────────────────────

# (steps; what the drop must leave out on the output since the mark)
MULTIPURPOSE_ROWS = {
    # held past its timeout: on the output as Right Ctrl, lifted by the resync
    "hold_by_timeout":      ("+ENTER w1.2", "-RIGHT_CTRL"),
    # decided as its hold by another key's press
    "hold_by_other_key":    ("+ENTER +V -V", "-RIGHT_CTRL"),
    # still undecided: the lost release decides it, as its real one would (a tap)
    "undecided":            ("+ENTER", "+ENTER -ENTER"),
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(MULTIPURPOSE_ROWS))
async def test_multipurpose_key_lost_release(row, setting):
    before, expected = MULTIPURPOSE_ROWS[row]
    configure(setting, multi=MULTI)
    await play(before)
    mark = len(_out.keys())
    await play("q-ENTER o ! w1.2")
    assert sent(mark) == expected
    assert_nothing_held()


# (steps: a bind engages with Tab held, Tab's release is lost, Cmd still down)
KEY_IN_BIND_ROWS = {
    "tab_held":             "+LEFT_META +TAB",
    "tab_repeating":        "+LEFT_META +TAB w0.4 rTAB rTAB",
    # Shift-Tab: Shift is lost too
    "shift_tab_held":       "+LEFT_META +TAB -TAB +LEFT_SHIFT +TAB q-LEFT_SHIFT",
}


@pytest.mark.looptime
@each_setting
@pytest.mark.parametrize("row", list(KEY_IN_BIND_ROWS))
async def test_key_inside_bind_lost_release(row, setting):
    configure(setting)
    await play(KEY_IN_BIND_ROWS[row])
    mark = len(_out.keys())
    await play("q-TAB o !")
    # a combo's key goes out as a tap: Tab is not held there, nothing to lift
    assert [t for t in sent(mark).split() if t.startswith("+")] == []
    assert "TAB" not in held_on_output()
    assert Key.TAB not in xinput._held_by_device["/dev/input/event-fake-one"]
    assert "LEFT_ALT" in held_on_output()
    mark = len(_out.keys())
    await play("+TAB -TAB -LEFT_META w1.2")
    assert sent(mark) == "+TAB -TAB -LEFT_ALT"
    assert_nothing_held()


# ─── THE LOG ────────────────────────────────────────────────────────────────────

@pytest.mark.looptime
async def test_storm_of_drops_is_rate_limited(capsys, monkeypatch):
    monkeypatch.setattr(xinput, "SYN_DROPPED_LOG_INTERVAL", 5.0)
    configure("toshy")
    # 23 drops with a mix of keys lost and kept, a release lost in the middle
    keys = ["A", "S", "D", "LEFT_SHIFT", "F", "A", "G"]
    await play("+LEFT_META +TAB -TAB")
    for turn in range(23):
        key = keys[turn % len(keys)]
        if turn == 11:
            await play("q-LEFT_META o ! +LEFT_META +TAB -TAB")
        elif turn % 4 == 3:
            await play(f"+{key} q-{key} o !")
        else:
            await play(f"q+{key} q-{key} o ! w0.05")
    lines = drop_lines(capsys.readouterr().out)
    assert len(lines) == 1
    await asyncio.sleep(6.0)
    lines = drop_lines(capsys.readouterr().out)
    assert len(lines) == 1
    assert "22 more time(s) since the last report" in lines[0]
    assert "LEFT_META" in lines[0] and "LEFT_SHIFT" in lines[0]
    assert "LEFT_ALT" in held_on_output()
    await play("-LEFT_META w1.2")
    assert_nothing_held()
    await play("w5.0 +LEFT_META q-LEFT_META o ! w1.2")
    lines = drop_lines(capsys.readouterr().out)
    assert len(lines) == 1 and "released LEFT_META" in lines[0]
    assert_nothing_held()


@pytest.mark.looptime
async def test_state_read_error_goes_through_the_rate_limit(capsys, monkeypatch):
    monkeypatch.setattr(xinput, "SYN_DROPPED_LOG_INTERVAL", 5.0)
    configure("toshy")
    kb = keyboard("one")

    def broken_query():
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(kb, "active_keys", broken_query)
    for key in ["A", "B", "A", "C"]:
        await play(f"o q+{key} q-{key} !")
    lines = drop_lines(capsys.readouterr().out)
    assert len(lines) == 1
    assert "its key state could not be read to resynchronise" in lines[0]
    # the frames after the cut one are still typed
    assert sent() == "+A -A +B -B +A -A +C -C"
    await asyncio.sleep(6.0)
    assert "3 more time(s)" in drop_lines(capsys.readouterr().out)[0]


@pytest.mark.looptime
async def test_drop_log_names_device_and_keys_exactly(capsys):
    configure("toshy")
    await play("+LEFT_META@two +RIGHT_SHIFT@two +X@two q-RIGHT_SHIFT@two q-LEFT_META@two "
                "q+Y@two o@two q+U@two q-U@two")
    await play("!@two w1.2")
    lines = drop_lines(capsys.readouterr().out)
    assert lines == [
        "(WW) Input events from 'Fake Keyboard Two' were dropped by the kernel (its "
        "buffer overflowed while the keymapper was not reading; 2 event(s) of the "
        "frame it cut discarded). Resynchronised with the device: released "
        "RIGHT_SHIFT, LEFT_META (down in the keymapper, up on the device); ignored "
        "until released: Y (down on the device, its press never processed)"]
    assert "+U -U" in sent()
    await play("-X@two -Y@two w1.2")
    assert_nothing_held()

# End of File #
