#!/usr/bin/env python3
"""
tests/test_wlroots_xfwl4_environment.py

Xfce 4.22 brings its own Wayland compositor, 'xfwl4', which offers the
'zwlr_foreign_toplevel_manager_v1' interface the wlroots provider reads
(through the Toshy Wlroots D-Bus service). The compositor name a config
passes to environ_api() must select that provider.

- ('wayland', 'xfwl4') is listed by Wl_Wlroots_WindowContext and the
  registry maps it to that class.
- environ_api() with the names in other capitalization stores the
  lower-cased pair, and make_provider() builds the wlroots provider for it.

No D-Bus is used: the provider's constructor is replaced for the duration
of the test, and the module state that environ_api() and make_provider()
change (_ENVIRON, the one-provider-per-process flag) is restored afterwards.

Standalone-style tests: each test function prints what it checks, returns
True/False, and main() accumulates the score. Also collectable by pytest.

Run directly:  python3 tests/test_wlroots_xfwl4_environment.py
"""

__version__ = '20261221'

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz import config_api
from xwaykeyz.lib import window_context

PROVIDER_CLASS      = window_context.Wl_Wlroots_WindowContext
INTERFACE_CLASS     = window_context.WindowContextProviderInterface
ENVIRONMENT         = ('wayland', 'xfwl4')


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def test_registered_for_xfwl4() -> bool:
    print("== the wlroots provider is registered for ('wayland', 'xfwl4') ==")
    all_ok = _report('listed among its supported environments',
                     ENVIRONMENT in PROVIDER_CLASS.get_supported_environments())
    all_ok = _report('the registry maps it to the wlroots provider',
                     INTERFACE_CLASS._environment_registry.get(ENVIRONMENT) is PROVIDER_CLASS) and all_ok
    all_ok = _report('environ_api sees it as supported',
                     ENVIRONMENT in config_api.get_all_supported_environments()) and all_ok
    assert all_ok
    return all_ok


def test_environ_api_selects_wlroots_provider() -> bool:
    print("== environ_api('Wayland', 'XfWl4') leads make_provider to the wlroots provider ==")
    constructed_lst     = []

    def _constructor_without_dbus(self):
        constructed_lst.append(type(self))

    saved_environ       = dict(config_api._ENVIRON)
    saved_used_flag     = INTERFACE_CLASS._instantiation_used
    saved_constructor   = PROVIDER_CLASS.__dict__['__init__']
    try:
        INTERFACE_CLASS._instantiation_used = False
        PROVIDER_CLASS.__init__ = _constructor_without_dbus
        config_api.environ_api(session_type='Wayland', wl_compositor='XfWl4')
        stored_pair = (config_api._ENVIRON['session_type'], config_api._ENVIRON['wl_compositor'])
        all_ok = _report(f'stored pair is lower-cased: {stored_pair!r}', stored_pair == ENVIRONMENT)
        provider = INTERFACE_CLASS.make_provider(*stored_pair)
        all_ok = _report('make_provider returns a wlroots provider',
                         type(provider) is PROVIDER_CLASS) and all_ok
        all_ok = _report('its constructor ran once', constructed_lst == [PROVIDER_CLASS]) and all_ok
    finally:
        PROVIDER_CLASS.__init__ = saved_constructor
        INTERFACE_CLASS._instantiation_used = saved_used_flag
        config_api._ENVIRON.clear()
        config_api._ENVIRON.update(saved_environ)
    assert all_ok
    return all_ok


def main() -> int:
    test_functions = [
        test_registered_for_xfwl4,
        test_environ_api_selects_wlroots_provider,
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
