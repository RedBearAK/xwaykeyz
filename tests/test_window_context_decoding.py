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
- KeyContext coerces every provider's result: bytes become text, None and
  other types become the existing error strings, so matchers only see str.
- The Hyprland provider asks the command socket itself, a new socket per
  query, in '$XDG_RUNTIME_DIR/hypr' (or '/run/user/<uid>/hypr') first and
  '/tmp/hypr' second. It reads the whole reply to the end of the stream (a
  long non-ASCII title used to be cut at 1024 bytes inside a character),
  parses it once and decodes it leniently; a reply that is not a JSON object,
  is nested too deeply or is over 256 KiB is an error, '{}' is no window, a
  socket that refuses or has a full queue takes the back-off, and problems
  are logged when they change, with outside values through ascii().
- The dispatch guard's first-failure message says the event was dropped,
  not that dispatch is disabled until a restart.
- A provider that raises makes keys pass through unmapped (the existing
  no-context behaviour) instead of being dropped by the dispatch guard.

Fake Xlib objects stand in for the X server: no display needed, but
python-xlib must be importable. Runnable standalone (accumulates a score in
main) and collectable by pytest (plain asserts).
"""
__version__ = '20261213'

import os
import sys
import json
import random
import shutil
import socket
import asyncio
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from Xlib import X, Xatom
from Xlib.error import BadWindow

from evdev import InputEvent, ecodes

from lib.uinput_stub import UInputStub

from xwaykeyz import input as input_mod
from xwaykeyz import transform
from xwaykeyz.config_api import C, keymap, matchProps, reset_configuration
from xwaykeyz.models.action import PRESS, RELEASE
from xwaykeyz.models.key import Key
from xwaykeyz.output import setup_uinput
from xwaykeyz.lib import conditional_guard as guard
from xwaykeyz.lib import key_context as kc_mod
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.key_context import KeyContext
from xwaykeyz.lib.window_context import (
    Wl_Hyprland_WindowContext,
    Xorg_WindowContext,
    _decode_compound_text,
    _parse_wm_class,
)


LOG = []
_saved_wc_error = None


def setup_function(function=None):
    """Collect window_context error lines in LOG for one test (pytest xunit hook)."""
    global _saved_wc_error
    _saved_wc_error = wc_mod.error
    LOG.clear()
    wc_mod.error = lambda *args, **kw: LOG.append(' '.join(str(a) for a in args))


def teardown_function(function=None):
    """Put the real window_context error logger back after each test."""
    wc_mod.error = _saved_wc_error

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
        self.sizehints = []

    def get_full_property(self, atom, prop_type, sizehint=10):
        self.reads.append(atom)
        self.sizehints.append((atom, sizehint))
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
    # Title and class are asked for with a 256-unit (1 KiB) first request, not
    # python-xlib's default of 10 units (40 bytes), which costs a second round trip
    assert parent.sizehints == [(NET_WM_NAME, 256), (WM_CLASS, 256)], parent.sizehints
    assert proxy.sizehints == [(NET_WM_NAME, 256), (WM_CLASS, 256)], proxy.sizehints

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


def test_compound_text_unknown_gr_designations_reset_to_latin1():
    """Any designation into GR not in the tables sets GR back to ISO 8859-1."""
    cases = [
        # ESC ) F, a 94-character set with a final byte not in the table, after JIS X 0208
        (b'\x1b$)B\xc6\xfc\x1b)Z\xb1\xb2',                   '日±²'),
        # ESC - F with a final byte not in the table, after ISO 8859-2
        (b'\x1b-B\xb1\x1b-Z\xb1',                             'ą±'),
        # ESC $ ) F with a final byte not in the table, after JIS X 0208
        (b'\x1b$)B\xc6\xfc\x1b$)Z\xc6\xfc',                   '日Æü'),
        # ESC $ - F, a 96^N set, after ISO 8859-5
        (b'\x1b-L\xbf\x1b$-A\xbf',                            'П¿'),
        # More intermediates after the designator are still a GR designation
        (b'\x1b-L\xbf\x1b) A\xbf',                            'П¿'),
        # A known designation after an unknown one still applies
        (b'\x1b)Z\xb1\x1b-L\xbf',                             '±П'),
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


def test_compound_text_jisx0201_katakana():
    """ESC ) I: GR bytes 0xA1 to 0xDF are halfwidth katakana, other high bytes are not in the set."""
    cases = [
        # The boundary bytes: 0xA0 and 0xE0 are outside the set, 0xA1 and 0xDF its ends
        (b'\x1b)I\xa0\xa1\xdf\xe0',                          '\ufffd\uff61\uff9f\ufffd'),
        # GL stays ASCII; C1 bytes and 0xFF are not in the set
        (b'\x1b)Iab\xb1\x80\xff\xb2c',                        'abｱ\ufffd\ufffdｲc'),
        # Sets switch mid-title: Latin-1, katakana, Cyrillic, katakana again
        # after a UTF-8 segment (which does not change GR), then JIS X 0208
        (b'Caf\xe9 \x1b)I\xc3\xdd\xce\xdf \x1b-L\xbf\xe0 \x1b)I\xb6'
            + b'\x1b%G' + '日'.encode() + b'\x1b%@\xb7 \x1b$)B\xc6\xfc',
            'Café ﾃﾝﾎﾟ Пр ｶ日ｷ 日'),
        # A katakana byte cut off by the end of the title is still one character
        (b'\x1b)I\xb1',                                        'ｱ'),
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


def test_compound_text_gl_designations_are_dropped():
    """Designations into GL change nothing: GL stays ASCII, GR keeps its set."""
    cases = [
        (b'\x1b-L\xbf\x1b(Bab\xbf',                           'ПabП'),
        (b'\x1b-L\xbf\x1b(Jab\xbf',                           'ПabП'),
        (b'\x1b-L\xbf\x1b$(Bab\xbf',                          'ПabП'),
        (b'\x1b-L\xbf\x1b$Bab\xbf',                           'ПabП'),
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


def test_compound_text_extended_segments():
    """ESC % / F M L name STX data: the header is dropped and the data decoded by name."""
    cases = [
        # Empty segment (length 11 covers the name and STX); later bytes are GR latin-1
        (b'\x1b%/1\x80\x8biso8859-14\x02\xa1x',                 '¡x'),
        # Length 13 covers two data bytes, decoded as ISO 8859-14
        (b'\x1b%/1\x80\x8diso8859-14\x02\xa1x\xa1',             'Ḃx¡'),
        # A name Python does not know: the data reads as ISO 8859-1
        (b'\x1b%/1\x80\x88big5-0\x02\xa1x',                     '¡x'),
        # A codec that is not a text encoding, or rejects 'replace': ISO 8859-1
        (b'\x1b%/1\x80\x88base64\x02\xa1x',                     '¡x'),
        (b'\x1b%/1\x80\x86idna\x02\xa1x',                       '¡x'),
        # A name longer than the lookup bound is not looked up
        (b'\x1b%/1\x80\xc3' + b'u' * 65 + b'\x02\xa1',             '¡'),
        # The segment's data is not parsed for escapes or CSI
        (b'\x1b%/1\x80\x8fiso8859-1\x02\x1b-L\x9b\xbf\xbf',       '\x1b-L\x9b¿¿'),
        # Two-byte length: (0x81 & 0x7f) << 7 | (0x80 & 0x7f) is 128
        (b'\x1b%/1\x81\x80utf-8\x02' + 'é'.encode() * 61 + b'z' + b'\xbf',
            'é' * 61 + 'z¿'),
        # The length lies past the end: cut at the end, nothing read beyond
        (b'\x1b%/1\xff\xffiso8859-14\x02\xa1x',                 'Ḃx'),
        # No STX within the declared length: all header, dropped
        (b'\x1b%/1\x80\x84abcd\xa1',                             '¡'),
        # The header itself is cut off
        (b'ab\x1b%/1\x80',                                       'ab'),
        (b'ab\x1b%/1',                                           'ab'),
        # GR set in effect before the segment is kept after it
        (b'\x1b-L\xbf\x1b%/1\x80\x87ascii\x02\xbf\xbf',          'П�П'),
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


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
    alphabet = b'\x1b\x9b%$)(-@GABCLZ]1/\x02\x80\x81\xe9\xff\xc6\xfc a'
    for _ in range(5000):
        data = bytes(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        assert type(_decode_compound_text(data)) is str, data


# ---------------------------------------------------------------------------
# KeyContext coercion
# ---------------------------------------------------------------------------

class FakeProvider:
    def __init__(self, result):
        self.result = result

    def get_window_context(self):
        return self.result


class FakeDevice:
    name = 'probe keyboard'

    def leds(self):
        return []


def key_context_for(result):
    return KeyContext(FakeDevice(), FakeProvider(result))


def test_key_context_coerces_provider_values_to_str():
    """bytes, None, other types, missing keys and a non-dict all give str."""
    class_err = 'ERR: KeyContext: NoneType in wm_class'
    name_err = 'ERR: KeyContext: NoneType in wm_name'
    cases = [
        ({'wm_class': 'probeclass', 'wm_name': 'probe', 'wndw_ctxt_error': False},
            'probeclass', 'probe', False),
        ({'wm_class': b'probeclass', 'wm_name': b'probe \xff', 'wndw_ctxt_error': False},
            'probeclass', 'probe \ufffd', False),
        ({'wm_class': bytearray(b'probeclass'), 'wm_name': None, 'wndw_ctxt_error': False},
            'probeclass', name_err, False),
        ({'wm_class': 42, 'wm_name': ['probe'], 'wndw_ctxt_error': False},
            class_err, name_err, False),
        ({'wm_class': 'probeclass'},
            'probeclass', name_err, True),
        (None, class_err, name_err, True),
        ('probe', class_err, name_err, True),
    ]
    for result, wm_class, wm_name, ctx_error in cases:
        ctx = key_context_for(result)
        assert type(ctx.wm_class) is str and type(ctx.wm_name) is str, result
        assert (ctx.wm_class, ctx.wm_name, ctx.wndw_ctxt_error) == (wm_class, wm_name, ctx_error), \
            (result, ctx.wm_class, ctx.wm_name, ctx.wndw_ctxt_error)


def test_key_context_bytes_title_matches_without_raising():
    """A provider that returns bytes no longer makes matchProps(name=...) raise."""
    ctx = key_context_for({'wm_class': b'probeclass', 'wm_name': b'probe title',
                           'wndw_ctxt_error': False})
    assert matchProps(name='probe')(ctx) is True
    assert matchProps(clas='^probeclass$')(ctx) is True


def test_key_context_does_not_mutate_shared_error_context():
    """The shared NO_CONTEXT_WAS_ERROR dict passes through unchanged."""
    before = dict(wc_mod.NO_CONTEXT_WAS_ERROR)
    ctx = key_context_for(wc_mod.NO_CONTEXT_WAS_ERROR)
    assert ctx.wndw_ctxt_error is True
    assert wc_mod.NO_CONTEXT_WAS_ERROR == before


# ---------------------------------------------------------------------------
# Hyprland IPC socket
# ---------------------------------------------------------------------------

class FakeSocket:
    """Hands out the reply in the given pieces; recv() past the end means EOF
    if `closes`, otherwise the test fails (a real socket would block)."""
    def __init__(self, pieces, closes=True):
        self.pieces = list(pieces)
        self.closes = closes
        self.sent = []
        self.recv_sizes = []
        self.closed = False

    def settimeout(self, seconds):
        assert 0 < seconds <= Wl_Hyprland_WindowContext._IPC_TIMEOUT_SECONDS + 1e-9, seconds

    def sendall(self, data):
        assert not self.closed, 'sendall() on a closed socket'
        self.sent.append(data)

    def recv(self, size):
        assert not self.closed, 'recv() on a closed socket'
        self.recv_sizes.append(size)
        if not self.pieces:
            assert self.closes, 'recv() called after a complete reply on an open socket'
            return b''
        piece = self.pieces.pop(0)
        if len(piece) > size:
            self.pieces.insert(0, piece[size:])
            piece = piece[:size]
        return piece

    def close(self):
        self.closed = True


HYPR_SIGNATURE = 'probe0sig_1765600000_4242'
HYPR_FAKE_PATH = '/run/probe/hypr/probe0sig_1765600000_4242/.socket.sock'


class hyprland_env:
    """Set HYPRLAND_INSTANCE_SIGNATURE and XDG_RUNTIME_DIR for a block and put
    the previous values back afterwards; None means unset."""
    def __init__(self, signature=HYPR_SIGNATURE, runtime_dir='/run/probe'):
        self.values = {'HYPRLAND_INSTANCE_SIGNATURE': signature, 'XDG_RUNTIME_DIR': runtime_dir}

    def __enter__(self):
        self.saved = {name: os.environ.get(name) for name in self.values}
        for name, value in self.values.items():
            self._put(name, value)

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            self._put(name, value)

    @staticmethod
    def _put(name, value):
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def hyprland_provider(*socks):
    """A provider whose queries get the given sockets in order, one per query."""
    provider = Wl_Hyprland_WindowContext()
    queue = list(socks)
    provider.opened = []
    def open_socket(signature):
        assert signature == os.environ['HYPRLAND_INSTANCE_SIGNATURE'], signature
        sock = queue.pop(0)
        if isinstance(sock, Exception):
            raise sock
        provider.opened.append(sock)
        return sock, HYPR_FAKE_PATH
    provider._open_socket = open_socket
    return provider


def hyprland_reply(title, wm_class='probeclass'):
    return json.dumps({'class': wm_class, 'title': title}, ensure_ascii=False).encode('utf-8')


def test_hyprland_ipc_reads_whole_reply_across_a_cut_character():
    """A reply longer than 1024 bytes, cut inside a character, decodes in full."""
    prefix_len = len(hyprland_reply(''))
    # Put a three-byte character across the 1024-byte boundary
    title = 'a' * (1024 - prefix_len + 2 - 1) + '日本' * 200
    reply = hyprland_reply(title)
    try:
        reply[:1024].decode('utf-8')
        cut_inside = False
    except UnicodeDecodeError:
        cut_inside = True
    assert cut_inside, 'test reply does not cut a character at 1024 bytes'
    sock = FakeSocket([reply[:1024], reply[1024:]])
    with hyprland_env():
        ctx = hyprland_provider(sock).get_window_context()
    assert ctx == {'wm_class': 'probeclass', 'wm_name': title, 'wndw_ctxt_error': False}, ctx
    # The request carries its flags before the slash, as hyprctl sends it
    assert sock.sent == [b'j/activewindow'], sock.sent


def test_hyprland_ipc_reads_to_end_of_stream_and_parses_once():
    """The reply is read to the end of the stream and parsed once, however
    many of its pieces end in '}'; a server that keeps the connection open
    after a complete reply runs into the query's deadline."""
    title = 'probe } title }}' + 'x}' * 300 + ' end }'
    reply = hyprland_reply(title)
    cuts = [index + 1 for index, byte in enumerate(reply) if byte == ord('}')]
    pieces = [reply[start:end] for start, end in zip([0] + cuts, cuts + [len(reply)]) if reply[start:end]]
    assert len(pieces) > 300 and all(piece.endswith(b'}') for piece in pieces[:-1])
    parses = []
    saved_loads = json.loads
    def counted_loads(*args, **kw):
        parses.append(1)
        return saved_loads(*args, **kw)
    wc_mod.json.loads = counted_loads
    try:
        with hyprland_env():
            ctx = hyprland_provider(FakeSocket(pieces)).get_window_context()
    finally:
        wc_mod.json.loads = saved_loads
    assert ctx['wm_name'] == title, ctx
    assert len(parses) == 1, len(parses)

    class OpenAfterReply(FakeSocket):
        def recv(self, size):
            if not self.pieces:
                raise socket.timeout('timed out')
            return FakeSocket.recv(self, size)
    reply = hyprland_reply('probe title }')
    provider = hyprland_provider(OpenAfterReply([reply[:14], reply[14:]]))
    with hyprland_env():
        ctx = provider.get_window_context()
    assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
    assert len(LOG) == 1 and 'did not answer in time' in LOG[0], LOG
    assert time.monotonic() < provider.backoff_until


