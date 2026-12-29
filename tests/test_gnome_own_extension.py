"""
tests/test_gnome_own_extension.py

The GNOME window context provider with Toshy's own shell extension, 'window-info@toshy.app':

- It is asked first, with one D-Bus call; while it answers, nothing else is asked.
- Its 'keyboard' value gives the overview and the shell's dialogs, menus and notifications a
  class of their own. Without that value, the shell's 'OverviewActive' is read as well.
- When it doesn't answer, the provider goes on as without it. While another extension answers,
  it is asked again after OWN_EXT_RETRY_SECONDS and then used again, although the other one
  still works. While nothing answers, it is asked at each query.
- A call without a reply (the shell is stuck or gone) ends the query: nothing else is asked.
- A value of the wrong type counts as missing; the provider never raises on a reply.
- The log tells when it is used, when another one takes over, and why it doesn't answer. The
  error block about no extension answering is shown once, then every ERROR_REMINDER_SECONDS
  until one answers, and not while the shell says that the screen is locked.

No D-Bus is used: the bus and the interfaces are fakes, and so is the clock.
"""
__version__ = '20261229'

import os
import sys
import types
import itertools

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod  # noqa: E402
from xwaykeyz.lib.window_context import NO_CONTEXT_WAS_ERROR  # noqa: E402

OWN         = 'app.toshy.GnomeWindowInfo'
XREMAP      = 'com.k0kubun.Xremap'
WINDOWSEXT  = 'org.gnome.Shell.Extensions.WindowsExt'
FOCUSED     = 'org.gnome.shell.extensions.FocusedWindow'
PROPERTIES  = 'org.freedesktop.DBus.Properties'
EXTENSIONS  = 'org.gnome.Shell.Extensions'
LOCKSCREEN  = 'org.gnome.ScreenSaver'

XREMAP_REPLY = '{"wm_class": "org.gnome.Nautilus", "title": "Home"}'


class FakeDBusException(Exception):
    """In place of dbus.exceptions.DBusException"""

    def __init__(self, text, name='org.freedesktop.DBus.Error.UnknownMethod'):
        super().__init__(text)
        self.name = name

    def get_dbus_name(self):
        return self.name


NO_REPLY = FakeDBusException('Did not receive a reply', 'org.freedesktop.DBus.Error.NoReply')


def context(wm_class, wm_name):
    return {'wm_class': wm_class, 'wm_name': wm_name, 'wndw_ctxt_error': False}


def own_reply(keyboard='window'):
    return {'class': 'org.gnome.Nautilus', 'title': 'Documents', 'keyboard': keyboard}


class FakeInterface:
    """One interface of the shell: a method answers from bench.answers, or fails without one
    or with the exception that is there."""

    def __init__(self, bench, proxy, name):
        self.bench, self.proxy, self.name = bench, proxy, name

    def __getattr__(self, method):
        def call(*args, timeout=None):
            self.bench.calls.append(self.name)
            self.bench.timeouts[self.name] = timeout
            self.bench.requests[self.name] = (*self.proxy, method, *args)
            answer = self.bench.answers.get(self.name)
            if isinstance(answer, Exception):
                raise answer
            if answer is None:
                raise FakeDBusException('Object does not exist at path')
            return answer
        return call


