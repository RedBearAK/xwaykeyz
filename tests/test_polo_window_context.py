"""Tests for the error lines of the Polo window context provider.
xwaykeyz/tests/test_polo_window_context.py

Wl_Polo_WindowContext asks the Toshy Polo D-Bus service for the focused window.
When the service has no window information it answers with placeholders (and,
in newer services, a 'problem' entry). The provider then logs an error line on
the first occurrence, when the reason changes, and as a reminder when the count
of further lookups with the same reason reaches a threshold (15, then re-rolled
with randint(12, 17) as the GNOME provider does), and one line when window
information is available again.
The returned context is unchanged, so general remapping keeps working.

No D-Bus is used: the provider is built without its constructor and given a
fake interface object; its logging state comes from init_problem_logging, which
the constructor calls too. randint is patched to fixed values, nothing sleeps.

Standalone-style tests: each test function prints what it checks, returns
True/False, and main() accumulates the score. Also collectable by pytest.

Run directly:  python3 tests/test_polo_window_context.py
"""

__version__ = '20261129'

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz.lib import window_context

PROVIDER_CLASS      = window_context.Wl_Polo_WindowContext
PLACEHOLDER_APP     = 'ERR_no_polo_app_class'
PLACEHOLDER_TITLE   = 'ERR_no_polo_wdw_title'
MISSING_PROBLEM     = "No Polo window information: state file '/run/user/1000/x/state.json' is missing."
STALE_PROBLEM       = "No Polo window information: state file '/run/user/1000/x/state.json' is stale."


class FakeDBusException(Exception):
    pass


class FakeInterface:
    """Stands in for the dbus.Interface; answers with the reply set by the test."""
    def __init__(self):
        self.reply = {}

    def GetActiveWindow(self, timeout=None):
        return dict(self.reply)


class FakeRandint:
    """Stands in for random.randint; hands out the thresholds set by the test."""
    def __init__(self):
        self.values = []
        self.calls = []     # (low, high)

    def __call__(self, low, high):
        self.calls.append((low, high))
        return self.values.pop(0)


class LineRecorder:
    def __init__(self):
        self.lines = []     # (level, text)

    def error(self, *args, **kwargs):
        self.lines.append(('error', ' '.join(str(arg) for arg in args)))

    def info(self, *args, **kwargs):
        self.lines.append(('info', ' '.join(str(arg) for arg in args)))

    def debug(self, *args, **kwargs):
        pass


class Setup:
    """A provider with a fake interface, fixed thresholds and recorded log lines."""
    def __enter__(self):
        self.saved = (window_context.error, window_context.info, window_context.debug, window_context.randint)
        self.recorder = LineRecorder()
        self.randint = FakeRandint()
        window_context.error = self.recorder.error
        window_context.info = self.recorder.info
        window_context.debug = self.recorder.debug
        window_context.randint = self.randint
        provider = PROVIDER_CLASS.__new__(PROVIDER_CLASS)
        provider.DBusException      = FakeDBusException
        provider.app_id             = None
        provider.title              = None
        provider.toshy_dbus_obj     = 'org.toshy.Polo'
        provider.toshy_dbus_path    = '/org/toshy/Polo'
        provider.dbus_svc_name      = 'Toshy Polo D-Bus service'
        provider.init_problem_logging()     # the constructor's own starting values
        provider.iface_toshy_svc    = FakeInterface()
        self.provider = provider
        return self

    def __exit__(self, *exc_info):
        (window_context.error, window_context.info,
            window_context.debug, window_context.randint) = self.saved
        return False

    def ask(self, reply):
        self.provider.iface_toshy_svc.reply = reply
        return self.provider.get_window_context()


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _problem_reply(problem):
    return {'app_id': PLACEHOLDER_APP, 'title': PLACEHOLDER_TITLE, 'problem': problem}


WINDOW_REPLY = {'app_id': 'org.mate.Terminal', 'title': 'Terminal', 'problem': ''}


def test_normal_reply_logs_nothing() -> bool:
    print('== normal and no-window replies log nothing ==')
    with Setup() as setup:
        context = setup.ask(WINDOW_REPLY)
        setup.ask({'app_id': '', 'title': '', 'problem': ''})
        setup.ask({'app_id': 'org.mate.Terminal', 'title': 'Terminal'})
        all_ok = _report('context of the window',
                         context == {'wm_class': 'org.mate.Terminal', 'wm_name': 'Terminal',
                                     'wndw_ctxt_error': False})
        all_ok = _report('no line', setup.recorder.lines == []) and all_ok
    assert all_ok
    return all_ok


