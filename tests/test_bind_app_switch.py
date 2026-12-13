"""
The app-switching gesture as Toshy configures it, on a Windows-layout
keyboard: Cmd is the physical Left Alt (or Right Alt), modmapped to Right
Ctrl outside remote-desktop apps, and Cmd+Tab and Cmd+Grave are binds to
Alt+Tab and Alt+Grave. The focused window changes during the gesture, as it
does when the switcher raises another app, including to a terminal (other
modmaps) and to a remote-desktop app (no modmaps, no switcher keymap), and
the window context errors or answers no window. Whatever the sequence, once
every physical key is up no key is down on the output and no key state is
left.

Main left Right Ctrl held on the output in the rows where Cmd autorepeats
under a suspend timeout of 0 (Toshy's setting).

Step words: +KEY -KEY rKEY (press, release, repeat), wSECONDS, cCLASS (the
focused window from now on), error, nowindow, and the pointer events wheel,
hwheel, motion and abs.
"""
import asyncio
import warnings

import pytest
from evdev.ecodes import EV_ABS, EV_REL, ABS_X, REL_X, REL_Y
from evdev.events import InputEvent
from lib.api import _kb, press, release, repeat
from lib.wheel_frames import notch_events
from lib.uinput_stub import UInputStub

from xwaykeyz import output, transform
from xwaykeyz.config_api import (C, bind, keymap, modmap, multipurpose_modmap,
                                 reset_configuration, timeouts)
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, on_event, reset_transform

warnings.filterwarnings("ignore", category=DeprecationWarning)

SETTINGS = {
    "toshy":        {"suspend": 0.0, "multipurpose": 1.0},
    "default":      {"suspend": 1.0, "multipurpose": 1.0},
    "irregular":    {"suspend": 0.3, "multipurpose": 0.7},
}
TERMINALS = ("konsole", "kitty", "gnome-terminal")
REMOTES = ("remmina", "org.remmina.remmina")


class Focus:
    wm_class = "firefox"
    error = False

    def get_window_context(self):
        if self.error:
            return {"wm_class": "", "wm_name": "", "wndw_ctxt_error": True}
        return {"wm_class": self.wm_class, "wm_name": self.wm_name(), "wndw_ctxt_error": False}

    def wm_name(self):
        return f"window of '{self.wm_class}'"


_focus = Focus()


def is_terminal(ctx):
    return ctx.wm_class.casefold() in TERMINALS


def is_remote(ctx):
    return ctx.wm_class.casefold() in REMOTES


def configure(setting, variant):
    timeouts(**SETTINGS[setting])
    if variant == "cmd_is_super_tap":
        # Toshy's "Left Cmd is Sup & Cmd - Win kbd": tap Super, hold Cmd
        multipurpose_modmap("Left Cmd is Sup & Cmd", {
            Key.LEFT_ALT: [Key.LEFT_META, Key.RIGHT_CTRL],
        }, when=lambda ctx: not is_remote(ctx))
    if variant == "enter_is_cmd":
        multipurpose_modmap("Enter2Cmd", {
            Key.ENTER: [Key.ENTER, Key.RIGHT_CTRL],
        }, when=lambda ctx: not is_remote(ctx))
    modmap("GUI - Win kbd - multi_lang OFF", {
        Key.RIGHT_ALT: Key.RIGHT_CTRL,
        Key.RIGHT_META: Key.RIGHT_ALT,
        Key.RIGHT_CTRL: Key.RIGHT_META,
    }, when=lambda ctx: not is_terminal(ctx) and not is_remote(ctx))
    modmap("GUI - Win kbd", {
        Key.LEFT_CTRL: Key.LEFT_META,
    }, when=lambda ctx: not is_terminal(ctx) and not is_remote(ctx))
    if variant != "cmd_is_super_tap":
        modmap("GUI - Win kbd - Cmd held", {
            Key.LEFT_ALT: Key.RIGHT_CTRL,
        }, when=lambda ctx: not is_terminal(ctx) and not is_remote(ctx))
    modmap("GUI - Win kbd - Opt held", {
        Key.LEFT_META: Key.LEFT_ALT,
    }, when=lambda ctx: not is_terminal(ctx) and not is_remote(ctx))
    modmap("Terms - Win kbd - multi_lang OFF", {
        Key.RIGHT_ALT: Key.RIGHT_CTRL,
        Key.RIGHT_META: Key.RIGHT_ALT,
        Key.RIGHT_CTRL: Key.LEFT_CTRL,
    }, when=lambda ctx: is_terminal(ctx))
    if variant != "cmd_is_super_tap":
        modmap("Terms - Win kbd - Cmd held", {
            Key.LEFT_ALT: Key.RIGHT_CTRL,
        }, when=lambda ctx: is_terminal(ctx))
    modmap("Terms - Win kbd - Opt held", {
        Key.LEFT_META: Key.LEFT_ALT,
    }, when=lambda ctx: is_terminal(ctx))
    keymap("Terminals", {
        C("RC-T"): C("C-Shift-T"),
        C("RC-W"): C("C-Shift-W"),
    }, when=lambda ctx: is_terminal(ctx))
    keymap("General GUI", {
        C("Shift-RC-Left_Brace"): C("C-Page_Up"),
        C("RC-Q"): C("Alt-F4"),
        C("RC-Tab"): [bind, C("Alt-Tab")],
        C("Shift-RC-Tab"): [bind, C("Alt-Shift-Tab")],
        C("RC-Grave"): [bind, C("Alt-Grave")],
        C("Shift-RC-Grave"): [bind, C("Alt-Shift-Grave")],
    }, when=lambda ctx: not is_remote(ctx))
    keymap("Cmd as Ctrl", {
        C("RC-A"): C("C-A"),
        C("RC-C"): C("C-C"),
        C("RC-V"): C("C-V"),
    }, when=lambda ctx: not is_remote(ctx))
    boot_config()


