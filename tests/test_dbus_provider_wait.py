#!/usr/bin/env python3
"""
tests/test_dbus_provider_wait.py

The window context providers that need a D-Bus service (Pantheon, COSMIC, Polo, wlroots, KWin,
Cinnamon, Cutefish) wait for it in their constructor, before any input device is grabbed, trying again
for as long as it takes: the wait has no limit, so a session whose service comes up late still
gets remapping. They all go through window_context.wait_for_dbus_object. It tries again every
0.25 s for the first 5 s of the wait, so a service that owns its bus name a moment after the
keymapper looked answers without a 3 s pause, then every 3 s. It logs:

- nothing when the first attempt works;
- only debug lines when the service answers within about 1 s of the start of the first attempt
  (the wait is counted from there, so a bus whose every call blocks before it fails gives true
  times);
- one line at the first failed attempt at or after 1 s: what is waited for (bus name and
  object path, quoted), why, that no key is remapped and no input device is grabbed until it
  answers, the retry intervals, and that attempt's D-Bus error;
- a reminder with the elapsed whole seconds and the latest attempt's D-Bus error at 15, 30 and
  60 s of waiting, then every 5 minutes; after a jump of the clock one reminder, not one per
  missed point; it adds that the service is probably not running only when the error's D-Bus
  name says nothing owns the bus name (ServiceUnknown, NameHasNoOwner, a Spawn error);
- one line with the elapsed whole seconds when the service answers after that first line;
- the full D-Bus error of each attempt at debug level.

Each line a user sees is followed by a flush of the output streams, so a reader of a pipe (a
journal, without the --flush option) sees it while the wait goes on.

In the lines a user sees, the error is one line (line breaks and tabs become spaces) of at most
300 characters, with a mark when cut, and an error whose text cannot be read does not stop the
wait.

No D-Bus is used: the bus, the dbus module and the clock and pause of the wait are fakes, and
nothing sleeps, except in the child cases: a child Python waits for a bus that never answers
(its dbus module is a fake too) and gets a real SIGTERM or SIGINT from this test, and a child
imports the keymapper's input module, as cli.main() does after the config, with a fake clock
and a service that answers after several minutes, and must go on with the start without
anything grabbing a device or creating a virtual one in the test.

Collectable by pytest (plain asserts, the monkeypatch fixture).
"""
__version__ = '20261223'

import os
import sys
import types
import time
import select
import signal
import subprocess

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), 'src')
sys.path.insert(0, SRC_DIR)

from xwaykeyz.lib import window_context  # noqa: E402

START_TIME = 1000.0     # the fake clock does not start at zero


class FakeDBusException(Exception):
    """Like dbus.exceptions.DBusException: an optional D-Bus error name, which get_dbus_name()
    returns and str() puts before the message."""
    def __init__(self, *args, name=None):
        super().__init__(*args)
        self._dbus_error_name = name

    def get_dbus_name(self):
        return self._dbus_error_name

    def __str__(self):
        text = super().__str__()
        return text if self._dbus_error_name is None else f'{self._dbus_error_name}: {text}'


def _make_error(error_type, text):
    """An exception of error_type for text; for FakeDBusException a text that starts with a
    D-Bus error name gets that name, as dbus-python gives it, with the same str()."""
    if error_type is FakeDBusException:
        name, separator, message = text.partition(': ')
        if separator and name.startswith('org.freedesktop.DBus.Error.'):
            return FakeDBusException(message, name=name)
    return error_type(text)


class FakeProxy:
    def __init__(self, bus_name, object_path):
        self.bus_name = bus_name
        self.object_path = object_path


def _service_unknown(bus_name):
    return (f'org.freedesktop.DBus.Error.ServiceUnknown: The name {bus_name} was not provided '
            'by any .service files')


class FakeBus:
    """Stands in for dbus.SessionBus(): get_object fails a set number of times, then answers.
    The failed attempts raise the exceptions or texts in errors one by one, else ServiceUnknown.
    With durations, each call (failed or not) moves fake_time's clock by the next duration first:
    a bus whose calls block before they fail or answer."""
    def __init__(self, failures, error_type=FakeDBusException, errors=None, durations=None,
                 fake_time=None):
        self.failures = failures
        self.error_type = error_type
        self.errors = errors
        self.durations = durations
        self.fake_time = fake_time
        self.calls = []         # (bus_name, object_path)
        self.answer = None      # the proxy handed out on success

    def get_object(self, bus_name, object_path):
        self.calls.append((bus_name, object_path))
        attempt = len(self.calls)
        if self.durations is not None:
            self.fake_time.now += self.durations[attempt - 1]
        if attempt <= self.failures:
            if self.errors is None:
                raise _make_error(self.error_type, _service_unknown(bus_name))
            failure = self.errors[attempt - 1]
            if isinstance(failure, BaseException):
                raise failure
            raise _make_error(self.error_type, failure)
        self.answer = FakeProxy(bus_name, object_path)
        return self.answer


class FakeTime:
    """The clock and the pause of the wait: each pause moves the clock by the next step given,
    whatever the pause asked for (a slow or loaded machine), or by the pause asked for when the
    step is None."""
    def __init__(self, steps):
        self.now = START_TIME
        self.steps = list(steps)
        self.pauses = []        # the seconds asked for

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.pauses.append(seconds)
        assert self.steps, 'the wait paused more often than the test allows'
        step = self.steps.pop(0)
        self.now += seconds if step is None else step


class LineRecorder:
    def __init__(self):
        self.lines = []         # (level, text); a flush of the output streams is ('flush', '')

    def recorder(self, level):
        def record(*args, **kwargs):
            self.lines.append((level, ' '.join(str(arg) for arg in args)))
        return record

    def flush(self):
        self.lines.append(('flush', ''))

    def texts(self, level=None):
        return [text for lvl, text in self.lines if level is None or lvl == level]

    def normal(self):
        """Lines a user sees without the verbose option."""
        return [(lvl, text) for lvl, text in self.lines if lvl not in ('debug', 'flush')]