def test_hyprland_ipc_invalid_utf8_and_bound():
    """Invalid bytes decode with replacement; the read stops at its bound."""
    reply = b'{"class": "probeclass", "title": "bad \xff title"}'
    with hyprland_env():
        ctx = hyprland_provider(FakeSocket([reply])).get_window_context()
    assert ctx['wm_name'] == 'bad � title', ctx

    provider = hyprland_provider(FakeSocket([b'x' * 100], closes=False))
    provider._MAX_IPC_REPLY_BYTES = 64
    with hyprland_env():
        ctx = provider.get_window_context()
    assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
    # One byte past the limit is read, to know the reply is too long, and no more
    assert sum(provider.opened[0].recv_sizes) == 65, provider.opened[0].recv_sizes
    assert len(LOG) == 1 and 'more than 64 bytes' in LOG[0], LOG


def hyprland_reply_of_size(size, wm_class='probeclass'):
    """A valid reply of exactly `size` bytes, its title mixing ASCII and
    multi-byte text with one irregular run."""
    head = hyprland_reply('', wm_class)
    title = bytearray()
    units = ['ab', 'é', '日本', 'x', 'Лz']
    index = 0
    while len(head) + len(title) < size - 8:
        title += units[(index * 2 + index // 5) % len(units)].encode()
        index += 1
    title += b'q' * (size - len(head) - len(title))
    reply = head[:-2] + bytes(title) + head[-2:]
    assert len(reply) == size, len(reply)
    return reply


def test_hyprland_ipc_reply_size_limit():
    """A reply of exactly the limit is used; one byte past it is an unusable
    reply, logged once with the limit."""
    limit = Wl_Hyprland_WindowContext._MAX_IPC_REPLY_BYTES
    assert limit == 256 * 1024
    at_limit = hyprland_reply_of_size(limit)
    with hyprland_env():
        ctx = hyprland_provider(FakeSocket([at_limit])).get_window_context()
    assert ctx['wndw_ctxt_error'] is False and len(ctx['wm_name']) > 100000, ctx['wndw_ctxt_error']
    assert LOG == [], LOG

    past = hyprland_reply_of_size(limit + 1)
    provider = hyprland_provider(*[FakeSocket([past]) for _ in range(3)])
    with hyprland_env():
        results = [provider.get_window_context() for _ in range(3)]
    assert all(ctx == wc_mod.NO_CONTEXT_WAS_ERROR for ctx in results), results
    assert len(LOG) == 1 and f'more than {limit} bytes' in LOG[0], LOG


def test_hyprland_ipc_deeply_nested_reply_is_an_error():
    """JSON nested past the parser's recursion limit is an unusable reply,
    not a RecursionError out of the provider; the reviewer's 400 kB shape is
    over the size limit and never parsed."""
    nested = b'{"a":' + b'[' * 100000 + b']' * 100000 + b'}'
    assert len(nested) <= Wl_Hyprland_WindowContext._MAX_IPC_REPLY_BYTES
    with hyprland_env():
        ctx = hyprland_provider(FakeSocket([nested])).get_window_context()
    assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
    assert len(LOG) == 1 and 'not a usable JSON object' in LOG[0], LOG

    LOG.clear()
    reviewer_shape = b'{"a":' + b'[' * 200000 + b']' * 200000 + b'}'
    with hyprland_env():
        ctx = hyprland_provider(FakeSocket([reviewer_shape])).get_window_context()
    assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
    assert len(LOG) == 1 and 'more than' in LOG[0], LOG


def test_hyprland_ipc_new_socket_per_query_and_bad_title_does_not_stick():
    """Every query opens and closes its own socket; a title with invalid
    UTF-8 does not affect the queries after it, and logs nothing."""
    replies = [
        hyprland_reply('first window'),
        b'{"class": "probeclass", "title": "bad \xff\xfe title"}',
        hyprland_reply('third window'),
        hyprland_reply('third window'),
        hyprland_reply('other app window', wm_class='otherclass'),
        hyprland_reply('third window'),
    ]
    socks = [FakeSocket([reply]) for reply in replies]
    provider = hyprland_provider(*socks)
    with hyprland_env():
        names = [provider.get_window_context()['wm_name'] for _ in socks]
    assert names == ['first window', 'bad �� title', 'third window',
                     'third window', 'other app window', 'third window'], names
    assert provider.opened == socks
    assert all(sock.closed for sock in socks)
    assert LOG == [], LOG


def test_hyprland_ipc_no_window_answers():
    """'{}' and an object without a class are 'no window', not an error."""
    for reply in (b'{}', b'{"title": "only a title"}', b'  {}\n'):
        with hyprland_env():
            ctx = hyprland_provider(FakeSocket([reply])).get_window_context()
        assert ctx == {'wm_class': 'hyprpy_no_window', 'wm_name': 'hyprpy_no_window',
                       'wndw_ctxt_error': False}, (reply, ctx)


def test_hyprland_ipc_malformed_replies_are_errors():
    """Empty, cut off, not JSON, or not an object: the error context, and the
    log line names the reply. Never a guess that no window has focus."""
    cut = hyprland_reply('a title that is cut off')
    cases = [
        (b'', "''"),
        (b'  \n', "'  \\n'"),
        (cut[:len(cut) // 2], "'" + cut[:len(cut) // 2].decode() + "'"),
        (b'unknown request', "'unknown request'"),
        (b'["probeclass", "not an object"]', '["probeclass", "not an object"]'),
        (b'42', "'42'"),
        (b'"probeclass"', '"probeclass"'),
        (b'{"class": "probeclass", "title": "x"} trailing', 'trailing'),
    ]
    for reply, shown in cases:
        LOG.clear()
        with hyprland_env():
            ctx = hyprland_provider(FakeSocket([reply])).get_window_context()
        assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, (reply, ctx)
        assert len(LOG) == 1, (reply, LOG)
        assert 'not a usable JSON object' in LOG[0] and shown in LOG[0], (reply, LOG)


def test_hyprland_ipc_problem_logged_on_change_only():
    """A missing socket is logged once over many queries, a different problem
    once more, and recovery once; no line per query."""
    missing = OSError("No Hyprland command socket accepted a connection, tried: '/run/probe/x'")
    socks = ([missing] * 7 + [FakeSocket([hyprland_reply('window one')])]
             + [FakeSocket([b'unknown request']) for _ in range(3)] + [missing] * 2
             + [FakeSocket([hyprland_reply('window two')]) for _ in range(2)])
    provider = hyprland_provider(*socks)
    infos = []
    saved_info = wc_mod.info
    wc_mod.info = lambda *args, **kw: infos.append(' '.join(str(a) for a in args))
    try:
        with hyprland_env():
            results = [provider.get_window_context() for _ in socks]
    finally:
        wc_mod.info = saved_info
    flags = [ctx['wndw_ctxt_error'] for ctx in results]
    assert flags == [True] * 7 + [False] + [True] * 5 + [False] * 2, flags
    assert results[7]['wm_name'] == 'window one' and results[-1]['wm_name'] == 'window two', results
    assert len(LOG) == 3, LOG
    assert 'No Hyprland command socket' in LOG[0] and 'unknown request' in LOG[1], LOG
    assert 'No Hyprland command socket' in LOG[2], LOG
    assert len(infos) == 2 and all('works again' in line for line in infos), infos


def short_socket_folder():
    """A new folder for test sockets with paths well under the AF_UNIX limit
    of 108 bytes: in the runtime folder, else '/tmp'. Skips the test, saying
    why, when neither gives a short enough path."""
    longest = os.path.join('run', 'hypr', HYPR_SIGNATURE, '.socket.sock')
    for base in (os.environ.get('XDG_RUNTIME_DIR'), '/tmp'):
        if not base or not os.path.isdir(base) or not os.access(base, os.W_OK):
            continue
        folder = tempfile.mkdtemp(prefix='hx-', dir=base)
        if len(os.path.join(folder, longest)) < 100:
            return folder
        os.rmdir(folder)
    raise unittest.SkipTest('no writable folder gives a Unix socket path under 100 bytes '
                            '(tried $XDG_RUNTIME_DIR and /tmp)')


class StallingServer:
    """A Unix socket server on its own thread: it accepts and counts
    connections, and while `stalling` holds them without answering."""
    def __init__(self, path):
        self.path = path
        self.stalling = True
        self.accepted = 0
        self.held = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(16)
        self.server.settimeout(0.05)
        self.running = True
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while self.running:
            try:
                conn, _ = self.server.accept()
            except socket.timeout:
                continue
            self.accepted += 1
            if self.stalling:
                self.held.append(conn)
                continue
            conn.settimeout(2)
            conn.recv(64)
            conn.sendall(hyprland_reply('answering again'))
            conn.close()

    def stop(self):
        self.running = False
        self.thread.join(5)
        for conn in self.held:
            conn.close()
        self.server.close()


def test_hyprland_ipc_backs_off_after_a_timeout():
    """A server that never answers costs one timeout, then the provider answers
    with the error context at once until the back-off ends, and resumes when
    the server answers again. One log line per state change."""
    work = short_socket_folder()
    sock_path = os.path.join(work, 'hypr', HYPR_SIGNATURE, '.socket.sock')
    os.makedirs(os.path.dirname(sock_path))
    server = StallingServer(sock_path)
    infos = []
    saved_info = wc_mod.info
    wc_mod.info = lambda *args, **kw: infos.append(' '.join(str(a) for a in args))
    try:
        provider = Wl_Hyprland_WindowContext()
        provider._IPC_TIMEOUT_SECONDS = 0.05
        provider._IPC_BACKOFF_SECONDS = 0.5
        with hyprland_env(runtime_dir=work):
            first = provider.get_window_context()
            stalled = [provider.get_window_context() for _ in range(200)]
            assert time.monotonic() < provider.backoff_until, 'the queries outlasted the back-off'
            # One connection for the first query; the 200 after it never touched the socket
            assert server.accepted == 1, server.accepted
            assert first == wc_mod.NO_CONTEXT_WAS_ERROR, first
            assert all(ctx == wc_mod.NO_CONTEXT_WAS_ERROR for ctx in stalled)
            assert len(LOG) == 1 and 'did not answer in time' in LOG[0], LOG

            server.stalling = False
            deadline = time.monotonic() + 5
            while time.monotonic() < provider.backoff_until:
                assert time.monotonic() < deadline, 'back-off did not end'
                time.sleep(0.02)
            ctx = provider.get_window_context()
            assert ctx['wm_name'] == 'answering again', ctx
            assert server.accepted == 2, server.accepted
            assert len(LOG) == 1 and len(infos) == 1 and 'works again' in infos[0], (LOG, infos)
    finally:
        wc_mod.info = saved_info
        server.stop()
        shutil.rmtree(work)


def test_hyprland_ipc_deadline_covers_the_whole_query():
    """A reply that trickles in stops at the query's deadline, not after one
    timeout per read."""
    clock = [100.0]
    class FakeTime:
        @staticmethod
        def monotonic():
            return clock[0]
    class TricklingSocket(FakeSocket):
        def recv(self, size):
            self.recv_sizes.append(size)
            clock[0] += 0.03      # each byte arrives 30 ms after the last
            return b'{'
    sock = TricklingSocket([])
    provider = hyprland_provider(sock)
    saved_time = wc_mod.time
    wc_mod.time = FakeTime
    try:
        with hyprland_env():
            ctx = provider.get_window_context()
            again = provider.get_window_context()     # inside the back-off: no socket wanted
    finally:
        wc_mod.time = saved_time
    assert ctx == again == wc_mod.NO_CONTEXT_WAS_ERROR, (ctx, again)
    assert len(sock.recv_sizes) == 7, sock.recv_sizes   # 0.2 s / 0.03 s, then out of time
    assert provider.opened == [sock] and sock.closed
    assert len(LOG) == 1 and 'did not answer in time' in LOG[0], LOG


def test_hyprland_ipc_signature_unset_is_an_error_without_guessing():
    """With the signature unset nothing is opened, even when one instance folder exists."""
    work = short_socket_folder()
    try:
        os.makedirs(os.path.join(work, 'hypr', 'lone_instance_1765600000_77'))
        provider = Wl_Hyprland_WindowContext()
        provider._open_socket = lambda signature: (_ for _ in ()).throw(
            AssertionError('a socket was opened without a signature'))
        with hyprland_env(signature=None, runtime_dir=work):
            first = provider.get_window_context()
            second = provider.get_window_context()
        assert first == second == wc_mod.NO_CONTEXT_WAS_ERROR, (first, second)
        assert len(LOG) == 1 and "'HYPRLAND_INSTANCE_SIGNATURE' is not set" in LOG[0], LOG
    finally:
        shutil.rmtree(work)


def test_hyprland_ipc_socket_locations_in_order():
    """Real Unix sockets: the runtime folder first, '/tmp/hypr' (here a stand-in
    folder) second, the first that accepts wins, and a socket that appears
    after the provider was made is found by the next query."""
    work = short_socket_folder()
    runtime_dir = os.path.join(work, 'run')
    legacy_dir = os.path.join(work, 'legacy')
    new_path = os.path.join(runtime_dir, 'hypr', HYPR_SIGNATURE, '.socket.sock')
    old_path = os.path.join(legacy_dir, HYPR_SIGNATURE, '.socket.sock')
    listeners = []

    def listen(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(4)
        server.settimeout(5)    # a query that goes elsewhere fails the test, not hangs it
        listeners.append(server)
        return server

    def query(provider, server, title):
        """One query against `server`, which answers once from this thread."""
        result = {}
        def ask():
            result['ctx'] = provider.get_window_context()
        asker = threading.Thread(target=ask)
        asker.start()
        conn, _ = server.accept()
        conn.settimeout(2)
        result['request'] = conn.recv(64)
        conn.sendall(hyprland_reply(title))
        conn.close()
        asker.join(5)
        assert not asker.is_alive(), 'query did not finish'
        return result

    try:
        provider = Wl_Hyprland_WindowContext()
        provider._LEGACY_SOCKET_BASE = legacy_dir
        with hyprland_env(runtime_dir=runtime_dir):
            ctx = provider.get_window_context()         # neither location yet
            assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
            assert len(LOG) == 1 and new_path in LOG[0] and old_path in LOG[0], LOG

            old_server = listen(old_path)               # old location appears late
            result = query(provider, old_server, 'from the old folder')
            assert result['ctx']['wm_name'] == 'from the old folder', result
            assert result['request'] == b'j/activewindow', result

            new_server = listen(new_path)               # both: the runtime folder wins
            result = query(provider, new_server, 'from the runtime folder')
            assert result['ctx']['wm_name'] == 'from the runtime folder', result
            assert len(LOG) == 1, LOG
    finally:
        for server in listeners:
            server.close()
        shutil.rmtree(work)


def strict_log_line(*args, **kw):
    """A logger that writes like a strict UTF-8 stream: a lone surrogate raises."""
    line = ' '.join(str(a) for a in args)
    line.encode('utf-8')
    LOG.append(line)


def test_hyprland_ipc_outside_values_logged_through_ascii():
    """A signature with a byte that is not UTF-8 (a surrogate in os.environ)
    reaches the log escaped, on a logger that encodes strictly."""
    work = short_socket_folder()
    saved_error = wc_mod.error
    wc_mod.error = strict_log_line
    try:
        with hyprland_env(signature='probe\udcffsig', runtime_dir=work):
            provider = Wl_Hyprland_WindowContext()
            provider._LEGACY_SOCKET_BASE = os.path.join(work, 'legacy')
            first = provider.get_window_context()
            second = provider.get_window_context()
    finally:
        wc_mod.error = saved_error
        shutil.rmtree(work)
    assert first == second == wc_mod.NO_CONTEXT_WAS_ERROR, (first, second)
    assert len(LOG) == 1, LOG
    assert 'No Hyprland command socket found' in LOG[0] and 'probe\\udcffsig' in LOG[0], LOG


def test_hyprland_ipc_failed_log_is_tried_again():
    """A log call that raises does not mark the problem as logged: the next
    query logs it."""
    calls = []
    def failing_once(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise OSError('probe: log stream closed')
        LOG.append(' '.join(str(a) for a in args))
    missing = OSError("No Hyprland command socket found, looked for: '/run/probe/x'")
    provider = hyprland_provider(missing, missing, missing)
    saved_error = wc_mod.error
    wc_mod.error = failing_once
    try:
        with hyprland_env():
            try:
                provider.get_window_context()
                raised = False
            except OSError:
                raised = True
            assert raised and provider.problem_kind is None, provider.problem_kind
            results = [provider.get_window_context() for _ in range(2)]
    finally:
        wc_mod.error = saved_error
    assert all(ctx == wc_mod.NO_CONTEXT_WAS_ERROR for ctx in results), results
    assert len(LOG) == 1 and 'No Hyprland command socket found' in LOG[0], LOG


def test_hyprland_ipc_refusing_or_full_socket_takes_the_back_off():
    """A socket file whose server never accepts (connection queue of one) is
    'not answering' and takes the back-off, once its queue is full too; a
    socket file nobody listens on is refused, also 'not answering'; only no
    socket file at all is 'not found'."""
    work = short_socket_folder()
    sock_path = os.path.join(work, 'hypr', HYPR_SIGNATURE, '.socket.sock')
    os.makedirs(os.path.dirname(sock_path))
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    server.listen(1)
    try:
        provider = Wl_Hyprland_WindowContext()
        provider._LEGACY_SOCKET_BASE = os.path.join(work, 'legacy')
        provider._IPC_TIMEOUT_SECONDS = 0.05
        lines = []
        with hyprland_env(runtime_dir=work):
            for _ in range(5):
                provider.backoff_until = 0.0
                provider.problem_kind = None
                LOG.clear()
                started = time.monotonic()
                ctx = provider.get_window_context()
                lines.append((time.monotonic() - started, list(LOG)))
                assert ctx == wc_mod.NO_CONTEXT_WAS_ERROR, ctx
                assert time.monotonic() < provider.backoff_until, 'no back-off'
        details = [log[0] for _, log in lines]
        assert all(len(log) == 1 for _, log in lines), lines
        assert 'did not answer in time' in details[0], details
        # Once the queue is full, connect fails at once and names the path
        full = [line for line in details if 'its connection queue is full' in line]
        assert full and all('Hyprland is not answering on' in line and sock_path in line
                            for line in full), details
        assert not any('No Hyprland command socket' in line for line in details), details

        server.close()      # the socket file stays, nobody listens: refused
        provider.backoff_until = 0.0
        provider.problem_kind = None
        LOG.clear()
        with hyprland_env(runtime_dir=work):
            ctx = provider.get_window_context()
        assert len(LOG) == 1 and 'not answering' in LOG[0] and 'connection refused' in LOG[0], LOG
        assert time.monotonic() < provider.backoff_until

        os.unlink(sock_path)    # no socket file anywhere: not found, no back-off
        provider.backoff_until = 0.0
        LOG.clear()
        with hyprland_env(runtime_dir=work):
            ctx = provider.get_window_context()
        assert len(LOG) == 1 and 'No Hyprland command socket found' in LOG[0], LOG
        assert provider.backoff_until == 0.0
    finally:
        server.close()
        shutil.rmtree(work)


def test_hyprland_ipc_runtime_folder_fallback():
    """Without XDG_RUNTIME_DIR (unset or empty) the runtime folder is
    '/run/user/<uid>', as hyprctl assumes, before '/tmp/hypr'."""
    expected = [f'/run/user/{os.getuid()}/hypr/{HYPR_SIGNATURE}/.socket.sock',
                f'/tmp/hypr/{HYPR_SIGNATURE}/.socket.sock']
    for runtime_dir in (None, ''):
        with hyprland_env(runtime_dir=runtime_dir):
            paths = Wl_Hyprland_WindowContext()._socket_paths(HYPR_SIGNATURE)
        assert paths == expected, (runtime_dir, paths)
    with hyprland_env(runtime_dir='/run/probe'):
        paths = Wl_Hyprland_WindowContext()._socket_paths(HYPR_SIGNATURE)
    assert paths[0] == HYPR_FAKE_PATH, paths


# ---------------------------------------------------------------------------
# Dispatch guard message
# ---------------------------------------------------------------------------

def test_dispatch_failure_message_says_event_dropped():
    """'event dispatch' failures say what happens; conditional kinds keep their text."""
    guard_log = []
    saved_error = guard.error
    guard.error = lambda *args, **kw: guard_log.append(' '.join(str(a) for a in args))
    try:
        guard.reset_broken_conditionals()
        guard.report_failure('event dispatch', 'ValueError at probe.py:1', ValueError('probe'))
        dispatch_lines = list(guard_log)
        guard_log.clear()
        guard.report_failure('keymap', 'probe keymap', ValueError('probe'))
        keymap_lines = list(guard_log)
    finally:
        guard.error = saved_error
        guard.reset_broken_conditionals()
    assert any('may not have reached the output' in l for l in dispatch_lines), dispatch_lines
    assert not any('disabled' in l or 'restarted' in l for l in dispatch_lines), dispatch_lines
    assert any('this keymap is disabled' in l for l in keymap_lines), keymap_lines


# ---------------------------------------------------------------------------
# A raising provider passes keys through
# ---------------------------------------------------------------------------

class RaisingProvider:
    def __init__(self):
        self.calls = 0

    def get_window_context(self):
        self.calls += 1
        return b'\xff'.decode('utf-8')


def test_raising_provider_passes_keys_through_unmapped():
    """Keys typed while the provider raises reach the output unmapped and paired."""
    asyncio.set_event_loop(asyncio.new_event_loop())
    out = UInputStub()
    setup_uinput(out)
    transform.reset_transform()
    reset_configuration()
    keymap('probe unconditional', {C('a'): C('b')})
    transform.boot_config()
    guard_log = []
    saved_error, saved_provider = guard.error, transform.window_context
    guard.error = lambda *args, **kw: guard_log.append(' '.join(str(a) for a in args))
    debug_log = []
    saved_debug = kc_mod.debug
    kc_mod.debug = lambda *args, **kw: debug_log.append((' '.join(str(a) for a in args), kw))
    guard.reset_broken_conditionals()
    provider = RaisingProvider()
    transform.window_context = provider
    try:
        device = FakeDevice()
        for code, value in ((ecodes.KEY_LEFTCTRL, 1), (ecodes.KEY_A, 1), (ecodes.KEY_A, 0),
                            (ecodes.KEY_LEFTCTRL, 0), (ecodes.KEY_A, 1), (ecodes.KEY_A, 0)):
            input_mod._dispatch_event(InputEvent(0, 0, ecodes.EV_KEY, code, value), device)
    finally:
        guard.error, transform.window_context = saved_error, saved_provider
        kc_mod.debug = saved_debug
        broken = guard.get_broken_conditionals()
        guard.reset_broken_conditionals()
        reset_configuration()
        transform.reset_transform()
    assert out.keys() == [
        (PRESS, Key.LEFT_CTRL), (PRESS, Key.A), (RELEASE, Key.A),
        (RELEASE, Key.LEFT_CTRL), (PRESS, Key.A), (RELEASE, Key.A),
    ], out.keys()
    assert list(broken) == [('window context', 'UnicodeDecodeError at test_window_context_decoding.py:%d'
                             % (RaisingProvider.get_window_context.__code__.co_firstlineno + 2))], broken
    assert sum('passes through unmapped' in l for l in guard_log) == 1, guard_log
    # Every failed lookup gets a debug line (verbose mode only), not just the first
    assert provider.calls >= 2, provider.calls
    assert len(debug_log) == provider.calls, (provider.calls, debug_log)
    for line, kw in debug_log:
        assert line.startswith("KeyContext: window context lookup failed ('UnicodeDecodeError': '"), line
        assert line.endswith("'), key passes through unmapped"), line
        assert kw == {'ctx': 'CX'}, kw


def main():
    tests = [
        test_x11_invalid_utf8_title_is_replaced_not_raised,
        test_x11_other_title_types_decode_to_str,
        test_x11_wm_class_tolerant_reading,
        test_x11_wm_name_fallback_types_and_log_once,
        test_x11_log_once_memory_is_bounded,
        test_x11_read_errors_do_not_escape,
        test_x11_focus_proxy_walk_and_single_read,
        test_compound_text_unknown_gr_designations_reset_to_latin1,
        test_compound_text_jisx0201_katakana,
        test_compound_text_gl_designations_are_dropped,
        test_compound_text_extended_segments,
        test_compound_text_decoder,
        test_key_context_coerces_provider_values_to_str,
        test_key_context_bytes_title_matches_without_raising,
        test_key_context_does_not_mutate_shared_error_context,
        test_hyprland_ipc_reads_whole_reply_across_a_cut_character,
        test_hyprland_ipc_reads_to_end_of_stream_and_parses_once,
        test_hyprland_ipc_reply_size_limit,
        test_hyprland_ipc_deeply_nested_reply_is_an_error,
        test_hyprland_ipc_outside_values_logged_through_ascii,
        test_hyprland_ipc_failed_log_is_tried_again,
        test_hyprland_ipc_refusing_or_full_socket_takes_the_back_off,
        test_hyprland_ipc_runtime_folder_fallback,
        test_hyprland_ipc_invalid_utf8_and_bound,
        test_hyprland_ipc_new_socket_per_query_and_bad_title_does_not_stick,
        test_hyprland_ipc_no_window_answers,
        test_hyprland_ipc_malformed_replies_are_errors,
        test_hyprland_ipc_problem_logged_on_change_only,
        test_hyprland_ipc_backs_off_after_a_timeout,
        test_hyprland_ipc_deadline_covers_the_whole_query,
        test_hyprland_ipc_signature_unset_is_an_error_without_guessing,
        test_hyprland_ipc_socket_locations_in_order,
        test_dispatch_failure_message_says_event_dropped,
        test_raising_provider_passes_keys_through_unmapped,
    ]
    passed_cnt = 0
    for test in tests:
        setup_function(test)
        try:
            test()
            passed_cnt += 1
            print(f'  PASS: {test.__name__}')
        except unittest.SkipTest as reason:
            passed_cnt += 1
            print(f'  SKIP: {test.__name__} -- {reason}')
        except AssertionError as exc:
            print(f'  FAIL: {test.__name__} -- {exc}')
        finally:
            teardown_function(test)
    print(f'\nScore: {passed_cnt}/{len(tests)} test groups passed')
    return 0 if passed_cnt == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