def pointer(kind):
    events = {
        "wheel": notch_events(-1),
        "hwheel": notch_events(1, horizontal=True),
        "motion": [(EV_REL, REL_X, 3), (EV_REL, REL_Y, -2)],
        "abs": [(EV_ABS, ABS_X, 517)],
    }[kind]
    for event_type, code, value in events:
        on_event(InputEvent(0, 0, event_type, code, value), _kb)



# (name, variant of the Cmd key, steps)
SCENARIOS = [
    ('left_tab_several_times', None,
        '+LEFT_ALT +TAB -TAB rLEFT_ALT +TAB -TAB w0.3 rLEFT_ALT rLEFT_ALT +TAB -TAB cdolphin +TAB -TAB rLEFT_ALT -LEFT_ALT +A -A'),
    ('left_tab_released_after_cmd', None,
        '+LEFT_ALT +TAB -TAB +TAB ckonsole -LEFT_ALT w0.2 -TAB +K -K'),
    ('left_shift_added_and_removed', None,
        '+LEFT_ALT +TAB -TAB +LEFT_SHIFT +TAB -TAB rLEFT_SHIFT -LEFT_SHIFT +TAB -TAB +RIGHT_SHIFT +TAB -TAB ckonsole -LEFT_ALT -RIGHT_SHIFT +J -J'),
    ('left_grave_inside_tab', None,
        '+LEFT_ALT +TAB -TAB +GRAVE -GRAVE +TAB -TAB +GRAVE rGRAVE -GRAVE cdolphin -LEFT_ALT +K -K'),
    ('left_tab_repeats', None,
        '+LEFT_ALT +TAB rTAB rTAB w0.4 rTAB -TAB cfirefox +TAB rTAB -TAB ckitty -LEFT_ALT +L -L'),
    ('right_tab_several_times', None,
        '+RIGHT_ALT +TAB -TAB rRIGHT_ALT +TAB -TAB w0.3 rRIGHT_ALT rRIGHT_ALT +TAB -TAB cdolphin +TAB -TAB rRIGHT_ALT -RIGHT_ALT +A -A'),
    ('right_tab_released_after_cmd', None,
        '+RIGHT_ALT +TAB -TAB +TAB ckonsole -RIGHT_ALT w0.2 -TAB +K -K'),
    ('right_shift_added_and_removed', None,
        '+RIGHT_ALT +TAB -TAB +LEFT_SHIFT +TAB -TAB rLEFT_SHIFT -LEFT_SHIFT +TAB -TAB +RIGHT_SHIFT +TAB -TAB ckonsole -RIGHT_ALT -RIGHT_SHIFT +J -J'),
    ('right_grave_inside_tab', None,
        '+RIGHT_ALT +TAB -TAB +GRAVE -GRAVE +TAB -TAB +GRAVE rGRAVE -GRAVE cdolphin -RIGHT_ALT +K -K'),
    ('right_tab_repeats', None,
        '+RIGHT_ALT +TAB rTAB rTAB w0.4 rTAB -TAB cfirefox +TAB rTAB -TAB ckitty -RIGHT_ALT +L -L'),
    ('holder_released_in_remote_app', None,
        '+LEFT_ALT +TAB -TAB cremmina +TAB -TAB w0.2 -LEFT_ALT +A -A'),
    ('holder_pressed_in_remote_released_in_gui', None,
        'cremmina +LEFT_ALT +TAB -TAB cfirefox +TAB -TAB -LEFT_ALT +A -A'),
    ('holder_released_in_terminal_with_right_ctrl', None,
        '+RIGHT_CTRL +LEFT_ALT +TAB -TAB ckonsole -RIGHT_CTRL +TAB -TAB -LEFT_ALT +K -K'),
    ('two_cmd_keys_class_changes', None,
        '+LEFT_ALT +TAB -TAB +RIGHT_ALT ckonsole -LEFT_ALT +TAB -TAB cremmina -RIGHT_ALT +S -S'),
    ('two_cmd_keys_right_released_first', None,
        '+RIGHT_ALT +TAB -TAB +LEFT_ALT -RIGHT_ALT cdolphin +TAB -TAB w0.6 -LEFT_ALT +S -S'),
    ('context_error_mid_gesture', None,
        '+LEFT_ALT +TAB -TAB error +TAB -TAB cfirefox +TAB -TAB -LEFT_ALT +A -A'),
    ('context_error_at_release', None,
        '+LEFT_ALT +TAB -TAB +TAB -TAB error -LEFT_ALT cdolphin +A -A'),
    ('context_error_before_press', None,
        'error +LEFT_ALT +TAB -TAB cfirefox +TAB -TAB -LEFT_ALT +A -A'),
    ('no_window_mid_gesture', None,
        '+LEFT_ALT +TAB -TAB nowindow +TAB -TAB +GRAVE -GRAVE cfirefox -LEFT_ALT +A -A'),
    ('click_on_switcher', None,
        '+LEFT_ALT +TAB -TAB +TAB -TAB +BTN_LEFT -BTN_LEFT -LEFT_ALT +A -A'),
    ('wheel_and_motion_on_switcher', None,
        '+LEFT_ALT +TAB -TAB motion wheel motion abs +TAB -TAB hwheel -LEFT_ALT +A -A'),
    ('plain_combo_inside_gesture', None,
        '+LEFT_ALT +TAB -TAB +A -A +TAB -TAB +C rC -C cdolphin -LEFT_ALT +S -S'),
    ('opt_held_after_gesture_scrolls', None,
        '+LEFT_META +LEFT_ALT +TAB -TAB -LEFT_ALT motion wheel +K -K wheel -LEFT_META +J -J'),
    ('opt_held_after_gesture_only_motion', None,
        '+LEFT_META +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT motion abs motion -LEFT_META +J -J'),
    ('shift_held_after_gesture_scrolls', None,
        '+LEFT_SHIFT +LEFT_ALT +TAB -TAB +TAB -TAB -LEFT_ALT motion wheel motion hwheel -LEFT_SHIFT +J -J'),
    ('shift_held_after_gesture_clicks', None,
        '+LEFT_ALT +LEFT_SHIFT +TAB -TAB -LEFT_ALT ckonsole +BTN_LEFT -BTN_LEFT -LEFT_SHIFT +J -J'),
    ('shift_held_after_gesture_only_motion', None,
        '+LEFT_SHIFT +LEFT_ALT +TAB -TAB rLEFT_SHIFT -LEFT_ALT motion abs motion -LEFT_SHIFT +J -J'),
    ('opt_owns_alt_after_held_combo', None,
        '+LEFT_ALT +TAB -TAB +A rA -A +LEFT_META -LEFT_ALT +S -S -LEFT_META +J -J'),
    ('opt_owns_alt_after_held_combo_class_changes', None,
        '+LEFT_ALT +TAB -TAB +C rC rC -C ckonsole +LEFT_META rLEFT_META -LEFT_ALT +K -K -LEFT_META +J -J'),
    ('multipurpose_cmd_holds', 'cmd_is_super_tap',
        '+LEFT_ALT +TAB -TAB +TAB -TAB cdolphin rLEFT_ALT +TAB -TAB -LEFT_ALT +A -A'),
    ('multipurpose_cmd_waits_then_holds', 'cmd_is_super_tap',
        '+LEFT_ALT w1.2 rLEFT_ALT +TAB -TAB ckonsole +GRAVE -GRAVE -LEFT_ALT +A -A'),
    ('enter_as_cmd_holds', 'enter_is_cmd',
        '+ENTER +TAB -TAB +TAB rENTER -TAB cdolphin +TAB -TAB -ENTER +A -A'),
]