@pytest.fixture
def wait_env(monkeypatch):
    """Recorded log lines and a fake clock; returns a function that installs the clock steps."""
    recorder = LineRecorder()
    for level in ('error', 'info', 'debug'):
        monkeypatch.setattr(window_context, level, recorder.recorder(level))
    monkeypatch.setattr(window_context, '_dbus_wait_flush', recorder.flush)

    def install(steps):
        fake_time = FakeTime(steps)
        monkeypatch.setattr(window_context, '_dbus_wait_clock', fake_time.clock)
        monkeypatch.setattr(window_context, '_dbus_wait_sleep', fake_time.sleep)
        return fake_time
    return recorder, install


def _wait(bus, bus_name='org.toshy.Example', object_path='/org/toshy/Example',
          service_desc='the Toshy Example D-Bus service'):
    return window_context.wait_for_dbus_object(bus, bus_name, object_path, service_desc,
                                               FakeDBusException)


EXAMPLE_ERROR = _service_unknown('org.toshy.Example')


def _first_line(error_text=EXAMPLE_ERROR):
    return ("CTX_WAIT: Waiting for the Toshy Example D-Bus service on D-Bus at "
            "'org.toshy.Example' (object '/org/toshy/Example'), which tells the keymapper "
            "which window has focus. No key is remapped and no input device is grabbed until "
            "it answers; trying again every 0.25 s for the first 5 s, then every 3 s. D-Bus "
            f"error: {error_text}")


FIRST_LINE = _first_line()


def _reminder(seconds, error_text=EXAMPLE_ERROR, hint=True):
    """A reminder line; hint for an error whose D-Bus name says nothing owns the bus name."""
    return (f"CTX_WAIT: (reminder) Still waiting after {seconds} s for the Toshy Example D-Bus "
            "service on D-Bus at 'org.toshy.Example' (object '/org/toshy/Example'); no key is "
            f"remapped until it answers. Latest D-Bus error: {error_text}"
            + (" (The service is probably not running.)" if hint else ""))


def _answered(seconds):
    return ("CTX_WAIT: The Toshy Example D-Bus service answered on D-Bus at 'org.toshy.Example' "
            f"(object '/org/toshy/Example') after {seconds} s; remapping starts.")


def _expected(reminders, answered_after):
    return ([('error', FIRST_LINE)]
            + [('error', _reminder(seconds)) for seconds in reminders]
            + [('info', _answered(answered_after))])


def test_first_attempt_works_logs_nothing(wait_env):
    recorder, install = wait_env
    fake_time = install([])
    bus = FakeBus(failures=0)
    proxy = _wait(bus)
    assert proxy is bus.answer
    assert bus.calls == [('org.toshy.Example', '/org/toshy/Example')]
    assert fake_time.pauses == []
    assert recorder.lines == []


def _pauses_asked(failures, step=3):
    """The pauses the wait asks for when the clock moves by step at each: 0.25 s while fewer
    than 5 s have passed since the first attempt, 3 s after."""
    return [0.25 if index * step < 5 else 3 for index in range(failures)]


@pytest.mark.parametrize('failures, answered_after, reminders', [
    (2, 6, []),
    (4, 12, []),
    (9, 27, [15]),      # the last failed attempt at 24 s, the answer at 27 s
    (11, 33, [15, 30]),
])
def test_answer_after_failed_attempts(wait_env, failures, answered_after, reminders):
    recorder, install = wait_env
    fake_time = install([3] * failures)
    bus = FakeBus(failures)
    proxy = _wait(bus)
    assert proxy is bus.answer
    assert len(bus.calls) == failures + 1
    assert fake_time.pauses == _pauses_asked(failures)
    assert recorder.normal() == _expected(reminders, answered_after)
    assert recorder.texts('debug') == [
        "CTX_WAIT: No answer from 'org.toshy.Example' (object '/org/toshy/Example'):\n\t"
        + EXAMPLE_ERROR] * failures


# About 8 minutes of uneven pauses: failed attempts at 0, 3, 6, 9, 12, 14.5, 15.25, 24.25, 29.75,
# 32.75 ... 56.75, 58, 61 ... 298, 302.5, 305.5 ... 482.5, and the answer at 489.75
SEVERAL_MINUTES_STEPS = ([3] * 4 + [2.5, 0.75, 9, 5.5] + [3] * 9 + [1.25] + [3] * 80 + [4.5]
                         + [3] * 60 + [7.25])


def test_service_answering_after_several_minutes(wait_env):
    """The wait has no limit: a service that answers after about 8 minutes is taken, after six
    lines a user sees (the first, reminders at 15, 30, 60 and 300 s, each at the first failed
    attempt at or after that point, and the answer), and no exit on the way."""
    recorder, install = wait_env
    fake_time = install(SEVERAL_MINUTES_STEPS)
    bus = FakeBus(failures=len(SEVERAL_MINUTES_STEPS))
    assert _wait(bus) is bus.answer
    assert len(bus.calls) == 161
    assert fake_time.pauses == _pauses_asked(160)
    assert recorder.normal() == _expected([15, 32, 61, 302], 489)
    assert len(recorder.normal()) == 6
    assert len(recorder.texts('debug')) == 160


def test_reminder_follows_an_irregular_clock(wait_env):
    """Uneven pauses: the reminder comes at the first attempt at or after 15 s, with the
    elapsed seconds rounded down, and only once before the 30 s point."""
    recorder, install = wait_env
    steps = [3, 3, 3, 3, 2.5, 0.75, 9, 5.5]
    # failed attempts at 0, 3, 6, 9, 12, 14.5, 15.25, 24.25; the service answers at 29.75
    install(steps)
    _wait(FakeBus(failures=len(steps)))
    assert recorder.normal() == _expected([15], 29)


def test_reminder_needs_the_full_interval(wait_env):
    """Attempts just short of 15 s give no reminder; the one at 15 s does."""
    recorder, install = wait_env
    install([3] * 4 + [2.75, 0.25, 5])
    # failed attempts at 0 ... 12, 14.75 and 15; the service answers at 20
    _wait(FakeBus(failures=7))
    reminders = [text for text in recorder.texts('error') if '(reminder)' in text]
    assert reminders == [_reminder(15)]


