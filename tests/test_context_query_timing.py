"""Tests for the timing and slow-query line of window context queries.
xwaykeyz/tests/test_context_query_timing.py

Every key press asks the window context provider for the focused window, on
the event loop, so the keyboard is not read while the query waits.
ContextQueryWatch (lib/key_context.py) times each query and logs one that took
100 ms or more, at most once per 10 s per provider; the next line counts the
ones left out and gives the longest. What the provider returns or raises is
passed on unchanged.

No D-Bus, no sockets and no sleeping: providers are built without their
constructors and given fake interfaces that move a fake clock by the time a
call 'takes'.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib import key_context as kc_mod
from xwaykeyz.lib.key_context import ContextQueryWatch, KeyContext
from xwaykeyz.lib.window_context import NO_CONTEXT_WAS_ERROR


class FakeClock:
    def __init__(self, start=7300.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeMethod:
    """A D-Bus method whose calls answer from the script, each moving the clock by its cost."""
    def __init__(self, clock, script):
        self.clock  = clock
        self.script = list(script)
        self.calls  = 0

    def __call__(self, *args, **kwargs):
        assert kwargs == {}, kwargs      # the providers call exactly as on main
        self.calls += 1
        reply, seconds = self.script.pop(0)
        self.clock.advance(seconds)
        return reply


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
    for name in ('error', 'debug', 'info'):
        monkeypatch.setattr(wc_mod, name, lambda *args, **kwargs: None)


def make_watch(clock):
    recorder = LineRecorder()
    return ContextQueryWatch(clock=clock, log=recorder), recorder


def make_kwin(clock, script):
    provider = wc_mod.Wl_KWin_WindowContext.__new__(wc_mod.Wl_KWin_WindowContext)
    provider.DBusException      = Exception
    provider.toshy_dbus_obj     = 'org.toshy.Plasma'
    provider.toshy_dbus_path    = '/org/toshy/Plasma'
    provider.iface_toshy_svc    = FakeInterface(GetActiveWindow=FakeMethod(clock, script))
    return provider


def kwin_reply(resource_class, caption):
    return {'resource_class': resource_class, 'caption': caption, 'resource_name': resource_class}


def make_cinnamon(clock, script):
    provider = wc_mod.Wl_Cinnamon_WindowContext.__new__(wc_mod.Wl_Cinnamon_WindowContext)
    provider.DBusException      = Exception
    provider.iface_toshy_focused_wdw = FakeInterface(GetFocusedWindowInfo=FakeMethod(clock, script))
    return provider


def test_fast_query_logs_nothing(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [(kwin_reply('konsole', 'Shell'), 0.002),
                                 (kwin_reply('firefox', 'Mail'), 0.099),
                                 (kwin_reply('dolphin', 'Home'), 0.0004)])
    contexts = [watch.query(provider) for _ in range(3)]
    assert contexts == [{'wm_class': 'konsole', 'wm_name': 'Shell', 'wndw_ctxt_error': False},
                        {'wm_class': 'firefox', 'wm_name': 'Mail', 'wndw_ctxt_error': False},
                        {'wm_class': 'dolphin', 'wm_name': 'Home', 'wndw_ctxt_error': False}]
    assert recorder.lines == []


def test_slow_query_logs_once_with_provider_and_duration(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    provider = make_kwin(clock, [(kwin_reply('konsole', 'Shell'), 0.183)])
    assert watch.query(provider)['wm_class'] == 'konsole'
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_KWin_WindowContext' took 183 ms; "
        "key events waited that long before they were read."]


def test_threshold_is_100_ms_inclusive(quiet_providers):
    # From 0.0 the clock's differences are exact: 100.0 ms and 99.0 ms
    clock = FakeClock(start=0.0)
    watch, recorder = make_watch(clock)
    kwin = make_kwin(clock, [(kwin_reply('konsole', 'Shell'), 0.099)])
    cinnamon = make_cinnamon(clock, [('{"appClass": "gedit", "windowTitle": "Notes"}', 0.1)])
    clock.now = 0.0
    watch.query(kwin)
    assert recorder.lines == []
    clock.now = 0.0
    watch.query(cinnamon)
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_Cinnamon_WindowContext' took 100 ms; "
        "key events waited that long before they were read."]


def _raising_log(*args, **kwargs):
    raise BrokenPipeError(32, 'Broken pipe')


def test_log_that_raises_does_not_change_the_answer(quiet_providers):
    clock = FakeClock()
    watch = ContextQueryWatch(clock=clock, log=_raising_log)
    provider = make_kwin(clock, [(kwin_reply('konsole', 'Shell'), 0.250),
                                 (kwin_reply('okular', 'Paper'), 0.003),
                                 (kwin_reply('kate', 'Notes'), 0.410)])
    assert [watch.query(provider)['wm_class'] for _ in range(3)] == ['konsole', 'okular', 'kate']


def test_log_that_raises_does_not_replace_the_provider_exception():
    clock = FakeClock()
    watch = ContextQueryWatch(clock=clock, log=_raising_log)
    raised = LookupError('probe failure')

    class SlowBrokenProvider:
        def get_window_context(self):
            clock.advance(0.310)
            raise raised

    with pytest.raises(LookupError) as caught:
        watch.query(SlowBrokenProvider())
    assert caught.value is raised


def test_burst_of_slow_queries_is_rate_limited_with_count_and_longest(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    durations = [0.150, 0.120, 0.240, 0.004, 0.110, 0.131]
    provider = make_cinnamon(clock,
        [('{"appClass": "gedit", "windowTitle": "Notes"}', seconds) for seconds in durations]
        + [('{"appClass": "nemo", "windowTitle": "Home"}', 0.170)])
    for _ in durations:
        watch.query(provider)
        clock.advance(0.5)
    assert len(recorder.lines) == 1 and 'took 150 ms' in recorder.lines[0]
    clock.advance(10.0)
    watch.query(provider)
    assert recorder.lines[1] == (
        "CTX_QUERY: Window context query of 'Wl_Cinnamon_WindowContext' took 170 ms; "
        "key events waited that long before they were read. Also 4 slow queries since "
        "the last line, the longest 240 ms.")


def test_rate_limit_is_per_provider(quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    kwin = make_kwin(clock, [(kwin_reply('konsole', 'Shell'), 0.300)] * 2)
    cinnamon = make_cinnamon(clock, [('{"appClass": "gedit", "windowTitle": "Notes"}', 0.140)])
    watch.query(kwin)
    watch.query(cinnamon)
    watch.query(kwin)
    assert len(recorder.lines) == 2
    assert "'Wl_KWin_WindowContext' took 300 ms" in recorder.lines[0]
    assert "'Wl_Cinnamon_WindowContext' took 140 ms" in recorder.lines[1]


def test_raising_provider_is_timed_and_its_exception_unchanged():
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    raised = LookupError('probe failure')

    class SlowBrokenProvider:
        def get_window_context(self):
            clock.advance(0.420)
            raise raised

    with pytest.raises(LookupError) as caught:
        watch.query(SlowBrokenProvider())
    assert caught.value is raised
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'SlowBrokenProvider' took 420 ms; "
        "key events waited that long before they were read."]


def test_key_context_queries_through_the_watch_and_keeps_its_error_path(monkeypatch):
    """KeyContext still turns a provider exception into the error context, as on main."""
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    monkeypatch.setattr(kc_mod, 'context_query_watch', watch)
    reported = []
    monkeypatch.setattr(kc_mod, '_report_provider_failure', reported.append)

    class SlowBrokenProvider:
        def get_window_context(self):
            clock.advance(0.130)
            raise KeyError('wm_class')

    class Device:
        name = 'probe keyboard'

    ctx = KeyContext(Device(), SlowBrokenProvider())
    assert ctx.wndw_ctxt_error is True
    assert ctx.wm_class == 'ERR: KeyContext: NoneType in wm_class'
    assert len(reported) == 1 and isinstance(reported[0], KeyError)
    assert len(recorder.lines) == 1 and "'SlowBrokenProvider' took 130 ms" in recorder.lines[0]


def test_hyprland_keeps_its_own_back_off_and_is_timed(monkeypatch, quiet_providers):
    clock = FakeClock()
    watch, recorder = make_watch(clock)
    monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', 'probe_signature')
    monkeypatch.setattr(wc_mod.time, 'monotonic', clock)
    provider = wc_mod.Wl_Hyprland_WindowContext()

    opened = []

    def slow_open(signature):
        opened.append(signature)
        clock.advance(0.2)
        raise wc_mod._HyprlandNotAnswering('Hyprland is not answering (stand-in)')

    monkeypatch.setattr(provider, '_open_socket', slow_open)
    assert watch.query(provider) == NO_CONTEXT_WAS_ERROR
    assert recorder.lines == [
        "CTX_QUERY: Window context query of 'Wl_Hyprland_WindowContext' took 200 ms; "
        "key events waited that long before they were read."]
    assert opened == ['probe_signature']
    clock.advance(1.7)
    assert watch.query(provider) == NO_CONTEXT_WAS_ERROR     # its own 3 s back-off
    assert opened == ['probe_signature']                      # no socket opened in it
    assert len(recorder.lines) == 1


# End of File #