_out = None


def setup_function(module):
    global _out
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()
    reset_transform()
    _focus.wm_class, _focus.error = "firefox", False


async def play(steps):
    for word in steps.split():
        if word in ("wheel", "hwheel", "motion", "abs"):
            pointer(word)
        elif word[0] == 'w':
            await asyncio.sleep(float(word[1:]))
            continue
        elif word[0] == 'c':
            _focus.wm_class, _focus.error = word[1:], False
        elif word == "error":
            _focus.error = True
        elif word == "nowindow":
            _focus.wm_class, _focus.error = "hypr_no_window", False
        else:
            {'+': press, '-': release, 'r': repeat}[word[0]](Key[word[1:]])
        await asyncio.sleep(0.01)


@pytest.mark.looptime
@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("variant, steps", [row[1:] for row in SCENARIOS],
                         ids=[row[0] for row in SCENARIOS])
async def test_app_switch_leaves_nothing_down(variant, steps, setting, monkeypatch):
    monkeypatch.setattr(output, "sleep_ms", lambda msec: None)
    monkeypatch.setattr(transform, "window_context", _focus)
    configure(setting, variant)
    await play(steps + " w2.5")
    held = sorted(Key(code).name for code in _out.held())
    assert held == [], f"left down on the output: {held}"
    assert transform._key_states == {}
    assert transform._sticky == {}
    assert transform._bind_out == []
    assert transform._after_bind == []
    assert not transform.is_suspended()

# End of File #