@pytest.mark.parametrize('steps, reminders, answered_after', [
    # a jump over the 15 and 30 s points gives one reminder; the 60 s point comes after it
    ([3, 40, 3, 3, 3, 3, 3, 3, 3], [43, 61], 64),
    # a jump over 15, 30, 60 and 300 s (a long stall of the process, such as a stop with
    # SIGSTOP; on Linux the monotonic clock does not count a suspend): one reminder, then the
    # next is at 600 s, not at once
    ([3, 3, 400, 3, 3, 250, 3], [406, 662], 665),
    # a jump over several 5 minute points: one reminder, then the next point after it
    ([3, 13, 2, 1000, 3, 179, 3.5], [16, 1018, 1200], 1203),
])
def test_clock_jump_gives_one_reminder(wait_env, steps, reminders, answered_after):
    recorder, install = wait_env
    install(steps)
    bus = FakeBus(failures=len(steps))
    assert _wait(bus) is bus.answer
    assert recorder.normal() == _expected(reminders, answered_after)


def test_clock_going_back_counts_as_no_time(wait_env):
    """The wait's clock is monotonic; should it still step back, the wait neither logs negative
    seconds nor stops: elapsed time counts from the start of the first attempt, at least zero."""
    recorder, install = wait_env
    install([3, -5, 4, 13.5, 3])
    # failed attempts at 0, 3, -2, 2, 15.5; the service answers at 18.5
    _wait(FakeBus(failures=5))
    assert recorder.normal() == _expected([15], 18)
    install([-7])
    # a single failed attempt, then an answer that the clock puts before it: too short a wait
    # for a line a user sees
    recorder.lines.clear()
    _wait(FakeBus(failures=1))
    assert recorder.normal() == []
    # a clock that steps back before the first line: the line comes at once, not never
    # failed attempts at 0, -0.5, -0.25, 0 and 0.25: 3 s pauses while the clock is behind
    # the start; the answer at 7.25
    recorder.lines.clear()
    fake_time = install([-0.5, 0.25, 0.25, 0.25, 7])
    _wait(FakeBus(failures=5))
    assert recorder.normal() == _expected([], 7)
    assert fake_time.pauses == [0.25, 3, 3, 0.25, 0.25]


@pytest.mark.parametrize('elapsed, next_point', [
    (0, 15), (14.99, 15), (15, 30), (29, 30), (30, 60), (59.5, 60), (60, 300), (299.9, 300),
    (300, 600), (1234.5, 1500), (900, 1200), (3601, 3900),
])
def test_reminder_points(elapsed, next_point):
    assert window_context._next_dbus_wait_reminder(elapsed) == next_point


def test_interrupt_during_the_wait(wait_env):
    """Ctrl+C in the pause ends the wait as it did: KeyboardInterrupt reaches the caller,
    no further attempt is made and no success line is logged."""
    recorder, install = wait_env
    fake_time = install([3, 3])     # the third pause is interrupted
    original_sleep = fake_time.sleep

    def sleep_then_interrupt(seconds):
        if len(fake_time.pauses) == 2:
            fake_time.pauses.append(seconds)
            raise KeyboardInterrupt
        original_sleep(seconds)
    window_context._dbus_wait_sleep = sleep_then_interrupt   # restored by monkeypatch

    bus = FakeBus(failures=99)
    with pytest.raises(KeyboardInterrupt):
        _wait(bus)
    assert len(bus.calls) == 3
    assert recorder.normal() == [('error', FIRST_LINE)]


def test_other_errors_reach_the_caller(wait_env):
    """Only the D-Bus exception type is waited out, as before."""
    recorder, install = wait_env
    install([3])
    bus = FakeBus(failures=1, error_type=ValueError)
    with pytest.raises(ValueError):
        _wait(bus)
    assert len(bus.calls) == 1


# The D-Bus error a user sees without the verbose option: the first attempt's in the first line,
# the latest attempt's in each reminder

ACCESS_DENIED = ('org.freedesktop.DBus.Error.AccessDenied: Rejected send message, 1 matched rules; '
                 'type="method_call", interface="org.freedesktop.DBus.Introspectable"')
SPAWN_FAILED = ('org.freedesktop.DBus.Error.Spawn.ChildExited: Process org.toshy.Example exited '
                'with status 1')


def test_lines_carry_the_first_and_the_latest_error(wait_env):
    """The error changes between attempts: the first line (at the second attempt, 3 s in) and
    each reminder have the error of the attempt they come at, and the debug log the error of
    every attempt."""
    recorder, install = wait_env
    errors = ([EXAMPLE_ERROR] + [ACCESS_DENIED] * 4 + [SPAWN_FAILED] + [ACCESS_DENIED] * 2
              + [EXAMPLE_ERROR, SPAWN_FAILED, ACCESS_DENIED])
    # failed attempts at 0, 3 ... 30: the reminders at 15 s (attempt 6) and 30 s (attempt 11)
    install([3] * len(errors))
    bus = FakeBus(failures=len(errors), errors=errors)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == [('error', _first_line(ACCESS_DENIED)),
                                 ('error', _reminder(15, SPAWN_FAILED)),
                                 ('error', _reminder(30, ACCESS_DENIED, hint=False)),
                                 ('info', _answered(33))]
    debug_lines = recorder.texts('debug')
    assert len(debug_lines) == len(errors)
    assert all(debug_lines[index].endswith(':\n\t' + text) for index, text in enumerate(errors))


# The fast phase: a service that owns its bus name a moment after the keymapper first looked

