#!/usr/bin/env python3
"""
tests/test_unsupported_environment_exit.py

A config that asks environ_api() for a session type and window manager pair
with no window context provider makes the keymapper exit with status 78
(EXIT_UNSUPPORTED_ENVIRONMENT), so a service manager can stop restarting it.

- environ_api() raises SystemExit(78) for unsupported pairs of different
  shapes, logs why with the names quoted, and leaves _ENVIRON as it was.
- Supported pairs, in odd capitalization, do not exit.
- cli.main() lets the status 78 through from the config it executes, and
  still turns any other exit from the config into status 1.

The real process is not started: cli.main() checks and opens /dev/uinput
before it reads the config. Here main() runs in-process with those checks
replaced, the uid reported as an ordinary user, and xwaykeyz.input replaced
by a module whose main_loop refuses to run, so no input device is touched.
The config files live in a temporary folder of this run. Everything replaced
is restored afterwards.

Standalone-style tests: each test function prints what it checks, returns
True/False, and main() accumulates the score. Also collectable by pytest.

Run directly:  python3 tests/test_unsupported_environment_exit.py
"""

__version__ = '20261221'

import io
import os
import sys
import types
import tempfile
import contextlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz import cli
from xwaykeyz import config_api
from xwaykeyz.lib.exit_status import EXIT_UNSUPPORTED_ENVIRONMENT

UNSUPPORTED_PAIRS = [
    # (session_type, wl_compositor)
    ('wayland',     'nosuchcompositor'),        # unknown compositor
    ('wayland',     ' '),                       # empty-ish name (blank, but not empty)
    ('WAYLAND',     'XfWl5'),                   # odd case, a near miss of a known name
    ('mir',         'kwin_wayland'),            # known compositor, unknown session type
    ('wayland',     'sway '),                   # a known name with a trailing space
]

SUPPORTED_PAIRS = [
    ('X11',         None),
    ('Wayland',     'KWin_Wayland'),
]


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _call_environ_api(session_type, wl_compositor):
    """Return (exit code or None, captured output); _ENVIRON is restored either way."""
    saved_environ = dict(config_api._ENVIRON)
    output_buf = io.StringIO()
    exit_code = None
    try:
        with contextlib.redirect_stdout(output_buf):
            config_api.environ_api(session_type=session_type, wl_compositor=wl_compositor)
    except SystemExit as exit_exc:
        exit_code = exit_exc.code
    finally:
        changed = dict(config_api._ENVIRON) != saved_environ
        config_api._ENVIRON.clear()
        config_api._ENVIRON.update(saved_environ)
    return exit_code, output_buf.getvalue(), changed


def test_constant_is_78() -> bool:
    print("== the exit status for an unsupported environment is 78 (EX_CONFIG) ==")
    all_ok = _report('EXIT_UNSUPPORTED_ENVIRONMENT == 78', EXIT_UNSUPPORTED_ENVIRONMENT == 78)
    assert all_ok
    return all_ok


def test_unsupported_pairs_exit_with_78() -> bool:
    print("== environ_api() exits with status 78 for unsupported pairs ==")
    all_ok = True
    for session_type, wl_compositor in UNSUPPORTED_PAIRS:
        exit_code, output_str, changed = _call_environ_api(session_type, wl_compositor)
        label = f'({session_type!r}, {wl_compositor!r})'
        all_ok = _report(f'{label}: exit code {exit_code!r}', exit_code == 78) and all_ok
        all_ok = _report(f'{label}: _ENVIRON left as it was', not changed) and all_ok
        all_ok = _report(f'{label}: says restarting will not help',
                         'Restarting will not help' in output_str) and all_ok
        quoted_name = f"'{wl_compositor.casefold()}'"
        all_ok = _report(f'{label}: names the compositor quoted as {quoted_name}',
                         quoted_name in output_str) and all_ok
    assert all_ok
    return all_ok


