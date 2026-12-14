"""
Window context for tests: the window set with set_window() is what the
keymapper sees. install() puts MockWindowContext where the keymapper reads
its provider (transform.window_context), so no test asks a display or a
compositor, and the focused window of the machine running the tests does
not matter.
"""

_window = None
_wm_name = None

def get_xorg_context():
    return {
        "wm_class": _window or "",
        "wm_name": _wm_name or "",
        "wndw_ctxt_error": False
    }


def set_window(x):
    global _window
    global _wm_name
    _window = x
    _wm_name = x


class MockWindowContext:
    """Stands in for the keymapper's window context provider."""
    def get_window_context(self):
        return get_xorg_context()


def install():
    """Make the keymapper read its window context from this mock."""
    from xwaykeyz import transform
    transform.window_context = MockWindowContext()
