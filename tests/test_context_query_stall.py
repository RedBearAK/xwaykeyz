"""Tests for the timing, slow-query log and D-Bus deadline of window context queries.
xwaykeyz/tests/test_context_query_stall.py

Every key press asks the window context provider for the focused window, on
the event loop, so the keyboard is not read while the query waits.
ContextQueryWatch (lib/key_context.py) times each query, logs slow ones at
most once per 10 s per provider (the next line counts the ones left out and
gives the longest), and gives a key whose query got no answer the last known
window context for a while, then the error context. DBusQueryMixin.dbus_call
(lib/window_context.py) puts a deadline on each D-Bus call and backs off after
a call without an answer.

No D-Bus, no sockets and no sleeping: providers are built without their
constructors and given fake interfaces, and the watch and the D-Bus helper get
a fake clock that the fakes move forward by the time a call 'takes'.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib import key_context as kc_mod
from xwaykeyz.lib.key_context import ContextQueryWatch
from xwaykeyz.lib.window_context import (
    NO_CONTEXT_WAS_ERROR,
    ContextQueryTimeout,
    DBusQueryMixin,
)

NO_REPLY        = 'org.freedesktop.DBus.Error.NoReply'
SERVICE_UNKNOWN = 'org.freedesktop.DBus.Error.ServiceUnknown'


class FakeClock:
    def __init__(self):
        self.now = 5000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeDBusError(Exception):
    """Stands in for dbus.exceptions.DBusException, with its get_dbus_name()."""
    def __init__(self, name, text='fake D-Bus error'):
        super().__init__(text)
        self._name = name

    def get_dbus_name(self):
        return self._name


class FakeMethod:
    """
    One D-Bus method of a fake interface. Each call takes the next step from
    the script: ('answer', reply, seconds), ('no reply', seconds) or
    ('error', dbus_name). The fake clock moves by the seconds the call takes,
    but a call without an answer takes at most the timeout it was given, as
    libdbus's does.
    """
    def __init__(self, clock, name, script):
        self.clock      = clock
        self._method_name = name
        self.script     = list(script)
        self.timeouts   = []        # the timeout= of each call, None when not given

    def __call__(self, *args, timeout=None):
        self.timeouts.append(timeout)
        step = self.script.pop(0)
        if step[0] == 'answer':
            self.clock.advance(step[2])
            return step[1]
        if step[0] == 'no reply':
            waited = step[1] if timeout is None else min(step[1], timeout)
            self.clock.advance(waited)
            raise FakeDBusError(NO_REPLY, 'Did not receive a reply.')
        raise FakeDBusError(step[1])


class FakeInterface:
    def __init__(self, **methods):
        for name, method in methods.items():
            setattr(self, name, method)


class LineRecorder:
    def __init__(self):
        self.lines = []

    def __call__(self, *args, **kwargs):
        self.lines.append(' '.join(str(arg) for arg in args))


@pytest.fixture
def quiet_providers(monkeypatch):
    """The providers' own error/debug lines are not what these tests check."""
    for name in ('error', 'debug', 'info'):
        monkeypatch.setattr(wc_mod, name, lambda *args, **kwargs: None)


def make_watch(clock):
    recorder = LineRecorder()
    return ContextQueryWatch(clock=clock, log=recorder), recorder


def make_kwin(clock, script):
    provider = wc_mod.Wl_KWin_WindowContext.__new__(wc_mod.Wl_KWin_WindowContext)
    provider.DBusException      = FakeDBusError
    provider.wm_class           = None
    provider.wm_name            = None
    provider.res_name           = None
    provider.toshy_dbus_obj     = 'org.toshy.Plasma'
    provider.toshy_dbus_path    = '/org/toshy/Plasma'
    provider.dbus_clock         = clock
    provider.iface_toshy_svc    = FakeInterface(GetActiveWindow=FakeMethod(clock, 'GetActiveWindow', script))
    return provider


def kwin_reply(resource_class, caption):
    return {'resource_class': resource_class, 'caption': caption, 'resource_name': resource_class}


def make_cinnamon(clock, script):
    provider = wc_mod.Wl_Cinnamon_WindowContext.__new__(wc_mod.Wl_Cinnamon_WindowContext)
    provider.DBusException      = FakeDBusError
    provider.dbus_clock         = clock
    provider.iface_toshy_focused_wdw = FakeInterface(
        GetFocusedWindowInfo=FakeMethod(clock, 'GetFocusedWindowInfo', script))
    return provider


