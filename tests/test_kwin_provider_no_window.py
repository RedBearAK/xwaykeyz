"""
tests/test_kwin_provider_no_window.py

The KWin window context provider while the Toshy KWin D-Bus service has no window: the Toshy
KWin script has reported none since the service or KWin started, so this can begin again in the
middle of a session. The service says so with 'has_window' false in its GetActiveWindow reply.

That is a state without window context: keys pass through, one line is logged when it starts
and one when it ends, and there is one D-Bus call per query. A reply without 'has_window' comes
from an older service: its fields are used as they are, and one error line tells of it.

No D-Bus is used: the bus, the interface and the clock are fakes. The replies hold the types of
dbus-python where that is installed.
"""
__version__ = '20261225'

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod  # noqa: E402
from xwaykeyz.lib.window_context import NO_CONTEXT_WAS_ERROR  # noqa: E402

try:
    from dbus import Boolean, Double, String
except ImportError:
    Boolean, Double, String = int, float, str       # dbus.Boolean is an int too

ABSENT = object()

STARTED = ('warn',
           "KWIN_DBUS_CTX: The Toshy KWin D-Bus service has no window: the Toshy KWin script has "
           "not reported one since the service or KWin started. Keys pass through without "
           "remapping until it does.")
MISSING = ('error',
           "KWIN_DBUS_CTX: The Toshy KWin D-Bus service ('org.toshy.Plasma') gives no usable "
           "'has_window' in its reply, so it is older than this keymapper or was not updated with "
           "it: while no window is known yet, shortcuts can be wrong, for example in terminals. "
           "Update Toshy so that both match, then restart its services.")


def ended(seconds):
    return ('info',
            f"KWIN_DBUS_CTX: The Toshy KWin D-Bus service has a window now, {seconds} s after "
            "the first key press without one. Keys are remapped.")


class FakeDBusException(Exception):
    """In place of dbus.exceptions.DBusException"""


def reply(caption, resource_class, has_window=Boolean(True)):
    fields = {'caption': caption, 'resource_class': resource_class, 'resource_name': 'name'}
    if has_window is not ABSENT:
        fields['has_window'] = has_window
    return {String(key): String(value) if isinstance(value, str) else value
            for key, value in fields.items()}


def context(wm_class, wm_name):
    return {'wm_class': wm_class, 'wm_name': wm_name, 'wndw_ctxt_error': False}


# The fields next to a false 'has_window' do not matter, whatever they hold
NO_WINDOW       = reply('NO_DATA', 'NO_DATA', Boolean(False))
NO_WINDOW_BLANK = reply('', '', Boolean(False))
NO_WINDOW_STALE = reply('Shell', 'org.kde.konsole', Boolean(False))
KONSOLE         = reply('Shell', 'org.kde.konsole')
FIREFOX         = reply('Mail', 'firefox')
KATE            = reply('notes.txt', 'org.kde.kate')
OLDER_KATE      = reply('notes.txt', 'org.kde.kate', ABSENT)

SHELL_CONTEXT   = context('org.kde.konsole', 'Shell')
MAIL_CONTEXT    = context('firefox', 'Mail')
KATE_CONTEXT    = context('org.kde.kate', 'notes.txt')


