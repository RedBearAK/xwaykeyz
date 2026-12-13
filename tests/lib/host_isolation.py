"""
Keep the keymapper's tests from reading the machine that runs them.

- Window context: the keymapper reads its provider from
  transform.window_context, which is the real X11 provider by default. It
  would ask the display of the machine running the tests (no display: every
  key passes through unmapped; a display: the developer's focused window).
  The mock in lib.xorg_mock answers with the window set by window() instead.
- Pointer monitor: suspending a modifier opens every pointer device under
  /dev/input to watch for clicks, so a mouse moved during a test run could
  resume suspended keys. The device list it reads is made empty, so no
  device is opened; the monitor's own logic still runs.

install() is called by tests/conftest.py for pytest runs and by lib.api for
test files run on their own.
"""


def _no_input_devices(*args, **kwargs):
    return []


def install():
    from lib import xorg_mock
    from xwaykeyz import pointer_monitor
    xorg_mock.install()
    pointer_monitor.list_devices = _no_input_devices