class Bench:
    def __init__(self, monkeypatch):
        self.answers    = {PROPERTIES: False, EXTENSIONS: {'state': 2.0}}
        self.calls      = []        # interface names, in the order they were asked
        self.timeouts   = {}        # interface name -> seconds given with its last call
        self.requests   = {}        # interface name -> what its last call was addressed to:
                                    # bus name, object path, introspect, method, arguments
        self.lines      = []        # (level, text), without the debug lines
        self.now        = 700.0

        fake_dbus = types.ModuleType('dbus')
        fake_exceptions = types.ModuleType('dbus.exceptions')
        fake_exceptions.DBusException = FakeDBusException
        fake_dbus.exceptions = fake_exceptions
        fake_dbus.SessionBus = lambda: self
        fake_dbus.Interface = lambda proxy, name: FakeInterface(self, proxy, name)
        monkeypatch.setitem(sys.modules, 'dbus', fake_dbus)
        monkeypatch.setitem(sys.modules, 'dbus.exceptions', fake_exceptions)
        monkeypatch.setattr(wc_mod, 'dbus', fake_dbus)
        monkeypatch.setattr(wc_mod, 'time', types.SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(wc_mod, 'debug', lambda *args, **kwargs: None)
        for level in ('info', 'warn', 'error'):
            monkeypatch.setattr(wc_mod, level, self.recorder(level))
        self.provider = wc_mod.Wl_GNOME_WindowContext()

    def recorder(self, level):
        return lambda *args, **kwargs: self.lines.append((level, ' '.join(map(str, args))))

    def get_object(self, bus_name, object_path, introspect=True):
        return bus_name, object_path, introspect

    def ask(self):
        """One query: its context, and the interfaces it asked."""
        self.calls = []
        return self.provider.get_window_context(), self.calls

    def blocks(self):
        """How many error blocks about no extension answering were shown."""
        return sum('No compatible GNOME Shell extension' in text for _, text in self.lines)


@pytest.fixture
def bench(monkeypatch):
    return Bench(monkeypatch)


@pytest.mark.parametrize('keyboard, expected', [
    ('window',      context('org.gnome.Nautilus', 'Documents')),
    ('overview',    context('gnome-shell-overview', 'gnome-shell-overview')),
    ('dialog',      context('gnome-shell-dialog', 'gnome-shell-dialog')),
    ('menu',        context('gnome-shell-menu', 'gnome-shell-menu')),
    ('notification', context('gnome-shell-notification', 'gnome-shell-notification')),
    ('shell',       context('org.gnome.Nautilus', 'Documents')),
    ('lectern',     context('org.gnome.Nautilus', 'Documents')),     # a later extension's value
])
def test_one_call_answers_all(bench, keyboard, expected):
    """'OverviewActive' is true here and not read: the extension's word counts."""
    bench.answers.update({OWN: own_reply(keyboard), XREMAP: XREMAP_REPLY, PROPERTIES: True})
    assert bench.ask() == (expected, [OWN])


def test_what_is_called_and_how_long_it_may_take(bench):
    """Nothing answers here, so the state of the extension and of the lock screen are asked too."""
    bench.ask()
    shell = 'org.gnome.Shell'
    assert bench.requests[OWN] == (shell, '/app/toshy/GnomeWindowInfo', False, 'GetWindowInfo')
    assert bench.requests[LOCKSCREEN] == (shell, '/org/gnome/ScreenSaver', False, 'GetActive')
    assert bench.requests[EXTENSIONS] == (shell, '/org/gnome/Shell', True, 'GetExtensionInfo',
                                          'window-info@toshy.app')
    for interface in (OWN, LOCKSCREEN, EXTENSIONS):
        assert bench.timeouts[interface] == 1.0, interface


@pytest.mark.parametrize('no_owner', [
    {'keyboard': ''}, {}, {'keyboard': 7}, {'keyboard': ['overview']}, {'keyboard': None}])
@pytest.mark.parametrize('overview_active, expected', [
    (True,          context('gnome-shell-overview', 'gnome-shell-overview')),
    (False,         context('kitty', 'top')),
    (None,          context('kitty', 'top')),       # a shell without the property
])
def test_without_keyboard_the_shell_is_asked(bench, no_owner, overview_active, expected):
    bench.answers.update({OWN: dict({'class': 'kitty', 'title': 'top'}, **no_owner),
                          XREMAP: XREMAP_REPLY, PROPERTIES: overview_active})
    assert bench.ask() == (expected, [OWN, PROPERTIES])


@pytest.mark.parametrize('reply, expected', [
    ({'class': 'kitty', 'keyboard': 'window'},  context('kitty', '')),      # title not readable
    ({'title': 'top', 'keyboard': 'dialog'},    context('gnome-shell-dialog', 'gnome-shell-dialog')),
    ({'keyboard': 'shell'},                     context('', '')),
    ({'class': 7, 'title': ['top'], 'keyboard': 'window'},      context('', '')),
    ({'class': 'kitty', 'title': None, 'keyboard': 'window'},   context('kitty', '')),
])
def test_missing_and_wrong_values(bench, reply, expected):
    bench.answers[OWN] = reply
    assert bench.ask() == (expected, [OWN])


def test_back_to_own_extension_while_another_answers(bench):
    others = context('org.gnome.Nautilus', 'Home')
    bench.answers.update({OWN: own_reply(), XREMAP: XREMAP_REPLY})
    bench.ask()
    del bench.answers[OWN]
    assert bench.ask() == (others, [OWN, PROPERTIES, XREMAP, EXTENSIONS])
    bench.answers[OWN] = own_reply('dialog')
    for step in (0.0, 0.4, 2.5):                        # 2.9 s in all: not asked yet
        bench.now += step
        assert bench.ask() == (others, [PROPERTIES, XREMAP])
    bench.now += 0.1
    assert bench.ask() == (context('gnome-shell-dialog', 'gnome-shell-dialog'), [OWN])
    assert bench.ask()[1] == [OWN]                      # and stays with it
    assert [level for level, _ in bench.lines] == ['info', 'warn', 'info']
    assert "'window-info@toshy.app' stopped answering" in bench.lines[1][1]
    assert "it is switched off. Using 'xremap@k0kubun.com' until it answers" in bench.lines[1][1]


def test_never_there_costs_one_failed_call_in_a_while(bench):
    bench.answers[XREMAP] = XREMAP_REPLY
    asked = []
    for step in (0.0, 0.2, 1.7, 1.2, 0.1, 9.0, 0.3):    # at 0, 0.2, 1.9, 3.1, 3.2, 12.2, 12.5 s
        bench.now += step
        asked.append(OWN in bench.ask()[1])
    assert asked == [True, False, False, True, False, True, False]
    assert bench.lines == []


def test_overview_without_own_extension(bench):
    """The shell's own property still tells of the overview."""
    bench.answers.update({PROPERTIES: True, XREMAP: XREMAP_REPLY})
    overview = context('gnome-shell-overview', 'gnome-shell-overview')
    assert bench.ask() == (overview, [OWN, PROPERTIES])
    assert bench.ask() == (overview, [PROPERTIES])


def test_nothing_answers_then_own_extension_at_once(bench):
    """As at an unlock: no pause, since keys pass through until something answers."""
    for _ in range(3):
        result, calls = bench.ask()
        assert result == NO_CONTEXT_WAS_ERROR
        assert calls[0] == OWN and {XREMAP, WINDOWSEXT, FOCUSED} < set(calls)
    bench.answers[OWN] = own_reply()
    assert bench.ask() == (context('org.gnome.Nautilus', 'Documents'), [OWN])


def test_no_takeover_line_after_everything_failed(bench):
    """As after an unlock where only the other extension comes back: the error block has told
    already that Toshy's own doesn't answer."""
    bench.answers[OWN] = own_reply()
    bench.ask()
    del bench.answers[OWN]
    bench.ask()
    bench.answers[XREMAP] = XREMAP_REPLY
    assert bench.ask()[0] == context('org.gnome.Nautilus', 'Home')
    assert [text for level, text in bench.lines if level == 'warn'] == []
    bench.now += 3.1
    bench.answers[OWN] = own_reply()
    bench.ask()
    assert len([text for level, text in bench.lines if level == 'info']) == 2   # in use again


def test_no_reply_ends_the_query(bench):
    """The others run in the same shell, so they are not waited for as well. Toshy's own is asked
    again at the next key, and when it is gone for good, the others take over."""
    bench.answers.update({OWN: own_reply(), XREMAP: XREMAP_REPLY})
    bench.ask()
    bench.answers[OWN] = NO_REPLY
    for _ in range(3):
        assert bench.ask() == (NO_CONTEXT_WAS_ERROR, [OWN])
    assert bench.blocks() == 0
    bench.answers[OWN] = own_reply('notification')
    assert bench.ask()[0] == context('gnome-shell-notification', 'gnome-shell-notification')
    del bench.answers[OWN]
    assert bench.ask()[0] == context('org.gnome.Nautilus', 'Home')


def test_no_error_block_while_locked(bench):
    bench.answers.update({OWN: own_reply(), LOCKSCREEN: True})
    bench.ask()
    del bench.answers[OWN]
    for _ in range(60):
        assert bench.ask()[0] == NO_CONTEXT_WAS_ERROR
    assert bench.blocks() == 0
    bench.answers[LOCKSCREEN] = False           # unlocked, and still nothing answers
    bench.ask()
    assert bench.blocks() == 1


# Seconds between keys: bursts, a pause, a longer one, and a repeat out of order
RHYTHM = (0.2, 0.1, 7.3, 0.1, 41.0, 0.3, 0.2, 118.5, 3.7, 0.1)


def type_for(bench, seconds):
    """Press keys in that rhythm for so long; at which seconds the error block was shown."""
    start, shown = bench.now, []
    for pause in itertools.cycle(RHYTHM):
        if bench.now + pause - start > seconds:
            return shown
        bench.now += pause
        before = bench.blocks()
        assert bench.ask()[0] == NO_CONTEXT_WAS_ERROR
        shown += [bench.now - start] * (bench.blocks() - before)


def test_error_block_once_then_a_reminder(bench):
    """As when the password is typed while the shell doesn't tell of the lock. The lock state is
    asked for only when a block is due."""
    bench.answers[LOCKSCREEN] = False
    first, second, third = type_for(bench, 1500)
    assert first == pytest.approx(RHYTHM[0])
    longest = max(RHYTHM)                           # to the first key after the ten minutes
    assert 600 <= second - first <= 600 + longest and 600 <= third - second <= 600 + longest
    shown_at = bench.provider.all_failed_shown_at
    for now, asked in ((599.9, False), (600.0, True), (600.1, False)):
        bench.now = shown_at + now
        assert (LOCKSCREEN in bench.ask()[1]) == asked
    assert bench.blocks() == 4


@pytest.mark.parametrize('interface, reply', [(OWN, own_reply()), (XREMAP, XREMAP_REPLY)])
def test_each_outage_has_its_block(bench, interface, reply):
    """An answer from any extension ends the outage, however short the time since the block."""
    for keys in (3, 1, 40, 2):
        before = bench.blocks()
        for _ in range(keys):
            bench.now += 0.3
            bench.ask()
        assert bench.blocks() == before + 1
        bench.answers[interface] = reply
        assert not bench.ask()[0]['wndw_ctxt_error']
        del bench.answers[interface]


def test_overview_and_missing_reply_do_not_end_the_outage(bench):
    bench.ask()
    bench.answers[PROPERTIES] = True
    assert bench.ask()[0]['wm_class'] == 'gnome-shell-overview'
    bench.answers.update({PROPERTIES: False, OWN: NO_REPLY})
    bench.now += 4
    assert bench.ask() == (NO_CONTEXT_WAS_ERROR, [OWN])
    del bench.answers[OWN]
    bench.ask()
    assert bench.blocks() == 1


def test_no_reminder_while_locked(bench):
    """Locked while no extension answers: a due reminder waits for the unlock."""
    assert len(type_for(bench, 300)) == 1
    bench.answers[LOCKSCREEN] = True
    assert type_for(bench, 2000) == []
    bench.answers[LOCKSCREEN] = False
    assert type_for(bench, 400) == pytest.approx([RHYTHM[0]])


@pytest.mark.parametrize('no_state', [None, NO_REPLY])
def test_error_block_when_lock_state_is_unknown(bench, no_state):
    bench.answers[LOCKSCREEN] = no_state
    assert LOCKSCREEN in bench.ask()[1]
    assert bench.blocks() == 1
    assert type_for(bench, 400) == []
    assert LOCKSCREEN not in bench.calls            # and it is not asked again at each key


@pytest.mark.parametrize('ext_info, words', [
    ({'state': 1.0}, 'does not answer'), ({'state': 2.0}, 'switched off'),
    ({'state': 3.0}, 'failed to load'), ({'state': 4.0}, 'does not support this GNOME version'),
    ({'state': 6.0}, 'not switched on'), ({'state': 98.0}, 'state 98.0'),
    ({}, 'not installed'), ({'state': 'odd'}, 'does not tell'), ({'uuid': 'x'}, 'does not tell'),
    ({'state': float('inf')}, 'does not tell'), (['state'], 'does not tell'),
    (None, 'does not tell'), (NO_REPLY, 'does not tell'),
])
def test_reason_in_the_error_lines(bench, ext_info, words):
    bench.answers[EXTENSIONS] = ext_info
    assert bench.ask()[0] == NO_CONTEXT_WAS_ERROR
    [reason] = [line for _, text in bench.lines for line in text.splitlines()
                if 'comes with Toshy' in line]
    assert words in reason
    assert ('or the screen is locked' in reason) == (words == 'switched off')


@pytest.mark.parametrize('reply', ['text', 7, ['class', 'title'], True, ()])
def test_unusable_reply_counts_as_no_answer(bench, reply):
    bench.answers.update({OWN: reply, XREMAP: XREMAP_REPLY})
    assert bench.ask()[0] == context('org.gnome.Nautilus', 'Home')

# End of file #