@pytest.mark.parametrize('failures, lines', [
    # failed attempts at 0 and 0.25 s, the answer at 0.5 s (0.3 s late): debug lines only
    (2, []),
    # failed attempts at 0 ... 0.75 s, the answer at 1 s (0.9 s late): debug lines only
    (4, []),
    # failed attempts at 0 ... 1 s, the first line at 1 s, the answer at 1.25 s (1.2 s late)
    (5, [('error', FIRST_LINE), ('info', _answered(1))]),
    # failed attempts at 0 ... 3.75 s, the answer at 4 s
    (16, [('error', FIRST_LINE), ('info', _answered(4))]),
])
def test_fast_phase_answers(wait_env, failures, lines):
    recorder, install = wait_env
    fake_time = install([None] * failures)
    bus = FakeBus(failures)
    assert _wait(bus) is bus.answer
    assert fake_time.pauses == [0.25] * failures
    assert recorder.normal() == lines
    assert len(recorder.texts('debug')) == failures


def test_first_line_at_one_second(wait_env):
    """The first line comes at the first failed attempt at or after 1 s, with that attempt's
    error, not the first attempt's."""
    recorder, install = wait_env
    errors = [EXAMPLE_ERROR, ACCESS_DENIED, SPAWN_FAILED, EXAMPLE_ERROR, ACCESS_DENIED,
              ACCESS_DENIED]
    # failed attempts at 0, 0.25, 0.5, 0.75, 0.95 and 1.25; the answer at 1.25 + 0.25
    install_time = install([0.25, 0.25, 0.25, 0.2, 0.3, None])
    _wait(FakeBus(failures=len(errors), errors=errors))
    assert recorder.normal() == [('error', _first_line(ACCESS_DENIED)), ('info', _answered(1))]
    assert install_time.pauses == [0.25] * 6


def test_switch_to_three_seconds_after_five(wait_env):
    """Twenty fast pauses take the wait to 5 s; from there it pauses 3 s, and the reminders
    keep their points."""
    recorder, install = wait_env
    fake_time = install([None] * 30)
    # failed attempts at 0 ... 4.75 every 0.25 s, then 5, 8 ... 32; the answer at 35
    bus = FakeBus(failures=30)
    assert _wait(bus) is bus.answer
    assert fake_time.pauses == [0.25] * 20 + [3] * 10
    assert recorder.normal() == _expected([17, 32], 35)


def test_irregular_clock_across_the_switch(wait_env):
    """Uneven steps around 5 s: the pause asked follows the elapsed time at each attempt."""
    recorder, install = wait_env
    steps = [0.25, 0.4, 1.1, 0.3, 2.1, 0.6, 0.27, 0.01, 3.2, None, 0.5, None, 9]
    # failed attempts at 0, 0.25, 0.65, 1.75, 2.05, 4.15, 4.75, 5.02, 5.03, 8.23, 11.23, 11.73,
    # 14.73; the answer at 23.73
    fake_time = install(steps)
    bus = FakeBus(failures=len(steps))
    assert _wait(bus) is bus.answer
    assert fake_time.pauses == [0.25] * 7 + [3] * 6
    assert recorder.normal() == _expected([], 23)


class UnreadableDBusError(FakeDBusException):
    """An exception whose text cannot be read: str() raises."""
    def __str__(self):
        raise RuntimeError('no text for you')


LONG_ERROR = ('org.freedesktop.DBus.Error.Failed: '
              + ' '.join(f'part{number}' for number in range(7, 300, 3)) + ' ünïcode end')

IRREGULAR_ERRORS = [
    # line breaks and tabs become spaces, and runs of them one space
    ('multi-line', FakeDBusException('org.freedesktop.DBus.Error.AccessDenied: Rejected\n\tsend '
                                     'message\r\n\t\tmember="GetActiveWindow"  \x0bend\n'),
     'org.freedesktop.DBus.Error.AccessDenied: Rejected send message member="GetActiveWindow" end'),
    # other characters that do not print as well
    ('control-characters', FakeDBusException('\x1b[31mred\x1b[0m\x00 and\u2028line'),
     '[31mred [0m and line'),
    ('non-ascii', FakeDBusException('Der Name „org.toshy.Example“ wurde nicht gefunden — ✗ 名前'),
     'Der Name „org.toshy.Example“ wurde nicht gefunden — ✗ 名前'),
    ('exactly-300', FakeDBusException(LONG_ERROR[:300]), LONG_ERROR[:300]),
    ('cut-at-300', FakeDBusException(LONG_ERROR[:301]),
     LONG_ERROR[:300] + ' [cut at 300 characters]'),
    ('very-long', FakeDBusException(LONG_ERROR * 40),
     LONG_ERROR[:300] + ' [cut at 300 characters]'),
    ('no-text', FakeDBusException(), 'FakeDBusException (no text)'),
    ('only-spaces', FakeDBusException(' \n\t '), 'FakeDBusException (no text)'),
    ('str-raises', UnreadableDBusError(), 'UnreadableDBusError (its text could not be read)'),
]


@pytest.mark.parametrize('failure, error_text', [entry[1:] for entry in IRREGULAR_ERRORS],
                         ids=[entry[0] for entry in IRREGULAR_ERRORS])
def test_irregular_error_texts(wait_env, failure, error_text):
    """The same error at every attempt, through the first line and the 15 s reminder (no D-Bus
    error name, so no hint that the service is not running)."""
    recorder, install = wait_env
    install([3] * 6)
    bus = FakeBus(failures=6, errors=[failure] * 6)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == [('error', _first_line(error_text)),
                                 ('error', _reminder(15, error_text, hint=False)),
                                 ('info', _answered(18))]
    assert len(recorder.texts('debug')) == 6


def test_unreadable_error_in_the_debug_line(wait_env):
    """The debug line falls back to the one-line text when str() of the error raises."""
    recorder, install = wait_env
    install([3])
    _wait(FakeBus(failures=1, errors=[UnreadableDBusError()]))
    assert recorder.texts('debug') == [
        "CTX_WAIT: No answer from 'org.toshy.Example' (object '/org/toshy/Example'): "
        "UnreadableDBusError (its text could not be read)"]


def _break_logging(monkeypatch, levels=('error', 'info', 'debug')):
    def broken_log(*args, **kwargs):
        raise OSError('stdout is gone')
    for level in levels:
        monkeypatch.setattr(window_context, level, broken_log)