def test_first_occurrence_and_repeat() -> bool:
    print('== first occurrence logs one error, repeats below the threshold log none ==')
    with Setup() as setup:
        context = setup.ask(_problem_reply(MISSING_PROBLEM))
        lines_after_first = list(setup.recorder.lines)
        for _ in range(14):     # lookups 2 to 15: counts 1 to 14, under the threshold of 15
            setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('context passes the placeholders, no error context',
                         context == {'wm_class': PLACEHOLDER_APP, 'wm_name': PLACEHOLDER_TITLE,
                                     'wndw_ctxt_error': False})
        all_ok = _report('one error line naming the provider and the reason',
                         len(lines_after_first) == 1 and lines_after_first[0][0] == 'error'
                         and lines_after_first[0][1] == (
                             f'POLO_DBUS_SVC: App-specific shortcuts will not match. {MISSING_PROBLEM}')) and all_ok
        all_ok = _report('no new line below the threshold', setup.recorder.lines == lines_after_first) and all_ok
        all_ok = _report('no threshold re-rolled yet', setup.randint.calls == []) and all_ok
    assert all_ok
    return all_ok


def test_reminder_at_threshold() -> bool:
    print('== the same problem logs a reminder when the count reaches the threshold ==')
    with Setup() as setup:
        setup.randint.values = [12, 17]
        setup.ask(_problem_reply(MISSING_PROBLEM))             # lookup 1: first line
        for _ in range(14):                                     # lookups 2 to 15
            setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('nothing just before the threshold', len(setup.recorder.lines) == 1)
        setup.ask(_problem_reply(MISSING_PROBLEM))             # lookup 16: count 15
        all_ok = _report('reminder at the threshold',
                         len(setup.recorder.lines) == 2 and setup.recorder.lines[1][0] == 'error'
                         and setup.recorder.lines[1][1] == (
                             f'POLO_DBUS_SVC: (reminder) App-specific shortcuts will not match. {MISSING_PROBLEM}')) and all_ok
        all_ok = _report('threshold re-rolled with randint(12, 17)',
                         setup.randint.calls == [(12, 17)]) and all_ok
        for _ in range(11):                                     # lookups 17 to 27: counts 1 to 11
            setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('nothing below the re-rolled threshold of 12', len(setup.recorder.lines) == 2) and all_ok
        setup.ask(_problem_reply(MISSING_PROBLEM))             # lookup 28: count 12
        all_ok = _report('reminder at the re-rolled threshold',
                         len(setup.recorder.lines) == 3
                         and setup.recorder.lines[2][1].startswith('POLO_DBUS_SVC: (reminder) App-specific')) and all_ok
        all_ok = _report('threshold re-rolled again', setup.randint.calls == [(12, 17), (12, 17)]) and all_ok
        for _ in range(16):                                     # counts 1 to 16, under 17
            setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('nothing below the next threshold of 17', len(setup.recorder.lines) == 3) and all_ok
    assert all_ok
    return all_ok


def test_changed_problem() -> bool:
    print('== a changed reason logs at once and restarts the count ==')
    with Setup() as setup:
        setup.ask(_problem_reply(MISSING_PROBLEM))
        for _ in range(10):
            setup.ask(_problem_reply(MISSING_PROBLEM))
        setup.ask(_problem_reply(STALE_PROBLEM))
        all_ok = _report('second line with the new reason, not a reminder',
                         len(setup.recorder.lines) == 2 and setup.recorder.lines[1][0] == 'error'
                         and '(reminder)' not in setup.recorder.lines[1][1]
                         and setup.recorder.lines[1][1].endswith(STALE_PROBLEM))
        for _ in range(14):     # counts 1 to 14 for the new reason
            setup.ask(_problem_reply(STALE_PROBLEM))
        all_ok = _report('count restarted: nothing at 14 more lookups', len(setup.recorder.lines) == 2) and all_ok
    assert all_ok
    return all_ok


