"""
tests/test_cutefish_window_context.py

The window context provider for Cutefish 1.0 (Wl_Cutefish_WindowContext). It asks the compositor's
debug service on D-Bus ('org.cutefish.WindowDebug1', 'ListWindows', a list of windows as JSON) at
each query and takes the active window. The service may change without notice, so any answer but
the form known gives no context, never a guess or an earlier window; the log says what is wrong
once per outage, without window titles, and once when it works again.

Most tests use a fake bus and a fake clock. The last ones use a private 'dbus-daemon' and a child
that owns the service's name without ever answering; they are skipped where that program or
dbus-python is missing. The session bus of the machine is never used.
"""
__version__ = '20261229'

import os
import sys
import json
import time
import types
import shutil
import tempfile
import subprocess

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod  # noqa: E402

PROVIDER    = wc_mod.Wl_Cutefish_WindowContext
SERVICE     = 'org.cutefish.WindowDebug1'
OBJECT_PATH = '/org/cutefish/WindowDebug1'
NO_CONTEXT  = {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': True}
ERROR_NAMES = 'org.freedesktop.DBus.Error.'
SECRET      = 'Letter to the bank'      # a window title: must never reach a line about a problem


class FakeDBusException(Exception):
    def __init__(self, name=None, text=f'about {SECRET}'):
        super().__init__(text)
        self._name = name

    def get_dbus_name(self):
        return self._name


def window(app_id='cutefish-terminal', title='Terminal', active=False, **changes):
    """One window as Cutefish's compositor describes it (the parts that matter, and a few more)."""
    entry = {'id': '7', 'appId': app_id, 'title': title, 'active': active, 'visible': True,
             'role': 'normal', 'popup': False, 'bounds': [10, 40, 800, 600], 'surfaces': []}
    entry.update(changes)
    return entry


def without(entry, *keys):
    return {key: value for key, value in entry.items() if key not in keys}


DESKTOP     = window('', 'Desktop', role='desktop')
PANEL       = window('cutefish-statusbar', '', role='panel')
EDITOR      = window('org.gnome.TextEditor', SECRET)
TERMINAL    = window(active=True)


def context(wm_class, wm_name):
    return {'wm_class': wm_class, 'wm_name': wm_name, 'wndw_ctxt_error': False}


class Bench:
    """The provider on a fake bus, whose next answer is 'answer' (an exception is raised)."""

    def __init__(self, monkeypatch):
        self.answer     = json.dumps([DESKTOP, PANEL, EDITOR, TERMINAL])
        self.calls      = []        # (address and method, timeout)
        self.lines      = []        # (level, text), without the debug lines
        self.now        = 700.0

        fake_dbus = types.ModuleType('dbus')
        fake_exceptions = types.ModuleType('dbus.exceptions')
        fake_exceptions.DBusException = FakeDBusException
        fake_dbus.exceptions = fake_exceptions
        fake_dbus.SessionBus = lambda: self
        monkeypatch.setitem(sys.modules, 'dbus', fake_dbus)
        monkeypatch.setitem(sys.modules, 'dbus.exceptions', fake_exceptions)
        monkeypatch.setattr(wc_mod, 'dbus', fake_dbus)
        monkeypatch.setattr(wc_mod, 'time', types.SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(wc_mod, 'debug', lambda *args, **kwargs: None)
        for level in ('info', 'warn', 'error'):
            monkeypatch.setattr(wc_mod, level, self.recorder(level))
        self.provider = PROVIDER()

    def recorder(self, level):
        return lambda *args, **kwargs: self.lines.append((level, ' '.join(map(str, args))))

    def get_object(self, bus_name, object_path):
        return bus_name, object_path

    def call_blocking(self, bus_name, object_path, interface, method, signature, args, timeout=None):
        self.calls.append(((bus_name, object_path, interface, method, signature, tuple(args)), timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def ask(self, *answer):
        if answer:
            self.answer = answer[0] if isinstance(answer[0], (str, Exception)) else json.dumps(answer[0])
        return self.provider.get_window_context()

    def levels(self):
        return [level for level, _ in self.lines]


@pytest.fixture
def bench(monkeypatch):
    return Bench(monkeypatch)


def test_registered_environments():
    registry = wc_mod.WindowContextProviderInterface._environment_registry
    for name in ('cutefish-compositor', 'cutefish-compos', 'cutefish'):
        assert registry[('wayland', name)] is PROVIDER
        assert ('x11', name) not in registry
    # The earlier Cutefish ran KWin
    assert registry[('x11', None)] is wc_mod.Xorg_WindowContext
    assert registry[('wayland', 'kwin_wayland')] is wc_mod.Wl_KWin_WindowContext


def test_active_window_is_taken_and_followed(bench):
    assert bench.ask() == context('cutefish-terminal', 'Terminal')
    changed = dict(EDITOR, active=True)
    assert bench.ask([DESKTOP, changed, dict(TERMINAL, active=False)]) == context('org.gnome.TextEditor', SECRET)
    assert bench.ask([dict(changed, title='Söndag 🐟\n')]) == context('org.gnome.TextEditor', 'Söndag 🐟\n')
    assert bench.ask([window('', '', active=True)]) == context('', '')
    assert bench.lines == []


def test_only_list_windows_is_called_with_a_time_limit(bench):
    bench.ask()
    bench.ask('nonsense')
    bench.ask([DESKTOP])
    assert {call for call, _ in bench.calls} == {
        (SERVICE, OBJECT_PATH, SERVICE, 'ListWindows', '', ())}
    assert len(bench.calls) == 3
    assert all(timeout is not None and 0 < timeout <= 0.5 for _, timeout in bench.calls)


@pytest.mark.parametrize('windows', [[], [DESKTOP], [PANEL, DESKTOP, EDITOR]],
                         ids=['no windows', 'bare desktop', 'several inactive'])
def test_no_active_window_is_no_error(bench, windows):
    bench.ask()
    answer = bench.ask(windows)
    assert answer == context('cutefish-no-active-window', 'cutefish-no-active-window')
    assert bench.lines == []


UNKNOWN_FORMS = {
    'empty text':               '',
    'not JSON':                 'ListWindows is gone',
    'cut off':                  json.dumps([DESKTOP, dict(EDITOR, active=True)])[:-9],
    'nested too deeply':        '[' * 200000,
    'null':                     'null',
    'an object':                {'windows': [dict(EDITOR, active=True)]},
    'a number':                 '42',
    'a list in a list':         [[TERMINAL]],
    'a text among windows':     [TERMINAL, SECRET],
    'null among windows':       [None, TERMINAL],
    'active renamed':           [without(EDITOR, 'active'), dict(without(TERMINAL, 'active'), focused=True)],
    'active a number':          [dict(EDITOR, active=1)],
    'active a text':            [DESKTOP, dict(EDITOR, active='true')],
    'active null once':         [TERMINAL, dict(EDITOR, active=None)],
    'two active':               [dict(EDITOR, active=True), DESKTOP, TERMINAL],
    'all three active':         [dict(EDITOR, active=True), TERMINAL, dict(PANEL, active=True)],
    'no appId':                 [without(dict(EDITOR, active=True), 'appId')],
    'no title':                 [DESKTOP, without(TERMINAL, 'title')],
    'appId null':               [dict(EDITOR, active=True, appId=None)],
    'appId a list':             [dict(EDITOR, active=True, appId=[SECRET])],
    'title a number':           [dict(TERMINAL, title=3), PANEL],
    'title an object':          [dict(TERMINAL, title={'text': SECRET})],
}


@pytest.mark.parametrize('answer', list(UNKNOWN_FORMS.values()), ids=list(UNKNOWN_FORMS))
def test_unknown_form_gives_no_context_and_one_line(bench, answer):
    bench.ask()                 # an earlier window, which must not live on
    for _ in range(4):
        assert bench.ask(answer) == NO_CONTEXT
    assert bench.levels() == ['error']
    assert 'the debug service answered in an unknown form' in bench.lines[0][1]
    assert SECRET not in bench.lines[0][1]
    assert len(bench.calls) == 5        # an answer in time needs no back-off
    assert bench.ask([TERMINAL]) == context('cutefish-terminal', 'Terminal')
    bench.ask([DESKTOP])
    assert bench.levels() == ['error', 'info']
    assert 'works again' in bench.lines[1][1]


def test_control_characters_in_a_title(bench):
    answer = json.dumps([dict(DESKTOP, title='one#two'), dict(EDITOR, title='three', active=False), TERMINAL])
    for character in ('\t', '\n', '\x01'):
        assert bench.ask(answer.replace('#', character)) == context('cutefish-terminal', 'Terminal')
    assert bench.lines == []


@pytest.mark.parametrize('answer', [None, 7, b'[]', ['[]']], ids=['nothing', 'number', 'bytes', 'list'])
def test_answer_that_is_no_text(bench, monkeypatch, answer):
    monkeypatch.setattr(bench, 'call_blocking', lambda *args, **kwargs: answer)
    assert bench.provider.get_window_context() == NO_CONTEXT
    assert bench.levels() == ['error']


def test_answer_at_and_past_the_longest(bench, monkeypatch):
    text = json.dumps([DESKTOP, TERMINAL])
    monkeypatch.setattr(PROVIDER, 'MAX_ANSWER_CHARS', len(text))
    assert bench.ask(text) == context('cutefish-terminal', 'Terminal')
    assert bench.ask(text + ' ') == NO_CONTEXT
    assert f'more than {len(text)} characters' in bench.lines[0][1]


def test_half_a_character_pair_can_be_printed(bench):
    answer = bench.ask('[{"active": true, "appId": "app\\udc80", "title": "fish \\ud83d \\ud83d\\udc1f"}]')
    assert answer == context('app?', 'fish ? 🐟')


def test_service_gone_and_replaced(bench):
    bench.ask()
    for name in ('ServiceUnknown', 'NameHasNoOwner', 'ServiceUnknown'):
        assert bench.ask(FakeDBusException(ERROR_NAMES + name)) == NO_CONTEXT
    assert bench.levels() == ['error']
    assert 'not on the session bus' in bench.lines[0][1]
    # The new compositor answers at the next key: no back-off, no object of the old one
    assert bench.ask([dict(EDITOR, active=True)]) == context('org.gnome.TextEditor', SECRET)
    assert bench.levels() == ['error', 'info']
    bench.ask(FakeDBusException(ERROR_NAMES + 'ServiceUnknown'))
    assert bench.levels() == ['error', 'info', 'error']      # the next outage has its own line


def test_no_answer_backs_off(bench):
    bench.ask()
    assert bench.ask(FakeDBusException(ERROR_NAMES + 'NoReply')) == NO_CONTEXT
    asked = len(bench.calls)
    bench.answer = json.dumps([TERMINAL])
    for step in (0.0, 0.3, 0.6):
        bench.now += step
        assert bench.ask() == NO_CONTEXT
    assert len(bench.calls) == asked
    bench.now += 0.2
    assert bench.ask() == context('cutefish-terminal', 'Terminal')
    assert bench.levels() == ['error', 'info']


def test_changing_problems_have_one_line_each(bench):
    problems = [FakeDBusException(ERROR_NAMES + 'ServiceUnknown'), 'nonsense',
                FakeDBusException(ERROR_NAMES + 'UnknownMethod'), FakeDBusException(None),
                FakeDBusException(ERROR_NAMES + 'ServiceUnknown'), '{}', 'nonsense']
    for problem in problems + problems[::-1]:
        assert bench.ask(problem) == NO_CONTEXT
    assert bench.levels() == ['error'] * 3
    assert not any(SECRET in text for _, text in bench.lines)


# ---- on a private bus ----

HUNG_SERVICE = """
import sys, time, dbus
bus = dbus.bus.BusConnection(sys.argv[1])
bus.request_name('org.cutefish.WindowDebug1')
print('ready', flush=True)
time.sleep(60)
"""


@pytest.fixture
def private_bus(monkeypatch, tmp_path):
    dbus = pytest.importorskip('dbus')
    if not shutil.which('dbus-daemon'):
        pytest.skip("no 'dbus-daemon' here")
    # A session bus without service files, so nothing can be started through it
    # Its socket gets a folder of its own: the path of 'tmp_path' can be too long for one
    socket_dir = tempfile.mkdtemp(prefix='bus-')
    config = f'<busconfig><type>session</type><listen>unix:dir={socket_dir}</listen>' \
             '<policy context="default"><allow user="*"/><allow send_destination="*" eavesdrop="true"/>' \
             '<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>'
    config_path = tmp_path / 'private_bus.conf'
    config_path.write_text(config)
    children = [subprocess.Popen(['dbus-daemon', f'--config-file={config_path}', '--nofork',
                                  '--print-address'], stdout=subprocess.PIPE, universal_newlines=True)]
    bus = None
    try:
        address = children[0].stdout.readline().strip()
        assert address, 'the private bus did not start'
        bus = dbus.bus.BusConnection(address)
        bus.set_exit_on_disconnect(False)
        lines = []
        for level in ('info', 'error'):
            monkeypatch.setattr(wc_mod, level, lambda text, level=level: lines.append((level, text)))
        provider = PROVIDER.__new__(PROVIDER)
        provider.DBusException = dbus.exceptions.DBusException
        provider.session_bus = bus
        provider.init_query_state()

        def start_hung_service():
            child = subprocess.Popen([sys.executable, '-c', HUNG_SERVICE, address],
                                     stdout=subprocess.PIPE, universal_newlines=True)
            children.append(child)
            assert child.stdout.readline().strip() == 'ready'
            return child
        yield types.SimpleNamespace(provider=provider, lines=lines, start_hung_service=start_hung_service)
    finally:
        if bus is not None:
            bus.close()
        for child in reversed(children):
            child.kill()
            child.wait(10)
            child.stdout.close()
        shutil.rmtree(socket_dir)


def test_real_bus_without_the_service(private_bus):
    for _ in range(3):
        assert private_bus.provider.get_window_context() == NO_CONTEXT
    assert [level for level, _ in private_bus.lines] == ['error']
    assert 'not on the session bus' in private_bus.lines[0][1]


def test_real_bus_with_a_hung_service(private_bus):
    private_bus.start_hung_service()
    start = time.monotonic()
    for _ in range(5):
        assert private_bus.provider.get_window_context() == NO_CONTEXT
    waited = time.monotonic() - start
    assert 0.1 < waited < 2         # one time limit, not five, and not the 25 s of libdbus
    assert [level for level, _ in private_bus.lines] == ['error']
    assert 'gave no answer' in private_bus.lines[0][1]

# End of file #
