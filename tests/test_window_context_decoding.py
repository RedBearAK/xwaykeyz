#!/usr/bin/env python3
"""
tests/test_window_context_decoding.py

Window titles and classes with undecodable or oddly typed content must never
make a key press disappear or make matching raise.

- Xorg_WindowContext decodes text properties itself: invalid UTF-8 in a
  UTF8_STRING, COMPOUND_TEXT, TEXT or an arbitrary type, STRING as ISO 8859-1,
  WM_CLASS typed UTF8_STRING or without a NUL separator. No exception from
  reading or decoding a property escapes, the FocusProxy parent walk still
  works, and a fallback message is logged once per window, not per query.

Fake Xlib objects stand in for the X server: no display needed, but
python-xlib must be importable. Runnable standalone (accumulates a score in
main) and collectable by pytest (plain asserts).
"""
__version__ = '20261129'

import os
import sys
import random

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from Xlib import X, Xatom
from Xlib.error import BadWindow

from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import (
    Xorg_WindowContext,
    _decode_compound_text,
    _parse_wm_class,
)


LOG = []
wc_mod.error = lambda *args, **kw: LOG.append(' '.join(str(a) for a in args))

ATOMS = {
    '_NET_WM_NAME':         300,
    'UTF8_STRING':          301,
    'COMPOUND_TEXT':        302,
    'TEXT':                 303,
    'PROBE_ARBITRARY_TYPE': 304,
}
NET_WM_NAME     = ATOMS['_NET_WM_NAME']
UTF8_STRING     = ATOMS['UTF8_STRING']
COMPOUND_TEXT   = ATOMS['COMPOUND_TEXT']
TEXT            = ATOMS['TEXT']
ARBITRARY       = ATOMS['PROBE_ARBITRARY_TYPE']
STRING          = Xatom.STRING
WM_NAME         = Xatom.WM_NAME
WM_CLASS        = Xatom.WM_CLASS
CLASS_PROP      = (WM_CLASS, STRING, b'probeinst\0probeclass\0')


class FakeProperty:
    def __init__(self, prop_type, value, fmt=8):
        self.property_type  = prop_type
        self.value          = value
        self.format         = fmt


class FakeTree:
    def __init__(self, parent):
        self.parent = parent


class FakeWindow:
    """Answers get_full_property() from a dict, like a window on an X server."""
    next_id = 0x400001

    def __init__(self, props, parent=None, raises=None):
        self.id = FakeWindow.next_id
        FakeWindow.next_id += 1
        self.props = {atom: FakeProperty(ptype, data) for atom, ptype, data in props}
        self.parent = parent
        self.raises = raises
        self.reads = []

    def get_full_property(self, atom, prop_type, sizehint=10):
        self.reads.append(atom)
        if self.raises is not None:
            raise self.raises
        prop = self.props.get(atom)
        # Like the server: a type mismatch returns the actual type and no data
        if prop is not None and prop_type != X.AnyPropertyType and prop_type != prop.property_type:
            return FakeProperty(prop.property_type, b'', prop.format)
        return prop

    def query_tree(self):
        return FakeTree(self.parent)


class FakeFocus:
    def __init__(self, window):
        self.focus = window


class FakeDisplay:
    def __init__(self, window):
        self.window = window

    def get_atom(self, name, only_if_exists=False):
        return ATOMS[name]

    def get_input_focus(self):
        return FakeFocus(self.window)


class FakeBadWindow(BadWindow):
    """A BadWindow without a server reply behind it."""
    def __init__(self):
        Exception.__init__(self, 'probe BadWindow')

    def __str__(self):
        return 'probe BadWindow'


def bad_window_error():
    return FakeBadWindow()


def make_provider(window):
    provider = Xorg_WindowContext()
    provider.Window = FakeWindow
    provider._display = FakeDisplay(window)
    return provider


def context_for(props, **kw):
    window = FakeWindow(props, **kw)
    provider = make_provider(window)
    return provider.get_window_context(), provider, window


def check_str_context(ctx):
    assert type(ctx['wm_class']) is str, ctx
    assert type(ctx['wm_name']) is str, ctx
    assert ctx['wndw_ctxt_error'] is False, ctx


# ---------------------------------------------------------------------------
# X11 provider
# ---------------------------------------------------------------------------

