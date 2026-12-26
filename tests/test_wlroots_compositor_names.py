#!/usr/bin/env python3
"""
tests/test_wlroots_compositor_names.py

Compositors that offer the 'zwlr_foreign_toplevel_manager_v1' interface by
their source: the registry must map each name, as the process is called, to
the wlroots provider. No D-Bus is used.

Run directly:  python3 tests/test_wlroots_compositor_names.py
"""

__version__ = '20261225'

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from xwaykeyz import config_api
from xwaykeyz.lib import window_context

PROVIDER_CLASS      = window_context.Wl_Wlroots_WindowContext
REGISTRY            = window_context.WindowContextProviderInterface._environment_registry
COMPOSITOR_NAMES    = ( 'cwc', 'driftwm', 'kylin-wlcom', 'mango', 'phoc', 'pinnacle',
                        'scroll', 'somewm')


def test_names_map_to_the_wlroots_provider() -> bool:
    supported_environments = config_api.get_all_supported_environments()
    for name in COMPOSITOR_NAMES:
        environment = ('wayland', name)
        assert REGISTRY.get(environment) is PROVIDER_CLASS, environment
        assert environment in supported_environments, environment
    return True


if __name__ == '__main__':
    test_names_map_to_the_wlroots_provider()
    print('Score: 1/1 test groups passed')

# End of file #