def test_a_failing_log_does_not_stop_the_wait(wait_env, monkeypatch):
    """A logger that raises at every line, through the first line, four reminders and the
    answer at 5 minutes and a bit: the wait goes on and returns the proxy."""
    _recorder, install = wait_env
    install([3] * 50 + [2.5] + [3] * 52)
    _break_logging(monkeypatch)
    bus = FakeBus(failures=103)
    assert _wait(bus) is bus.answer
    assert len(bus.calls) == 104


def test_a_failing_error_log_keeps_the_answer_line(wait_env, monkeypatch):
    """Only the error level raises: the reminders are lost quietly, the debug lines and the
    answer line still come."""
    recorder, install = wait_env
    install([3] * 7)
    _break_logging(monkeypatch, levels=('error',))
    bus = FakeBus(failures=7)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == [('info', _answered(21))]
    assert len(recorder.texts('debug')) == 7


# The flush after each line a user sees

def test_flush_follows_each_visible_line(wait_env):
    """The first line, each reminder and the answer line are each followed by one flush of the
    output streams; the debug line of an attempt is not."""
    recorder, install = wait_env
    install([3, 13, 2, 44.5, 3, 1])
    # failed attempts at 0, 3 (first line), 16 (reminder), 18, 62.5 (reminder) and 65.5; the
    # answer at 66.5
    bus = FakeBus(failures=6)
    assert _wait(bus) is bus.answer
    assert [level for level, _text in recorder.lines] == [
        'debug',
        'debug', 'error', 'flush',
        'debug', 'error', 'flush',
        'debug',
        'debug', 'error', 'flush',
        'debug',
        'info', 'flush',
    ]
    assert recorder.normal() == _expected([16, 62], 66)


def test_a_quiet_wait_does_not_flush(wait_env):
    """A wait that ends within about 1 s logs debug lines only, and flushes nothing."""
    recorder, install = wait_env
    install([None] * 3)
    _wait(FakeBus(failures=3))
    assert [level for level, _text in recorder.lines] == ['debug'] * 3


@pytest.mark.parametrize('flush_error', [OSError('stdout is gone'), ValueError('closed file'),
                                         RuntimeError('odd stream')],
                         ids=['os-error', 'value-error', 'runtime-error'])
def test_a_failing_flush_does_not_stop_the_wait(wait_env, monkeypatch, flush_error):
    """A flush that raises at every call, through the first line, reminders and the answer: the
    wait goes on, logs every line and returns the proxy."""
    recorder, install = wait_env
    flush_calls = []

    def broken_flush():
        flush_calls.append(len(recorder.lines))
        raise flush_error
    monkeypatch.setattr(window_context, '_dbus_wait_flush', broken_flush)
    install([3] * 5 + [2.5, 17, 3, 31])
    # failed attempts at 0, 3 (first line), 6, 9, 12, 15 (reminder), 17.5, 34.5 (reminder),
    # 37.5; the answer at 68.5
    bus = FakeBus(failures=9)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == _expected([15, 34], 68)
    assert len(flush_calls) == 4


# The wait counts from the start of the first attempt

def test_attempts_that_block_before_failing(wait_env):
    """A bus whose calls take about 25 s each before they fail: the first line comes at the
    first failed attempt, with the time of that attempt counted, and the reminders and the
    answer carry the true elapsed seconds."""
    recorder, install = wait_env
    fake_time = install([None] * 9)
    durations = [25, 25, 27.5, 25, 3, 25, 25, 61, 25, 40]
    # failed attempts end at 25, 53, 83.5, 111.5, 117.5, 145.5, 173.5, 237.5 and 265.5, each
    # followed by a 3 s pause; the answer at 308.5
    bus = FakeBus(failures=9, durations=durations, fake_time=fake_time)
    assert _wait(bus) is bus.answer
    assert fake_time.pauses == [3] * 9
    assert recorder.lines[:3] == [
        ('debug', "CTX_WAIT: No answer from 'org.toshy.Example' (object '/org/toshy/Example'):"
                  "\n\t" + EXAMPLE_ERROR),
        ('error', FIRST_LINE),
        ('flush', '')]
    assert recorder.normal() == _expected([53, 83], 308)


@pytest.mark.parametrize('durations, failures, lines', [
    # a failed attempt that takes 0.4 s, then an answer at 0.95 s: debug lines only
    ([0.4, 0.3], 1, []),
    # failed attempts that end at 0.6 and 1.15 s: the first line at the second, the answer
    # at 1.6 s
    ([0.6, 0.3, 0.2], 2, [('error', FIRST_LINE), ('info', _answered(1))]),
])
def test_blocking_attempts_and_the_quiet_second(wait_env, durations, failures, lines):
    recorder, install = wait_env
    fake_time = install([None] * failures)
    bus = FakeBus(failures=failures, durations=durations, fake_time=fake_time)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == lines


def test_answer_line_with_the_clock_behind_the_start(wait_env):
    """The clock steps back after the first line, to before the start of the wait: the answer
    line says 0 s, not a negative number."""
    recorder, install = wait_env
    fake_time = install([0.5, 0.75, -4, 2])
    # failed attempts at 0, 0.5, 1.25 (first line) and -2.75; the answer at -0.75
    bus = FakeBus(failures=4)
    assert _wait(bus) is bus.answer
    assert fake_time.pauses == [0.25, 0.25, 0.25, 3]
    assert recorder.normal() == [('error', FIRST_LINE), ('info', _answered(0))]


# The hint that the service is probably not running, by the D-Bus name of the latest error

NAME_HAS_NO_OWNER = ('org.freedesktop.DBus.Error.NameHasNoOwner: Could not get owner of name '
                     "'org.toshy.Example': no such name")
SPAWN_NOT_FOUND = ('org.freedesktop.DBus.Error.Spawn.ServiceNotFound: The service '
                   'org.toshy.Example was not found')
NO_REPLY = ('org.freedesktop.DBus.Error.NoReply: Did not receive a reply. Possible causes '
            'include: the remote application did not send a reply')
NAMELESS = 'name has no owner'