def test_supported_pairs_do_not_exit() -> bool:
    print("== environ_api() does not exit for supported pairs ==")
    all_ok = True
    for session_type, wl_compositor in SUPPORTED_PAIRS:
        exit_code, output_str, _changed = _call_environ_api(session_type, wl_compositor)
        label = f'({session_type!r}, {wl_compositor!r})'
        all_ok = _report(f'{label}: no exit (got {exit_code!r})', exit_code is None) and all_ok
        all_ok = _report(f'{label}: no unsupported message',
                         'Unsupported environment' not in output_str) and all_ok
    assert all_ok
    return all_ok


def _refusing_main_loop(*args, **kwargs):
    raise AssertionError('main_loop reached: the config did not stop the keymapper')


@contextlib.contextmanager
def _cli_without_devices(config_path):
    """Run cli.main() on config_path with no device access and no root check."""
    saved_argv         = sys.argv
    saved_getuid       = os.getuid
    saved_exists       = cli.uinput_device_exists
    saved_access       = cli.has_access_to_uinput
    saved_input_module = sys.modules.get('xwaykeyz.input')
    saved_environ      = dict(config_api._ENVIRON)
    stub_input = types.ModuleType('xwaykeyz.input')
    stub_input.main_loop = _refusing_main_loop
    try:
        sys.argv                    = ['xwaykeyz', '--config', config_path]
        os.getuid                   = lambda: 1000
        cli.uinput_device_exists    = lambda: True
        cli.has_access_to_uinput    = lambda: True
        sys.modules['xwaykeyz.input'] = stub_input
        yield
    finally:
        sys.argv                    = saved_argv
        os.getuid                   = saved_getuid
        cli.uinput_device_exists    = saved_exists
        cli.has_access_to_uinput    = saved_access
        if saved_input_module is None:
            sys.modules.pop('xwaykeyz.input', None)
        else:
            sys.modules['xwaykeyz.input'] = saved_input_module
        config_api._ENVIRON.clear()
        config_api._ENVIRON.update(saved_environ)


def _run_cli_on_config(config_text):
    """Write config_text to a config file of this run and return cli.main()'s exit code."""
    with tempfile.TemporaryDirectory(prefix='xwaykeyz-exit-status-') as temp_dir:
        config_path = os.path.join(temp_dir, 'config.py')
        with open(config_path, 'w', encoding='utf-8') as config_file:
            config_file.write(config_text)
        exit_code = 'no exit'
        with _cli_without_devices(config_path), contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.main()
            except SystemExit as exit_exc:
                exit_code = exit_exc.code
        return exit_code


def test_cli_main_passes_78_through() -> bool:
    print("== cli.main() exits with status 78 when the config names an unsupported pair ==")
    all_ok = True
    for session_type, wl_compositor in UNSUPPORTED_PAIRS[:3]:
        config_text = (f"environ_api(session_type={session_type!r}, "
                       f"wl_compositor={wl_compositor!r})\n")
        exit_code = _run_cli_on_config(config_text)
        all_ok = _report(f'({session_type!r}, {wl_compositor!r}): exit code {exit_code!r}',
                         exit_code == 78) and all_ok
    assert all_ok
    return all_ok


def test_cli_main_other_config_exits_stay_1() -> bool:
    print("== cli.main() still exits with status 1 for other failures in the config ==")
    config_cases = [
        ('the config calls sys.exit(3)',       "import sys\nsys.exit(3)\n"),
        ('the config raises ValueError',       "raise ValueError('broken config')\n"),
        ('wayland with no compositor at all',  "environ_api(session_type='wayland')\n"),
    ]
    all_ok = True
    for label, config_text in config_cases:
        exit_code = _run_cli_on_config(config_text)
        all_ok = _report(f'{label}: exit code {exit_code!r}', exit_code == 1) and all_ok
    assert all_ok
    return all_ok


def main() -> int:
    test_functions = [
        test_constant_is_78,
        test_unsupported_pairs_exit_with_78,
        test_supported_pairs_do_not_exit,
        test_cli_main_passes_78_through,
        test_cli_main_other_config_exits_stay_1,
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