def test_recovery_line() -> bool:
    print('== window information arriving again logs one line ==')
    with Setup() as setup:
        for _ in range(10):
            setup.ask(_problem_reply(MISSING_PROBLEM))
        setup.ask(WINDOW_REPLY)
        setup.ask(WINDOW_REPLY)
        setup.ask({'app_id': '', 'title': '', 'problem': ''})
        all_ok = _report('one recovery line, shown without verbose mode (info)',
                         len(setup.recorder.lines) == 2 and setup.recorder.lines[1] == (
                             'info', 'POLO_DBUS_SVC: Window information from the Polo provider is '
                             'available again, app-specific shortcuts match again.'))
        setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('the same problem after recovery logs at once',
                         len(setup.recorder.lines) == 3 and setup.recorder.lines[2][0] == 'error'
                         and '(reminder)' not in setup.recorder.lines[2][1]) and all_ok
        for _ in range(14):     # counts 1 to 14 after the new first line
            setup.ask(_problem_reply(MISSING_PROBLEM))
        all_ok = _report('after the recovery the next problem was a first occurrence: no reminder in 14 more lookups',
                         len(setup.recorder.lines) == 3) and all_ok
    assert all_ok
    return all_ok


def test_older_service_without_problem_entry() -> bool:
    print('== an older service sends only the placeholders ==')
    with Setup() as setup:
        context = setup.ask({'app_id': PLACEHOLDER_APP, 'title': PLACEHOLDER_TITLE})
        setup.ask({'app_id': PLACEHOLDER_APP, 'title': PLACEHOLDER_TITLE})
        all_ok = _report('placeholders pass through',
                         context == {'wm_class': PLACEHOLDER_APP, 'wm_name': PLACEHOLDER_TITLE,
                                     'wndw_ctxt_error': False})
        all_ok = _report('one error line pointing at the service log',
                         len(setup.recorder.lines) == 1 and setup.recorder.lines[0] == (
                             'error', 'POLO_DBUS_SVC: App-specific shortcuts will not match. '
                             'No window information from the Polo provider, and the Toshy Polo '
                             "D-Bus service gave no reason; see its log (on systemd: "
                             "'journalctl --user -u toshy-polo-dbus').")) and all_ok
        setup.ask({'app_id': 'org.mate.Terminal', 'title': 'Terminal'})
        all_ok = _report('recovery line when a window arrives',
                         len(setup.recorder.lines) == 2 and setup.recorder.lines[1][0] == 'info') and all_ok
    assert all_ok
    return all_ok


def test_registered_for_polo() -> bool:
    print("== the provider is registered for ('wayland', 'polo') ==")
    environment = ('wayland', 'polo')
    all_ok = _report('listed among its supported environments',
                     environment in PROVIDER_CLASS.get_supported_environments())
    all_ok = _report('the registry maps it to this class',
                     window_context.WindowContextProviderInterface._environment_registry.get(environment)
                     is PROVIDER_CLASS) and all_ok
    assert all_ok
    return all_ok


def test_logger_levels() -> bool:
    print('== error and info print without verbose mode, debug does not ==')
    import io
    import contextlib
    from xwaykeyz.lib import logger
    saved_verbose = logger.VERBOSE
    output = io.StringIO()
    try:
        logger.VERBOSE = False
        with contextlib.redirect_stdout(output):
            logger.error('error text')
            logger.info('info text')
            logger.debug('debug text')
    finally:
        logger.VERBOSE = saved_verbose
    printed = output.getvalue()
    all_ok = _report('error printed', '(EE) error text' in printed)
    all_ok = _report('info printed', '(--) info text' in printed) and all_ok
    all_ok = _report('debug not printed', 'debug text' not in printed) and all_ok
    all_ok = _report('provider uses the logger functions',
                     window_context.error is logger.error and window_context.info is logger.info) and all_ok
    assert all_ok
    return all_ok


def main() -> int:
    test_functions = [
        test_normal_reply_logs_nothing,
        test_first_occurrence_and_repeat,
        test_reminder_at_threshold,
        test_changed_problem,
        test_recovery_line,
        test_older_service_without_problem_entry,
        test_registered_for_polo,
        test_logger_levels,
    ]
    results_lst = []
    for test_function in test_functions:
        try:
            results_lst.append(test_function())
        except AssertionError:
            results_lst.append(False)
        except Exception as test_exc:
            print(f'  [FAIL] {test_function.__name__} raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
