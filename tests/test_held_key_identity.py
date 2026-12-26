"""
A held key that is not a modifier keeps the identity its press was given: its
repeats and its release go to that output key, whatever the window, a setting
or a LED says by then. Otherwise the pressed output key is never released.
"""
import pytest
from lib.api import press, release, repeat
from lib.uinput_stub import UInputStub

from xwaykeyz import transform
from xwaykeyz.config_api import modmap, multipurpose_modmap, reset_configuration
from xwaykeyz.models.action import PRESS, RELEASE, REPEAT
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput

NO_WINDOW = {"wm_class": "", "wm_name": "", "wndw_ctxt_error": True}


def window(name):
    return {"wm_class": name, "wm_name": name, "wndw_ctxt_error": False}


GAME, MAIL = window("game"), window("mail")


class Provider:
    answer = GAME

    def get_window_context(self):
        return self.answer


class Setting:
    numpad = True


@pytest.fixture
def desk(monkeypatch):
    """The window provider, a setting a modmap asks about, and the output."""
    reset_configuration()
    transform.reset_transform()
    provider, setting, out = Provider(), Setting(), UInputStub()
    monkeypatch.setattr(transform, "window_context", provider)
    setup_uinput(out)
    modmap("default", {})
    modmap("game keys", {Key.F5: Key.F16, Key.LEFT_ALT: Key.RIGHT_CTRL},
            when=lambda ctx: ctx.wm_class == "game")
    modmap("numpad", {Key.KP4: Key.KEY_4}, when=lambda ctx: setting.numpad)
    multipurpose_modmap("caps", {Key.CAPSLOCK: [Key.ESC, Key.RIGHT_CTRL]})
    transform.boot_config()
    yield provider, setting, out
    transform.reset_transform()


@pytest.mark.parametrize("key, first, second, pressed_as", [
    (Key.F5,        GAME,       MAIL,       Key.F16),
    (Key.F5,        MAIL,       GAME,       Key.F5),
    (Key.F5,        NO_WINDOW,  GAME,       Key.F5),
    (Key.F5,        GAME,       NO_WINDOW,  Key.F16),
    (Key.CAPSLOCK,  NO_WINDOW,  MAIL,       Key.CAPSLOCK),
], ids=["game to mail", "mail to game", "no window to game", "game to no window",
        "multipurpose, no window to mail"])
def test_window_changes_while_held(desk, key, first, second, pressed_as):
    provider, _, out = desk
    provider.answer = first
    press(key)
    provider.answer = second
    press(Key.Q)
    release(Key.Q)
    release(key)
    assert out.keys() == [(PRESS, pressed_as), (PRESS, Key.Q), (RELEASE, Key.Q),
                            (RELEASE, pressed_as)]
    # The next press is resolved afresh
    provider.answer = MAIL
    press(Key.F5)
    release(Key.F5)
    assert out.keys()[-2:] == [(PRESS, Key.F5), (RELEASE, Key.F5)]
    assert not transform._plain_keys


def test_setting_changes_while_held(desk):
    """No other key is needed: the condition is asked again at the release."""
    _, setting, out = desk
    press(Key.KP4)
    setting.numpad = False
    repeat(Key.KP4)
    release(Key.KP4)
    assert out.keys() == [(PRESS, Key.KEY_4), (REPEAT, Key.KEY_4), (RELEASE, Key.KEY_4)]
    press(Key.KP4)
    release(Key.KP4)
    assert out.keys()[-2:] == [(PRESS, Key.KP4), (RELEASE, Key.KP4)]


def test_same_key_on_two_keyboards(desk):
    """The second press joins the first one's identity, as a modifier's does."""
    provider, _, out = desk
    press(Key.F5)
    provider.answer = MAIL
    press(Key.F5)
    release(Key.F5)
    release(Key.F5)
    assert not out.held()
    assert Key.F5 not in {code for _, code in out.keys()}
    assert not transform._plain_keys


def test_modifier_released_during_the_multipurpose_wait(desk):
    """That release is held back and leaves by another path: the modifier's
    next press is still resolved afresh."""
    provider, _, out = desk
    press(Key.LEFT_ALT)
    press(Key.CAPSLOCK)
    release(Key.LEFT_ALT)
    release(Key.CAPSLOCK)
    provider.answer = MAIL
    before = len(out.keys())
    press(Key.LEFT_ALT)
    press(Key.Q)
    release(Key.Q)
    release(Key.LEFT_ALT)
    assert out.keys()[before:] == [(PRESS, Key.LEFT_ALT), (PRESS, Key.Q), (RELEASE, Key.Q),
                                    (RELEASE, Key.LEFT_ALT)]
    assert not out.held()

# End of file #