def test_hint_follows_the_latest_error_name(wait_env):
    """Errors of six kinds in an irregular order: each reminder has the hint only when its
    attempt's D-Bus name is ServiceUnknown, NameHasNoOwner or a Spawn error."""
    recorder, install = wait_env
    errors = [ACCESS_DENIED, SPAWN_NOT_FOUND, NAME_HAS_NO_OWNER, NO_REPLY, EXAMPLE_ERROR,
              NAMELESS, ACCESS_DENIED, NAME_HAS_NO_OWNER]
    install([3, 13, 15, 31, 240, 300, 300, 3])
    # failed attempts at 0, 3 (first line), 16, 31, 62, 302, 602 and 902; the answer at 905
    bus = FakeBus(failures=len(errors), errors=errors)
    assert _wait(bus) is bus.answer
    assert recorder.normal() == [
        ('error', _first_line(SPAWN_NOT_FOUND)),
        ('error', _reminder(16, NAME_HAS_NO_OWNER)),
        ('error', _reminder(31, NO_REPLY, hint=False)),
        ('error', _reminder(62, EXAMPLE_ERROR)),
        ('error', _reminder(302, NAMELESS, hint=False)),
        ('error', _reminder(602, ACCESS_DENIED, hint=False)),
        ('error', _reminder(902, NAME_HAS_NO_OWNER)),
        ('info', _answered(905)),
    ]


class NameRaises(FakeDBusException):
    def get_dbus_name(self):
        raise RuntimeError('no name for you')


class NameNotText(FakeDBusException):
    def get_dbus_name(self):
        return b'org.freedesktop.DBus.Error.ServiceUnknown'


class NameNotCallable(Exception):
    get_dbus_name = 'org.freedesktop.DBus.Error.ServiceUnknown'


class NameIsNone(FakeDBusException):
    def get_dbus_name(self):
        return None


@pytest.mark.parametrize('dbus_error, not_running', [
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.ServiceUnknown'), True),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.NameHasNoOwner'), True),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.Spawn.ChildExited'), True),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.Spawn.ServiceNotFound'), True),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.ServiceUnknownish'), False),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.AccessDenied'), False),
    (FakeDBusException('x', name='org.freedesktop.DBus.Error.NoReply'), False),
    (FakeDBusException('org.freedesktop.DBus.Error.ServiceUnknown: in the text only'), False),
    (NameRaises('x'), False),
    (NameNotText('x'), False),
    (NameNotCallable('x'), False),
    (NameIsNone('x'), False),
    (ValueError('no name at all'), False),
], ids=['service-unknown', 'no-owner', 'spawn-child-exited', 'spawn-not-found', 'longer-name',
        'access-denied', 'no-reply', 'name-in-text-only', 'name-raises', 'name-bytes',
        'name-not-callable', 'name-none', 'plain-exception'])
def test_not_running_by_error_name(dbus_error, not_running):
    assert window_context._dbus_wait_not_running(dbus_error) is not_running


def test_not_running_with_a_real_dbus_exception():
    """dbus-python's own exception, built without any bus: its name comes from get_dbus_name()."""
    dbus_exceptions = pytest.importorskip('dbus.exceptions')
    unknown = dbus_exceptions.DBusException(
        'The name was not provided', name='org.freedesktop.DBus.Error.ServiceUnknown')
    denied = dbus_exceptions.DBusException(
        'Rejected', name='org.freedesktop.DBus.Error.AccessDenied')
    assert window_context._dbus_wait_not_running(unknown) is True
    assert window_context._dbus_wait_not_running(denied) is False
    assert window_context._dbus_wait_not_running(dbus_exceptions.DBusException('no name')) is False


# Each provider class with a D-Bus service: bus name, object path, words for its owner,
# the attribute that holds its interface, and that interface's name
PROVIDERS = [
    (window_context.Wl_Pantheon_WindowContext, 'org.pantheon.gala',
     '/org/pantheon/gala/DesktopInterface', "Pantheon's window manager Gala",
     'iface_gala_svc', 'org.pantheon.gala.DesktopIntegration'),
    (window_context.Wl_COSMIC_WindowContext, 'org.toshy.Cosmic', '/org/toshy/Cosmic',
     'the Toshy COSMIC D-Bus service', 'iface_toshy_svc', 'org.toshy.Cosmic'),
    (window_context.Wl_Polo_WindowContext, 'org.toshy.Polo', '/org/toshy/Polo',
     'the Toshy Polo D-Bus service', 'iface_toshy_svc', 'org.toshy.Polo'),
    (window_context.Wl_Wlroots_WindowContext, 'org.toshy.Wlroots', '/org/toshy/Wlroots',
     'the Toshy Wlroots D-Bus service', 'iface_toshy_svc', 'org.toshy.Wlroots'),
    (window_context.Wl_KWin_WindowContext, 'org.toshy.Plasma', '/org/toshy/Plasma',
     'the Toshy KWin D-Bus service', 'iface_toshy_svc', 'org.toshy.Plasma'),
    (window_context.Wl_Cinnamon_WindowContext, 'org.Cinnamon', '/app/toshy/ToshyFocusedWindow',
     'the Cinnamon shell', 'iface_toshy_focused_wdw', 'app.toshy.ToshyFocusedWindow'),
    # Asks by bus name and keeps no interface
    (window_context.Wl_Cutefish_WindowContext, 'org.cutefish.WindowDebug1',
     '/org/cutefish/WindowDebug1', "the window debug service of Cutefish's compositor", None, None),
]


def _fake_dbus_modules(monkeypatch, bus):
    """A dbus module whose SessionBus() is the given fake bus, also for the constructors'
    'from dbus.exceptions import DBusException'."""
    fake_dbus = types.ModuleType('dbus')
    fake_exceptions = types.ModuleType('dbus.exceptions')
    fake_exceptions.DBusException = FakeDBusException
    fake_dbus.exceptions = fake_exceptions
    fake_dbus.SessionBus = lambda: bus
    fake_dbus.Interface = lambda proxy, name: ('interface', proxy, name)
    monkeypatch.setitem(sys.modules, 'dbus', fake_dbus)
    monkeypatch.setitem(sys.modules, 'dbus.exceptions', fake_exceptions)
    monkeypatch.setattr(window_context, 'dbus', fake_dbus)