def make_gnome(clock, overview_script, focused_script):
    """GNOME with the overview property and the 'Focused Window D-Bus' extension only."""
    provider = wc_mod.Wl_GNOME_WindowContext.__new__(wc_mod.Wl_GNOME_WindowContext)
    provider.DBusException          = FakeDBusError
    provider.dbus_clock             = clock
    provider.overview_err_logged    = False
    provider.last_good_ext_uuid     = None
    provider.dbus_err_cnt           = 0
    provider.max_dbus_err_cnt       = 15
    provider.ext_uuid_focused_wdw   = 'focused-window-dbus@flexagoon.com'
    provider.iface_shell_props      = FakeInterface(Get=FakeMethod(clock, 'Get', overview_script))
    provider.iface_focused_wdw      = FakeInterface(Get=FakeMethod(clock, 'Get', focused_script))
    provider.GNOME_SHELL_EXTENSIONS = {
        provider.ext_uuid_focused_wdw: provider.get_wl_gnome_dbus_focused_wdw_context,
    }
    return provider


# ---------------------------------------------------------------------------
# The watch: timing and the slow-query line
# ---------------------------------------------------------------------------

def test_fast_query_logs_nothing(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [
        ('answer', kwin_reply('konsole', 'Shell'), 0.002),
        ('answer', kwin_reply('firefox', 'Mail'), 0.099),
        ('answer', kwin_reply('dolphin', 'Home'), 0.0004),
    ])
    contexts = [watch.query(provider) for _ in range(3)]
    assert [ctx['wm_class'] for ctx in contexts] == ['konsole', 'firefox', 'dolphin']
    assert recorder.lines == []
    assert provider.iface_toshy_svc.GetActiveWindow.timeouts == [0.25, 0.25, 0.25]


def test_slow_query_logs_once_with_provider_and_duration(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [('answer', kwin_reply('konsole', 'Shell'), 0.183)])
    ctx = watch.query(provider)
    assert ctx == {'wm_class': 'konsole', 'wm_name': 'Shell', 'wndw_ctxt_error': False}
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_KWin_WindowContext' took 183 ms; "
        "key events waited that long before they were read."]