def test_x11_invalid_utf8_title_is_replaced_not_raised():
    """UTF8_STRING _NET_WM_NAME with invalid bytes decodes with U+FFFD."""
    LOG.clear()
    ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'bad\xff\xfe probe'), CLASS_PROP])
    check_str_context(ctx)
    assert ctx['wm_name'] == 'bad�� probe', ctx
    assert ctx['wm_class'] == 'probeclass', ctx
    # A valid WM_NAME does not replace a present _NET_WM_NAME
    ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'bad\xff'),
                             (WM_NAME, STRING, b'probe ok'), CLASS_PROP])
    assert ctx['wm_name'] == 'bad�', ctx
    assert LOG == [], LOG


def test_x11_other_title_types_decode_to_str():
    """COMPOUND_TEXT, TEXT and an arbitrary type in _NET_WM_NAME give str."""
    cases = [
        (COMPOUND_TEXT, b'probe plain',                     'probe plain'),
        (COMPOUND_TEXT, b'\x1b-Aprobe Caf\xe9',             'probe Café'),
        (COMPOUND_TEXT, b'',                                ''),
        (COMPOUND_TEXT, b'Caf\xc3\xa9',                     'CafÃ©'),
        (TEXT,          b'probe text',                      'probe text'),
        (ARBITRARY,     'probe Café'.encode('utf-8'),       'probe Café'),
        (ARBITRARY,     b'probe Caf\xe9',                   'probe Café'),
        (STRING,        b'probe Caf\xe9',                   'probe Café'),
    ]
    for prop_type, data, expected in cases:
        ctx, _, _ = context_for([(NET_WM_NAME, prop_type, data), CLASS_PROP])
        check_str_context(ctx)
        assert ctx['wm_name'] == expected, (prop_type, data, ctx)


def test_x11_wm_class_tolerant_reading():
    """WM_CLASS typed UTF8_STRING, without NUL, empty, or STRING latin-1."""
    cases = [
        ((WM_CLASS, UTF8_STRING, b'probeinst\0probeclass\0'),           'probeclass'),
        ((WM_CLASS, UTF8_STRING, 'inst\0probeclassé\0'.encode()),       'probeclassé'),
        ((WM_CLASS, UTF8_STRING, b'inst\0probeclass\xff\0'),            'probeclass�'),
        ((WM_CLASS, STRING,      b'probeclass'),                        'probeclass'),
        ((WM_CLASS, STRING,      b'probeclass\0'),                      'probeclass'),
        ((WM_CLASS, STRING,      b'inst\0probecl\xe9ss\0'),             'probecléss'),
        ((WM_CLASS, STRING,      b''),                                  ''),
    ]
    for class_prop, expected in cases:
        ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'probe'), class_prop])
        check_str_context(ctx)
        assert ctx['wm_class'] == expected, (class_prop, ctx)
    assert _parse_wm_class(None) is None
    assert _parse_wm_class('') is None
    assert _parse_wm_class('inst\0cls\0') == ('inst', 'cls')


def test_x11_wm_name_fallback_types_and_log_once():
    """No _NET_WM_NAME: WM_NAME of any text type is used, fallback logged once per window."""
    cases = [
        ((WM_NAME, COMPOUND_TEXT, b'\x1b-Aprobe Caf\xe9'),      'probe Café'),
        ((WM_NAME, UTF8_STRING,   'probe Café'.encode()),       'probe Café'),
        ((WM_NAME, UTF8_STRING,   b'probe \xff\xfe'),           'probe ��'),
        ((WM_NAME, STRING,        b'Caf\xe9 probe'),            'Café probe'),
    ]
    for name_prop, expected in cases:
        LOG.clear()
        window = FakeWindow([name_prop, CLASS_PROP])
        provider = make_provider(window)
        for _ in range(5):
            ctx = provider.get_window_context()
            check_str_context(ctx)
            assert ctx['wm_name'] == expected, (name_prop, ctx)
        falling_back = [l for l in LOG if 'falling back to WM_NAME' in l]
        assert len(falling_back) == 1, LOG
        assert len(LOG) == 1, LOG
    # Neither name usable: error string, each message once for this window
    LOG.clear()
    window = FakeWindow([(NET_WM_NAME, UTF8_STRING, b'')])
    window.props[NET_WM_NAME].format = 16
    window.props[WM_CLASS] = FakeProperty(STRING, b'probeinst\0probeclass\0')
    provider = make_provider(window)
    for _ in range(5):
        ctx = provider.get_window_context()
        assert ctx['wm_name'] == 'ERR: Xorg_WindowContext: Bad _NET_WM_NAME and WM_NAME', ctx
    assert len(LOG) == 2, LOG
    # A second window gets its own message
    provider._display.window = FakeWindow([(WM_NAME, STRING, b'other'), CLASS_PROP])
    provider.get_window_context()
    assert len(LOG) == 3, LOG