@pytest.mark.parametrize('provider_class, bus_name, object_path, service_desc, iface_attr, '
                         'iface_name', PROVIDERS, ids=[entry[0].__name__ for entry in PROVIDERS])
def test_each_provider_goes_through_the_wait(wait_env, monkeypatch, provider_class, bus_name,
                                             object_path, service_desc, iface_attr, iface_name):
    recorder, install = wait_env
    fake_time = install([3, 3, 3, 3, 3])
    bus = FakeBus(failures=5)
    _fake_dbus_modules(monkeypatch, bus)
    provider = provider_class()
    assert bus.calls == [(bus_name, object_path)] * 6
    assert fake_time.pauses == _pauses_asked(5)
    if iface_attr:
        assert getattr(provider, iface_attr) == ('interface', bus.answer, iface_name)
    where = f"'{bus_name}' (object '{object_path}')"
    capital_desc = service_desc[:1].upper() + service_desc[1:]
    assert recorder.normal() == [
        ('error', f"CTX_WAIT: Waiting for {service_desc} on D-Bus at {where}, which tells the "
                  "keymapper which window has focus. No key is remapped and no input device is "
                  "grabbed until it answers; trying again every 0.25 s for the first 5 s, then "
                  f"every 3 s. D-Bus error: {_service_unknown(bus_name)}"),
        ('info', f"CTX_WAIT: {capital_desc} answered on D-Bus at {where} after 15 s; "
                 "remapping starts."),
    ]


CHILD_SOURCE = '''
import sys, time, types
sys.dont_write_bytecode = True
sys.path.insert(0, {src!r})

class FakeDBusException(Exception):
    pass

class DeadBus:
    def get_object(self, bus_name, object_path):
        raise FakeDBusException('name has no owner')

fake_dbus = types.ModuleType('dbus')
fake_exceptions = types.ModuleType('dbus.exceptions')
fake_exceptions.DBusException = FakeDBusException
fake_dbus.exceptions = fake_exceptions
fake_dbus.SessionBus = DeadBus
fake_dbus.Interface = lambda proxy, name: None
sys.modules['dbus'] = fake_dbus
sys.modules['dbus.exceptions'] = fake_exceptions

from xwaykeyz.lib import logger
from xwaykeyz.lib import window_context
logger.FLUSH = {flush!r}
if {fast!r}:
    # Minutes of waiting in a fraction of a second: each real pause of 20 ms moves the
    # wait's clock by the next of these uneven steps
    fake_now = [700.0]
    fake_steps = [47, 3, 61.5, 3, 3, 118, 2.25]
    window_context._dbus_wait_clock = lambda: fake_now[0]
    def fast_sleep(seconds):
        time.sleep(0.02)
        fake_now[0] += fake_steps[0]
        fake_steps.append(fake_steps.pop(0))
    window_context._dbus_wait_sleep = fast_sleep
window_context.Wl_COSMIC_WindowContext()
print('the wait ended', flush=True)
'''

READY_TIMEOUT_S = 20    # imports in a loaded machine's child
EXIT_TIMEOUT_S = 10