def test_burst_of_slow_queries_is_rate_limited_with_count_and_longest(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    durations = [0.150, 0.120, 0.240, 0.004, 0.110, 0.131]
    provider = make_cinnamon(clock, [
        ('answer', '{"appClass": "gedit", "windowTitle": "Notes"}', seconds) for seconds in durations
    ] + [('answer', '{"appClass": "nemo", "windowTitle": "Home"}', 0.170)])
    for _ in durations:
        watch.query(provider)
        clock.advance(0.5)
    assert len(recorder.lines) == 1
    assert "took 150 ms" in recorder.lines[0]
    # Past the 10 s interval: one line, with the four slow ones left out (the fast one is not counted)
    clock.advance(10.0)
    watch.query(provider)
    assert len(recorder.lines) == 2
    assert recorder.lines[1] == (
        "CTX_QUERY: Window context query of 'Wl_Cinnamon_WindowContext' took 170 ms; "
        "key events waited that long before they were read. Also 4 slow queries since "
        "the last line (0 without an answer), the longest 240 ms.")


def test_rate_limit_is_per_provider(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    kwin = make_kwin(clock, [('answer', kwin_reply('konsole', 'Shell'), 0.300)] * 2)
    cinnamon = make_cinnamon(clock, [('answer', '{"appClass": "gedit", "windowTitle": "Notes"}', 0.140)])
    watch.query(kwin)
    watch.query(cinnamon)
    watch.query(kwin)
    assert len(recorder.lines) == 2
    assert "'Wl_KWin_WindowContext' took 300 ms" in recorder.lines[0]
    assert "'Wl_Cinnamon_WindowContext' took 140 ms" in recorder.lines[1]


# ---------------------------------------------------------------------------
# No answer: deadline, fallback, back-off, recovery
# ---------------------------------------------------------------------------

def test_timeout_uses_last_known_context_and_logs(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [
        ('answer', kwin_reply('konsole', 'Shell'), 0.001),
        ('no reply', 25.0),
    ])
    first = watch.query(provider)
    started = clock.now
    second = watch.query(provider)
    assert second == first == {'wm_class': 'konsole', 'wm_name': 'Shell', 'wndw_ctxt_error': False}
    # The call waited its 250 ms deadline, not libdbus's 25 s, and was not made a second time
    assert clock.now - started == pytest.approx(0.25)
    assert provider.iface_toshy_svc.GetActiveWindow.timeouts == [0.25, 0.25]
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_KWin_WindowContext' got no answer after "
        "250 ms; key events waited that long before they were read, and the key used the "
        "last known window context. (D-Bus method 'GetActiveWindow' got no answer within "
        "250 ms; not asked again for 1 s)"]


def test_timeout_without_known_context_passes_through(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [('no reply', 25.0)])
    assert watch.query(provider) == NO_CONTEXT_WAS_ERROR
    assert recorder.lines[0] == ("CTX_QUERY: No answer from 'Wl_KWin_WindowContext' and no "
                                 "window context is known from before; keys pass through "
                                 "unmapped until it answers again.")
    assert "the key used no window context (passed through unmapped)" in recorder.lines[1]
    assert len(recorder.lines) == 2


def test_timeout_backs_off_then_recovers(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [
        ('answer', kwin_reply('konsole', 'Shell'), 0.001),
        ('no reply', 25.0),
        ('answer', kwin_reply('firefox', 'Mail'), 0.002),
    ])
    method = provider.iface_toshy_svc.GetActiveWindow
    watch.query(provider)
    watch.query(provider)                       # no answer: back-off starts
    clock.advance(0.3)
    during = watch.query(provider)              # in the back-off: no call, no wait
    assert len(method.timeouts) == 2
    assert during['wm_class'] == 'konsole'
    clock.advance(0.8)
    after = watch.query(provider)               # back-off over: asked again, answered
    assert len(method.timeouts) == 3
    assert after == {'wm_class': 'firefox', 'wm_name': 'Mail', 'wndw_ctxt_error': False}
    assert len(recorder.lines) == 1             # the query in the back-off waited for nothing


def test_long_run_without_answer_falls_back_to_passthrough_then_recovers(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [('answer', kwin_reply('konsole', 'Shell'), 0.001)]
                                + [('no reply', 25.0)] * 5
                                + [('answer', kwin_reply('kate', 'Notes'), 0.003)])
    watch.query(provider)
    seen = []
    for gap in (0.0, 1.4, 2.2, 1.9, 3.0):        # irregular gaps, past the 1 s back-off each time
        clock.advance(gap)
        seen.append(watch.query(provider)['wndw_ctxt_error'])
    # The run started at the first of these queries; under 5 s the last window, then passthrough
    assert seen == [False, False, False, True, True]
    passthrough_lines = [line for line in recorder.lines if 'keys pass through unmapped' in line]
    assert passthrough_lines == ["CTX_QUERY: No answer from 'Wl_KWin_WindowContext' for 6 s, "
                                 "longer than the last known window context is used; keys pass "
                                 "through unmapped until it answers again."]
    clock.advance(1.2)
    assert watch.query(provider)['wm_class'] == 'kate'
    assert recorder.lines[-1] == ("CTX_QUERY: 'Wl_KWin_WindowContext' answers again, "
                                  "keys are mapped again.")


# ---------------------------------------------------------------------------
# Errors that are not a timeout keep their behaviour
# ---------------------------------------------------------------------------

class FakeProxy:
    """A proxy object as dbus.Interface uses it: get_dbus_method(member, interface)."""
    def __init__(self, methods):
        self.methods = methods

    def get_dbus_method(self, member, dbus_interface=None):
        return self.methods[member]


class FakeSessionBus:
    def __init__(self, proxy):
        self.proxy = proxy
        self.calls = []

    def get_object(self, bus_name, object_path, **kwargs):
        self.calls.append((bus_name, object_path, kwargs))
        return self.proxy


def test_stale_interface_is_refreshed_and_asked_again(quiet_providers):
    """The error the refresh was written for (2023-06-15, the service restarted
    under a new unique name) still gets the refresh and a second call."""
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [('error', SERVICE_UNKNOWN)])
    fresh = FakeMethod(clock, 'GetActiveWindow', [('answer', kwin_reply('okular', 'Paper'), 0.002)])
    provider.session_bus = FakeSessionBus(FakeProxy({'GetActiveWindow': fresh}))
    ctx = watch.query(provider)
    assert ctx == {'wm_class': 'okular', 'wm_name': 'Paper', 'wndw_ctxt_error': False}
    assert provider.session_bus.calls == [('org.toshy.Plasma', '/org/toshy/Plasma',
                                           {'introspect': False})]
    assert fresh.timeouts == [0.25]
    assert recorder.lines == []


def test_timeout_is_not_refreshed_or_asked_again(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [('no reply', 25.0)])
    provider.session_bus = FakeSessionBus(FakeProxy({}))
    watch.query(provider)
    assert provider.session_bus.calls == []
    assert len(provider.iface_toshy_svc.GetActiveWindow.timeouts) == 1


def test_other_provider_exception_passes_through_as_before(monkeypatch):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    reported = []
    monkeypatch.setattr(kc_mod, '_report_provider_failure', reported.append)

    class BrokenProvider:
        def get_window_context(self):
            raise KeyError('wm_class')

    assert watch.query(BrokenProvider()) == NO_CONTEXT_WAS_ERROR
    assert len(reported) == 1 and isinstance(reported[0], KeyError)
    assert recorder.lines == []


