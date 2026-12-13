"""
tests/test_window_walk_depth.py

The X11 provider walks up from the focused window while a window has neither
a class nor a title, or its class says FocusProxy (Java's focus proxy). The
walk is bounded: past _MAX_WINDOW_WALK_STEPS parent steps, or more than
_MAX_FOCUS_PROXY_STEPS FocusProxy windows, or back at a window already seen,
no window is identified (the context of a window that cannot be identified),
logged once per focused window. A window that vanishes during the walk ends
it the same way. Titles are decoded only for the window returned.

Fake Xlib windows stand in for the X server, as in
test_window_context_decoding.py: no display needed.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from Xlib import X, Xatom
from Xlib.error import BadWindow

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib.x_property_reply import property_reply
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import Xorg_WindowContext


LOG = []
_saved_error = None


def setup_function(function=None):
    """Collect window_context error lines in LOG for one test."""
    global _saved_error
    _saved_error = wc_mod.error
    LOG.clear()
    wc_mod.error = lambda *args, **kw: LOG.append(' '.join(str(a) for a in args))


def teardown_function(function=None):
    wc_mod.error = _saved_error


ATOMS = {'_NET_WM_NAME': 300, 'UTF8_STRING': 301, 'COMPOUND_TEXT': 302}
NET_WM_NAME     = ATOMS['_NET_WM_NAME']
UTF8_STRING     = ATOMS['UTF8_STRING']
COMPOUND_TEXT   = ATOMS['COMPOUND_TEXT']
WM_CLASS        = Xatom.WM_CLASS
STRING          = Xatom.STRING
UNIDENTIFIED    = {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': False}


class WalkProperty:
    def __init__(self, prop_type, value):
        self.property_type  = prop_type
        self.value          = value
        self.format         = 8


class WalkTree:
    def __init__(self, parent):
        self.parent = parent


class VanishedWindow(BadWindow):
    """A BadWindow without a server reply behind it."""
    def __init__(self):
        Exception.__init__(self, 'probe BadWindow: the window is gone')

    def __str__(self):
        return 'probe BadWindow: the window is gone'


class WalkWindow:
    """A window answering get_property() from a dict; `vanish_on` names
    the call ('property' or 'tree') that raises BadWindow."""
    next_id = 0x600001

    def __init__(self, props=(), parent=None, vanish_on=None):
        self.id = WalkWindow.next_id
        WalkWindow.next_id += 1
        self.props = {atom: WalkProperty(ptype, data) for atom, ptype, data in props}
        self.parent = parent
        self.vanish_on = vanish_on
        self.reads = []

    def get_property(self, atom, prop_type, long_offset, long_length):
        if self.vanish_on == 'property':
            raise VanishedWindow()
        self.reads.append(atom)
        prop = self.props.get(atom)
        if prop is None:
            return None
        return property_reply(prop.property_type, prop.format, prop.value,
                              prop_type, long_offset, long_length)

    def query_tree(self):
        if self.vanish_on == 'tree':
            raise VanishedWindow()
        return WalkTree(self.parent)


class WalkFocus:
    def __init__(self, window):
        self.focus = window


class WalkDisplay:
    def __init__(self, window):
        self.window = window

    def get_atom(self, name, only_if_exists=False):
        return ATOMS[name]

    def get_input_focus(self):
        return WalkFocus(self.window)


def walk_provider(focused):
    provider = Xorg_WindowContext()
    provider.Window = WalkWindow
    provider._display = WalkDisplay(focused)
    return provider


def app_window(name='probe app', wm_class=b'probeapp\0ProbeApp\0'):
    return WalkWindow([(NET_WM_NAME, UTF8_STRING, name.encode()), (WM_CLASS, STRING, wm_class)])


def focus_proxy(parent, title=b'proxy title'):
    """A Java focus proxy: class FocusProxy, a title of its own."""
    return WalkWindow([(WM_CLASS, STRING, b'FocusProxy\0FocusProxy\0'),
                       (NET_WM_NAME, COMPOUND_TEXT, title)], parent=parent)


def nameless_chain(top, levels):
    """`levels` windows without a class or title under `top`; returns the lowest."""
    window = top
    for _ in range(levels):
        window = WalkWindow([], parent=window)
    return window


def test_java_focus_proxy_and_nested_widgets_work_as_before():
    """Depth 1 (a Java focus proxy), and a focused widget window six levels of
    nameless windows below its top-level window, give the application window."""
    app = app_window()
    ctx = walk_provider(focus_proxy(app)).get_window_context()
    assert ctx == {'wm_class': 'ProbeApp', 'wm_name': 'probe app', 'wndw_ctxt_error': False}, ctx

    other = app_window('nested widgets', b'tkapp\0TkApp\0')
    ctx = walk_provider(nameless_chain(other, 6)).get_window_context()
    assert ctx['wm_class'] == 'TkApp' and ctx['wm_name'] == 'nested widgets', ctx

    # A proxy under a nameless level, under the frame: both kinds of step together
    third = app_window('mixed', b'mixed\0Mixed\0')
    ctx = walk_provider(focus_proxy(nameless_chain(third, 1))).get_window_context()
    assert ctx['wm_class'] == 'Mixed', ctx
    assert LOG == [], LOG


def test_walk_steps_at_the_bound_and_one_past_it():
    """Exactly _MAX_WINDOW_WALK_STEPS steps still find the window; one more is
    a window that cannot be identified, logged once over several queries."""
    bound = Xorg_WindowContext._MAX_WINDOW_WALK_STEPS
    assert bound == 16
    app = app_window('at the bound', b'bound\0Bound\0')
    ctx = walk_provider(nameless_chain(app, bound)).get_window_context()
    assert ctx['wm_class'] == 'Bound', ctx

    app = app_window('past the bound', b'past\0Past\0')
    focused = nameless_chain(app, bound + 1)
    provider = walk_provider(focused)
    results = [provider.get_window_context() for _ in range(3)]
    assert results == [UNIDENTIFIED] * 3, results
    assert len(LOG) == 1 and f'within {bound} parent windows' in LOG[0], LOG
    assert f'{focused.id:#x}' in LOG[0], LOG
    # The walk read nothing above the bound
    assert app.reads == [], app.reads


def test_focus_proxy_steps_at_the_bound_and_one_past_it():
    """_MAX_FOCUS_PROXY_STEPS nested FocusProxy windows still find the
    application window; one more is not identified, logged once."""
    bound = Xorg_WindowContext._MAX_FOCUS_PROXY_STEPS
    assert bound == 2
    app = app_window('two proxies', b'two\0Two\0')
    window = app
    for _ in range(bound):
        window = focus_proxy(window)
    ctx = walk_provider(window).get_window_context()
    assert ctx['wm_class'] == 'Two', ctx

    app = app_window('three proxies', b'three\0Three\0')
    window = app
    for _ in range(bound + 1):
        window = focus_proxy(nameless_chain(window, 1))
    provider = walk_provider(window)
    results = [provider.get_window_context() for _ in range(3)]
    assert results == [UNIDENTIFIED] * 3, results
    assert len(LOG) == 1 and f'More than {bound} nested FocusProxy windows from the focused window up' in LOG[0], LOG
    assert app.reads == [], app.reads


def test_walk_stops_at_a_window_seen_before():
    """A parent chain that comes back to a window (a window tree changing
    under the walk) stops there: not identified, logged once, no loop."""
    first = WalkWindow([])
    second = WalkWindow([], parent=first)
    third = WalkWindow([], parent=second)
    first.parent = third
    provider = walk_provider(first)
    results = [provider.get_window_context() for _ in range(2)]
    assert results == [UNIDENTIFIED] * 2, results
    assert len(LOG) == 1 and f'came back to window {first.id:#x}' in LOG[0], LOG
    assert len(first.reads) == 2 * 2, first.reads     # class and title, once per query


def test_window_that_vanishes_during_the_walk():
    """A BadWindow from a property read or from the parent query ends the walk
    with the context of a window that cannot be identified, without raising."""
    for vanish_on in ('property', 'tree'):
        LOG.clear()
        app = app_window()
        gone = WalkWindow([], parent=app, vanish_on=vanish_on)
        focused = focus_proxy(gone)
        ctx = walk_provider(focused).get_window_context()
        assert ctx == UNIDENTIFIED, (vanish_on, ctx)
        assert len(LOG) == 1 and 'the window is gone' in LOG[0], (vanish_on, LOG)
        assert app.reads == [], (vanish_on, app.reads)


def test_titles_are_decoded_only_for_the_window_returned():
    """Windows stepped over are not asked for their title, and no title on the
    way is decoded; only the classes are."""
    decoded = []
    saved_decode = wc_mod._decode_compound_text_limited

    def counted_decode(data, *args):
        decoded.append(data)
        return saved_decode(data, *args)

    app = WalkWindow([(NET_WM_NAME, COMPOUND_TEXT, b'\x1b-L\xbf app'),
                      (WM_CLASS, STRING, b'probeapp\0ProbeApp\0')])
    middle = focus_proxy(app, title=b'\x1b-L\xbf middle')
    lowest = focus_proxy(middle, title=b'\x1b-L\xbf lowest')
    wc_mod._decode_compound_text_limited = counted_decode
    try:
        ctx = walk_provider(lowest).get_window_context()
    finally:
        wc_mod._decode_compound_text_limited = saved_decode
    assert ctx['wm_name'] == 'П app' and ctx['wm_class'] == 'ProbeApp', ctx
    assert decoded == [b'\x1b-L\xbf app'], decoded
    assert lowest.reads == [WM_CLASS] and middle.reads == [WM_CLASS], (lowest.reads, middle.reads)


# End of file #