def _signal_during_the_wait(sig, fast, ready_text):
    """Start a child that waits for a bus that never answers, send it sig once ready_text is in
    its output, return its exit status, its output and the seconds from the signal to its end."""
    child = subprocess.Popen([sys.executable, '-I', '-c',
                              CHILD_SOURCE.format(src=SRC_DIR, fast=fast, flush=True)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    try:
        seen = b''
        while ready_text not in seen:
            ready, _, _ = select.select([child.stdout], [], [], READY_TIMEOUT_S)
            assert ready, f'no {ready_text!r} from the child within {READY_TIMEOUT_S} s: {seen!r}'
            chunk = os.read(child.stdout.fileno(), 4096)
            assert chunk, f'the child closed its stdout before {ready_text!r}: {seen!r}'
            seen += chunk
        signalled_at = time.monotonic()
        child.send_signal(sig)
        stdout, stderr = child.communicate(timeout=EXIT_TIMEOUT_S)
        return child.returncode, seen + stdout, stderr, time.monotonic() - signalled_at
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=EXIT_TIMEOUT_S)


# At the first line, and after minutes of (fast) waiting past the 5 minute reminder
SIGNAL_POINTS = [(False, b'CTX_WAIT: Waiting for'),
                 (True, b'(reminder) Still waiting after 3')]
SIGNAL_POINT_IDS = ['first-line', 'after-minutes']


@pytest.mark.parametrize('fast, ready_text', SIGNAL_POINTS, ids=SIGNAL_POINT_IDS)
def test_sigterm_during_the_wait(fast, ready_text):
    """No handler is installed before the grab, so SIGTERM ends the wait at once."""
    status, stdout, _stderr, seconds = _signal_during_the_wait(signal.SIGTERM, fast, ready_text)
    assert status == -signal.SIGTERM
    assert b'the wait ended' not in stdout
    assert seconds < 5


@pytest.mark.parametrize('fast, ready_text', SIGNAL_POINTS, ids=SIGNAL_POINT_IDS)
def test_sigint_during_the_wait(fast, ready_text):
    """Ctrl+C raises KeyboardInterrupt out of the wait, which ends the process."""
    status, stdout, stderr, seconds = _signal_during_the_wait(signal.SIGINT, fast, ready_text)
    assert status != 0
    assert b'KeyboardInterrupt' in stderr
    assert b'the wait ended' not in stdout
    assert seconds < 5


LATE_CHILD_SOURCE = '''
import sys, types
sys.dont_write_bytecode = True
sys.path.insert(0, {src!r})

fake_now = [500.0]

class FakeDBusException(Exception):
    def get_dbus_name(self):
        return 'org.freedesktop.DBus.Error.NameHasNoOwner'

class LateBus:
    """Answers once the wait's clock reaches 7 minutes and a bit after the start."""
    def get_object(self, bus_name, object_path):
        if fake_now[0] < 500.0 + 421:
            raise FakeDBusException('name has no owner')
        return ('proxy', bus_name, object_path)

fake_dbus = types.ModuleType('dbus')
fake_exceptions = types.ModuleType('dbus.exceptions')
fake_exceptions.DBusException = FakeDBusException
fake_dbus.exceptions = fake_exceptions
fake_dbus.SessionBus = LateBus
fake_dbus.Interface = lambda proxy, name: ('interface', proxy, name)
sys.modules['dbus'] = fake_dbus
sys.modules['dbus.exceptions'] = fake_exceptions

# Anything that would grab an input device or create a virtual one says so and refuses
import evdev
def refuse(what):
    def refused(*args, **kwargs):
        print('CREATED OR GRABBED: ' + what, flush=True)
        raise RuntimeError(what + ' refused in this test')
    return refused
evdev.InputDevice.__init__ = refuse('InputDevice')
evdev.InputDevice.grab = refuse('grab')
evdev.UInput.__init__ = refuse('UInput')

from xwaykeyz import config_api
from xwaykeyz.lib import logger
from xwaykeyz.lib import window_context
logger.FLUSH = True
config_api._ENVIRON['session_type'] = 'wayland'
config_api._ENVIRON['wl_compositor'] = 'cosmic-comp'
window_context._dbus_wait_clock = lambda: fake_now[0]
fake_steps = [3, 3, 3.5, 2.5, 3, 3, 1, 3, 3, 3, 5]
def fake_sleep(seconds):
    fake_now[0] += fake_steps[0]
    fake_steps.append(fake_steps.pop(0))
window_context._dbus_wait_sleep = fake_sleep

from xwaykeyz import transform
from xwaykeyz.input import main_loop    # builds the provider, as cli.main() does after the config
assert transform.window_context.iface_toshy_svc[0] == 'interface'
print('the wait ended', flush=True)
'''


def test_late_answer_lets_the_start_go_on():
    """The provider is built when input.py is imported, before main_loop() can grab a device.
    A service that answers after 7 minutes of uneven pauses: the import finishes with the
    provider built, after six lines (the first line, reminders at the first failed attempts at
    or after 15, 30, 60 and 300 s, and the answer line), with no exit."""
    child = subprocess.run([sys.executable, '-I', '-c', LATE_CHILD_SOURCE.format(src=SRC_DIR)],
                           stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=READY_TIMEOUT_S + EXIT_TIMEOUT_S)
    stdout_lines = child.stdout.decode('utf-8', 'replace').splitlines()
    assert child.returncode == 0, (child.returncode, stdout_lines, child.stderr[-2000:])
    where = "'org.toshy.Cosmic' (object '/org/toshy/Cosmic')"
    wait_lines = [line for line in stdout_lines if 'CTX_WAIT' in line]
    reminder = ("(EE) CTX_WAIT: (reminder) Still waiting after {} s for the Toshy COSMIC D-Bus "
                f"service on D-Bus at {where}; no key is remapped until it answers. Latest "
                "D-Bus error: name has no owner (The service is probably not running.)")
    assert wait_lines == [
        "(EE) CTX_WAIT: Waiting for the Toshy COSMIC D-Bus service on D-Bus at "
        f"{where}, which tells the keymapper which window has focus. No key is remapped and no "
        "input device is grabbed until it answers; trying again every 0.25 s for the first 5 s, "
        "then every 3 s. D-Bus error: name has no owner",
        reminder.format(15),
        reminder.format(33),
        reminder.format(61),
        reminder.format(300),
        f"(--) CTX_WAIT: The Toshy COSMIC D-Bus service answered on D-Bus at {where} after "
        "421 s; remapping starts.",
    ]
    assert stdout_lines[-1] == 'the wait ended'
    assert not any('CREATED OR GRABBED' in line for line in stdout_lines)
    assert b'Traceback' not in child.stderr


PIPE_READ_TIMEOUT_S = 10    # far longer than the first line takes (about 1 s of real waiting)
PIPE_MOST_LINES_AT_ONCE = 12

# With the real clock: the first line after about 1 s of real waiting. With the fast clock: the
# first line, then a reminder after minutes of (fast) waiting.
PIPE_POINTS = [(False, [b'CTX_WAIT: Waiting for']),
               (True, [b'CTX_WAIT: Waiting for', b'(reminder) Still waiting after 3'])]


@pytest.mark.parametrize('fast, wanted_texts', PIPE_POINTS, ids=['real-clock', 'fast-clock'])
def test_lines_reach_a_pipe_during_the_wait(fast, wanted_texts):
    """stdout is a pipe, the --flush option is off and PYTHONUNBUFFERED is not set, so Python
    holds what is printed in its buffer: the reader still gets each line while the wait goes
    on, because the wait flushes after each line a user sees."""
    env = {key: value for key, value in os.environ.items() if key != 'PYTHONUNBUFFERED'}
    child = subprocess.Popen([sys.executable, '-I', '-c',
                              CHILD_SOURCE.format(src=SRC_DIR, fast=fast, flush=False)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=env)
    try:
        seen = b''
        deadline = time.monotonic() + PIPE_READ_TIMEOUT_S + READY_TIMEOUT_S
        for wanted in wanted_texts:
            while wanted not in seen:
                remaining = deadline - time.monotonic()
                assert remaining > 0, f'{wanted!r} did not reach the pipe in time: {seen!r}'
                ready, _, _ = select.select([child.stdout], [], [], remaining)
                assert ready, f'{wanted!r} did not reach the pipe in time: {seen!r}'
                chunk = os.read(child.stdout.fileno(), 4096)
                assert chunk, f'the child closed its stdout before {wanted!r}: {seen!r}'
                seen += chunk
            assert child.poll() is None, 'the wait ended; the line should come during it'
            # Line by line, not a buffer's worth at once (about 20 of these lines fill
            # Python's 8 KiB buffer): the reminder wanted is the third line
            assert seen.count(b'\n') <= PIPE_MOST_LINES_AT_ONCE, seen
    finally:
        child.kill()
        child.wait(timeout=EXIT_TIMEOUT_S)
        child.stdout.close()


# End of file #
