"""
tests/test_gnome_own_extension.py

The GNOME window context provider with Toshy's own shell extension, 'window-info@toshy.app':

- It is asked first, with one D-Bus call; while it answers, nothing else is asked.
- Its 'keyboard' value gives the overview and the shell's dialogs a class of their own.
- When it doesn't answer, the provider goes on as without it. While another extension answers,
  it is asked again after OWN_EXT_RETRY_SECONDS and then used again, although the other one
  still works. While nothing answers, it is asked at each query.
- The log tells when it is used, when another one takes over, and why it doesn't answer.

No D-Bus is used: the bus and the interfaces are fakes, and so is the clock.
"""
__version__ = '20261229'

import os
import sys
import types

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

XREMAP_REPLY = '{"wm_class": "org.gnome.Nautilus", "title": "Home"}'


class FakeDBusException(Exception):
    """In place of dbus.exceptions.DBusException"""


def context(wm_class, wm_name):
    return {'wm_class': wm_class, 'wm_name': wm_name, 'wndw_ctxt_error': False}


def own_reply(keyboard='window'):
    return {'class': 'org.gnome.Nautilus', 'title': 'Documents', 'keyboard': keyboard}


class FakeInterface:
    """One interface of the shell: a method answers from bench.answers, or fails without one."""

    def __init__(self, bench, name):
        self.bench, self.name = bench, name

    def __getattr__(self, method):
        def call(*args):
            self.bench.calls.append(self.name)
            answer = self.bench.answers.get(self.name)
            if answer is None:
                raise FakeDBusException('Object does not exist at path')
            return answer
        return call


class Bench:
    def __init__(self, monkeypatch):
        self.answers    = {PROPERTIES: False, EXTENSIONS: {'state': 2.0}}
        self.calls      = []        # interface names, in the order they were asked
        self.lines      = []        # (level, text), without the debug lines
        self.now        = 700.0

        fake_dbus = types.ModuleType('dbus')
        fake_exceptions = types.ModuleType('dbus.exceptions')
        fake_exceptions.DBusException = FakeDBusException
        fake_dbus.exceptions = fake_exceptions
        fake_dbus.SessionBus = lambda: self
        fake_dbus.Interface = lambda proxy, name: FakeInterface(self, name)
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
        return object()

    def ask(self):
        """One query: its context, and the interfaces it asked."""
        self.calls = []
        return self.provider.get_window_context(), self.calls


@pytest.fixture
def bench(monkeypatch):
    return Bench(monkeypatch)


@pytest.mark.parametrize('keyboard, expected', [
    ('window',      context('org.gnome.Nautilus', 'Documents')),
    ('overview',    context('gnome-shell-overview', 'gnome-shell-overview')),
    ('dialog',      context('gnome-shell-dialog', 'gnome-shell-dialog')),
    ('menu',        context('org.gnome.Nautilus', 'Documents')),
    ('shell',       context('org.gnome.Nautilus', 'Documents')),
    ('',            context('org.gnome.Nautilus', 'Documents')),
    ('lectern',     context('org.gnome.Nautilus', 'Documents')),     # a later extension's value
])
def test_one_call_answers_all(bench, keyboard, expected):
    bench.answers.update({OWN: own_reply(keyboard), XREMAP: XREMAP_REPLY})
    assert bench.ask() == (expected, [OWN])


@pytest.mark.parametrize('reply, expected', [
    ({'class': 'kitty', 'keyboard': 'window'},  context('kitty', '')),      # title not readable
    ({'class': 'kitty', 'title': 'top'},        context('kitty', 'top')),
    ({'title': 'top', 'keyboard': 'dialog'},    context('gnome-shell-dialog', 'gnome-shell-dialog')),
    ({},                                        context('', '')),
])
def test_missing_keys(bench, reply, expected):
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
    assert "Using 'xremap@k0kubun.com' until it answers" in bench.lines[1][1]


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


@pytest.mark.parametrize('ext_info, words', [
    ({'state': 1.0}, 'does not answer'), ({'state': 2.0}, 'switched off'),
    ({'state': 3.0}, 'failed to load'), ({'state': 4.0}, 'does not support this GNOME version'),
    ({'state': 6.0}, 'not switched on'), ({'state': 98.0}, 'state 98.0'),
    ({}, 'not installed'), ({'state': 'odd'}, 'does not tell'), ({'uuid': 'x'}, 'does not tell'),
    (None, 'does not tell'),
])
def test_reason_in_the_error_lines(bench, ext_info, words):
    bench.answers[EXTENSIONS] = ext_info
    assert bench.ask()[0] == NO_CONTEXT_WAS_ERROR
    [reason] = [line for _, text in bench.lines for line in text.splitlines()
                if 'comes with Toshy' in line]
    assert words in reason


@pytest.mark.parametrize('reply', ['text', 7, ['class', 'title']])
def test_unusable_reply_counts_as_no_answer(bench, reply):
    bench.answers.update({OWN: reply, XREMAP: XREMAP_REPLY})
    assert bench.ask()[0] == context('org.gnome.Nautilus', 'Home')

# End of file #