# ---------------------------------------------------------------------------
# GNOME: several calls per query; a timeout in any ends the whole query
# ---------------------------------------------------------------------------

def test_gnome_timeout_in_overview_read_ends_the_query(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_gnome(clock,
        overview_script=[('answer', False, 0.001), ('no reply', 25.0)],
        focused_script=[('answer', '{"wm_class": "org.gnome.Nautilus", "title": "Home"}', 0.003)])
    first = watch.query(provider)
    assert first['wm_class'] == 'org.gnome.Nautilus'
    started = clock.now
    second = watch.query(provider)
    assert second == first
    assert clock.now - started == pytest.approx(0.25)
    # The extension was not asked after the overview read timed out
    assert len(provider.iface_focused_wdw.Get.timeouts) == 1
    assert provider.iface_shell_props.Get.timeouts == [0.25, 0.25]
    assert "'Wl_GNOME_WindowContext' got no answer after 250 ms" in recorder.lines[0]


# ---------------------------------------------------------------------------
# Hyprland: its own socket deadline and back-off stay; the watch times it
# ---------------------------------------------------------------------------

def test_hyprland_keeps_its_own_deadline_and_error_context(monkeypatch, quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', 'probe_signature')
    monkeypatch.setattr(wc_mod.time, 'monotonic', clock)
    provider = wc_mod.Wl_Hyprland_WindowContext()

    def slow_open(signature):
        clock.advance(0.2)
        raise wc_mod._HyprlandNotAnswering('Hyprland is not answering (stand-in)')

    monkeypatch.setattr(provider, '_open_socket', slow_open)
    ctx = watch.query(provider)
    # Its own answer, the error context, not the last known one: the provider did not raise
    assert ctx == NO_CONTEXT_WAS_ERROR
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_Hyprland_WindowContext' took 200 ms; "
        "key events waited that long before they were read."]
    clock.advance(1.7)
    assert watch.query(provider) == NO_CONTEXT_WAS_ERROR     # its 3 s back-off, no wait
    assert len(recorder.lines) == 1


# ---------------------------------------------------------------------------
# dbus-python itself: timeout= reaches the blocking call, no introspection wait
# ---------------------------------------------------------------------------

def test_dbus_python_passes_timeout_to_the_blocking_call():
    proxies = pytest.importorskip('dbus.proxies')
    import dbus

    class RecordingConnection:
        def __init__(self):
            self.blocking = []
            self.async_calls = []

        def activate_name_owner(self, bus_name):
            return bus_name

        def call_blocking(self, *args, **kwargs):
            self.blocking.append((args[3], kwargs))
            return {'resource_class': 'konsole', 'caption': 'Shell'}

        def call_async(self, *args, **kwargs):
            self.async_calls.append(args[3])

    conn = RecordingConnection()
    proxy = proxies.ProxyObject(conn, 'org.toshy.Plasma', '/org/toshy/Plasma', introspect=False)
    iface = dbus.Interface(proxy, 'org.toshy.Plasma')
    helper = DBusQueryMixin()
    assert helper.dbus_call(iface.GetActiveWindow) == {'resource_class': 'konsole', 'caption': 'Shell'}
    assert conn.blocking == [('GetActiveWindow', {'timeout': 0.25})]
    assert conn.async_calls == []           # no Introspect call that a first query would wait on


def test_dbus_call_reraises_other_errors_unchanged():
    clock = FakeClock()
    helper = DBusQueryMixin()
    helper.dbus_clock = clock
    method = FakeMethod(clock, 'GetActiveWindow', [('error', SERVICE_UNKNOWN)])
    with pytest.raises(FakeDBusError):
        helper.dbus_call(method)
    assert helper.dbus_backoff_until == 0.0
    plain = FakeMethod(clock, 'GetActiveWindow', [])
    with pytest.raises(IndexError):          # not a D-Bus error at all
        helper.dbus_call(plain)


def test_dbus_call_timeout_is_context_query_timeout():
    clock = FakeClock()
    helper = DBusQueryMixin()
    helper.dbus_clock = clock
    method = FakeMethod(clock, 'FocusTitle', [('no reply', 0.6)])
    with pytest.raises(ContextQueryTimeout) as raised:
        helper.dbus_call(method)
    assert raised.value.backing_off is False
    assert helper.dbus_backoff_until == pytest.approx(clock.now + 1.0)
    with pytest.raises(ContextQueryTimeout) as raised:
        helper.dbus_call(method)
    assert raised.value.backing_off is True
    assert method.timeouts == [0.25]


# End of File #