def test_x11_log_once_memory_is_bounded():
    """The once-per-window record is cleared when it reaches its bound."""
    provider = make_provider(None)
    for _ in range(provider._MAX_LOGGED_WINDOW_NOTES * 3):
        provider._log_once_per_window(FakeWindow([]), 'note')
    assert len(provider._logged_window_notes) <= provider._MAX_LOGGED_WINDOW_NOTES


def test_x11_read_errors_do_not_escape():
    """An X error while reading properties gives an empty context, not an exception."""
    LOG.clear()
    ctx, provider, window = context_for([], raises=bad_window_error())
    check_str_context(ctx)
    assert ctx['wm_class'] == '' and ctx['wm_name'] == '', ctx
    # get_actual_window() itself still returns None on an X error, as it did
    assert provider.get_actual_window(window) is None

    # The window dies between the walk and the WM_NAME fallback read
    class DyingWindow(FakeWindow):
        def get_full_property(self, atom, prop_type, sizehint=10):
            if atom == WM_NAME:
                raise bad_window_error()
            return FakeWindow.get_full_property(self, atom, prop_type, sizehint)

    window = DyingWindow([CLASS_PROP])
    provider = make_provider(window)
    provider.Window = DyingWindow
    ctx = provider.get_window_context()
    check_str_context(ctx)


def test_x11_focus_proxy_walk_and_single_read():
    """FocusProxy and nameless child windows walk up; each property is read once per window."""
    parent = FakeWindow([(NET_WM_NAME, UTF8_STRING, b'probe parent'), CLASS_PROP])
    proxy = FakeWindow([(WM_CLASS, STRING, b'FocusProxy\0FocusProxy\0')], parent=parent)
    provider = make_provider(proxy)
    ctx = provider.get_window_context()
    assert ctx['wm_name'] == 'probe parent' and ctx['wm_class'] == 'probeclass', ctx
    assert parent.reads.count(NET_WM_NAME) == 1, parent.reads
    assert parent.reads.count(WM_CLASS) == 1, parent.reads
    assert len(parent.reads) == 2, parent.reads

    nameless = FakeWindow([], parent=parent)
    parent.reads.clear()
    provider._display.window = nameless
    ctx = provider.get_window_context()
    assert ctx['wm_name'] == 'probe parent', ctx
    assert provider.get_actual_window(nameless) is parent

    orphan = FakeWindow([], parent=None)
    provider._display.window = orphan
    ctx = provider.get_window_context()
    assert ctx == {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': False}, ctx


def test_compound_text_decoder():
    """Known designations decode; anything else decodes without raising."""
    cases = [
        (b'plain ascii',                                    'plain ascii'),
        (b'Caf\xe9',                                        'Café'),
        (b'\x1b-B\xb1\xf3d\xbc',                            'ąódź'),
        (b'\x1b-L\xbf\xdf\xe8',                             'Ппш'),
        (b'\x1b$)B\xc6\xfc\xcb\xdc',                        '日本'),
        (b'a\x1b%G' + 'Лx'.encode() + b'\x1b%@\xe9',        'aЛxé'),
        (b'\x1b%G' + 'Л'.encode(),                          'Л'),
        (b'\x1b-Z\xe9',                                     'é'),
        (b'\x9b1]probe\x9b]',                               'probe'),
        (b'\x1b',                                           '\x1b'),
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))
    rng = random.Random(20261129)
    alphabet = b'\x1b\x9b%$)(-@GABCLZ]1\xe9\xff\xc6\xfc a'
    for _ in range(5000):
        data = bytes(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        assert type(_decode_compound_text(data)) is str, data


def main():
    tests = [
        test_x11_invalid_utf8_title_is_replaced_not_raised,
        test_x11_other_title_types_decode_to_str,
        test_x11_wm_class_tolerant_reading,
        test_x11_wm_name_fallback_types_and_log_once,
        test_x11_log_once_memory_is_bounded,
        test_x11_read_errors_do_not_escape,
        test_x11_focus_proxy_walk_and_single_read,
        test_compound_text_decoder,
    ]
    passed_cnt = 0
    for test in tests:
        try:
            test()
            passed_cnt += 1
            print(f'  PASS: {test.__name__}')
        except AssertionError as exc:
            print(f'  FAIL: {test.__name__} -- {exc}')
    print(f'\nScore: {passed_cnt}/{len(tests)} test groups passed')
    return 0 if passed_cnt == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