class Bench:
    """The real provider on a fake bus: GetActiveWindow gives the next answer of the list, and
    each call moves the clock by the next of the uneven steps."""
    STEPS = (3, 0.25, 41.5, 1, 7)

    def __init__(self, monkeypatch):
        self.answers        = []
        self.proxies        = 0         # get_object calls, from the end of __init__ on
        self.queries        = 0
        self.now            = 5200.0
        self.lines          = []        # (level, text), without the debug lines

        fake_dbus           = types.ModuleType('dbus')
        fake_exceptions     = types.ModuleType('dbus.exceptions')
        fake_exceptions.DBusException = FakeDBusException
        fake_dbus.exceptions = fake_exceptions
        fake_dbus.SessionBus = lambda: self
        fake_dbus.Interface = lambda proxy, name: self
        monkeypatch.setitem(sys.modules, 'dbus', fake_dbus)
        monkeypatch.setitem(sys.modules, 'dbus.exceptions', fake_exceptions)
        monkeypatch.setattr(wc_mod, 'dbus', fake_dbus)
        monkeypatch.setattr(wc_mod, 'time', types.SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(wc_mod, 'debug', lambda *args, **kwargs: None)
        for level in ('info', 'warn', 'error'):
            monkeypatch.setattr(wc_mod, level, self.recorder(level))

        self.provider       = wc_mod.Wl_KWin_WindowContext()
        self.proxies        = 0

    def recorder(self, level):
        return lambda *args, **kwargs: self.lines.append((level, ' '.join(map(str, args))))

    # The bus and the interface
    def get_object(self, bus_name, object_path):
        self.proxies += 1
        return object()

    def GetActiveWindow(self):
        self.now += self.STEPS[self.queries % len(self.STEPS)]
        self.queries += 1
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def ask(self, *answers):
        """One query; it must use up exactly the answers given."""
        self.answers = list(answers)
        result = self.provider.get_window_context()
        assert self.answers == []
        return result

    def levels(self):
        return [level for level, _ in self.lines]


@pytest.fixture
def bench(monkeypatch):
    return Bench(monkeypatch)


def test_state_begins_again_in_the_session(bench):
    """At the start, and again after a KWin restart: a pair of lines each, one call per query"""
    none = NO_CONTEXT_WAS_ERROR
    for answer, expected in (
            (NO_WINDOW, none), (NO_WINDOW_BLANK, none), (NO_WINDOW, none),
            (KONSOLE, SHELL_CONTEXT), (FIREFOX, MAIL_CONTEXT), (FIREFOX, MAIL_CONTEXT),
            (NO_WINDOW_STALE, none), (KONSOLE, SHELL_CONTEXT)):
        assert bench.ask(answer) == expected
        if expected is none:            # no earlier window is kept
            provider = bench.provider
            assert (provider.wm_class, provider.wm_name, provider.res_name) == (None,) * 3
    # From the first query without a window to the one with it: 0.25 + 41.5 + 1 s, then 41.5 s
    assert bench.lines == [STARTED, ended(42), STARTED, ended(41)]
    assert (bench.queries, bench.proxies) == (8, 0)


def test_older_service_without_the_field(bench):
    """Its fields are used as they are, also its placeholder. One error line when the field
    begins to be missing, again after it came and went"""
    older_placeholder = reply('NO_DATA', 'NO_DATA', ABSENT)
    assert bench.ask(older_placeholder) == context('NO_DATA', 'NO_DATA')
    for _ in range(3):
        assert bench.ask(OLDER_KATE) == KATE_CONTEXT
    assert bench.lines == [MISSING]
    # An older service takes over from a newer one that had no window: the state ends once
    assert bench.ask(NO_WINDOW) == NO_CONTEXT_WAS_ERROR
    assert bench.ask(OLDER_KATE) == KATE_CONTEXT
    assert bench.ask(older_placeholder) == context('NO_DATA', 'NO_DATA')
    assert bench.lines == [MISSING, STARTED, MISSING, ended(3)]
    assert bench.ask(FIREFOX) == MAIL_CONTEXT
    assert bench.ask(OLDER_KATE) == KATE_CONTEXT
    assert bench.lines[4:] == [MISSING]
    assert bench.proxies == 0


@pytest.mark.parametrize('caption, resource_class', [
    ('NO_DATA', 'NO_DATA'), ('notes', 'NO_DATA'), ('NO_DATA', 'org.kde.kate'), ('', '')])
def test_any_text_is_a_window_with_has_window_true(bench, caption, resource_class):
    assert bench.ask(reply(caption, resource_class)) == context(resource_class, caption)
    assert bench.lines == []


@pytest.mark.parametrize('value, expected, lines', [
    (False, NO_CONTEXT_WAS_ERROR, [STARTED]), (0, NO_CONTEXT_WAS_ERROR, [STARTED]),
    (True, MAIL_CONTEXT, []), (1, MAIL_CONTEXT, []), (7, MAIL_CONTEXT, []),
    # No boolean or integer: as if absent
    *((odd, MAIL_CONTEXT, [MISSING])
      for odd in (None, String(''), String('False'), Double(0.0), []))])
def test_type_of_the_value(bench, value, expected, lines):
    assert bench.ask(reply('Mail', 'firefox', value)) == expected
    assert bench.lines == lines


def test_restarted_service_without_a_window(bench):
    """The old connection fails once; the new one answers without a window: refreshed once"""
    assert bench.ask(FIREFOX) == MAIL_CONTEXT
    assert bench.ask(FakeDBusException('gone'), NO_WINDOW) == NO_CONTEXT_WAS_ERROR
    assert bench.levels() == ['error', 'error', 'warn']     # at once, not at the next key press
    assert bench.ask(NO_WINDOW_BLANK) == NO_CONTEXT_WAS_ERROR
    assert bench.ask(KONSOLE) == SHELL_CONTEXT
    assert bench.levels() == ['error', 'error', 'warn', 'info']
    assert bench.proxies == 1


def test_errors_refresh_the_interface(bench):
    """Also while there is no window, a state that an error does not end"""
    gone = FakeDBusException('gone')
    assert bench.ask(gone, KATE) == KATE_CONTEXT
    assert bench.ask(NO_WINDOW) == NO_CONTEXT_WAS_ERROR
    assert bench.ask(gone, gone) == NO_CONTEXT_WAS_ERROR
    assert bench.ask(NO_WINDOW) == NO_CONTEXT_WAS_ERROR
    assert bench.proxies == 2
    assert bench.levels() == ['error', 'error', 'warn', 'error', 'error']


def test_keys_pass_through_and_the_last_window_is_not_used(bench, monkeypatch):
    """Through on_event(): a remap for the window before a KWin restart does not apply until
    the script reports a window again"""
    from lib.api import hit
    from lib.uinput_stub import UInputStub
    from xwaykeyz import transform
    from xwaykeyz.config_api import C, keymap, matchProps, reset_configuration
    from xwaykeyz.models.key import Key
    from xwaykeyz.output import setup_uinput

    reset_configuration()
    transform.reset_transform()
    try:
        keymap('konsole only', {C('F1'): Key.F13}, when=matchProps(clas='konsole'))
        keymap('everywhere', {C('F2'): Key.F14})
        transform.boot_config()
        monkeypatch.setattr(transform, 'window_context', bench.provider)

        def typed(key, answer):
            out = UInputStub()
            setup_uinput(out)
            bench.answers = [answer]
            hit(key)
            assert bench.answers == []
            return {code for _, code in out.keys()}

        assert typed(Key.F1, KONSOLE) == {Key.F13}
        assert typed(Key.F1, NO_WINDOW_STALE) == {Key.F1}
        assert typed(Key.F2, NO_WINDOW) == {Key.F2}
        assert typed(Key.F1, NO_WINDOW) == {Key.F1}
        assert typed(Key.F2, FIREFOX) == {Key.F14}
        assert typed(Key.F1, KONSOLE) == {Key.F13}
    finally:
        reset_configuration()
        transform.reset_transform()
    assert bench.levels() == ['warn', 'info']


# End of file #
