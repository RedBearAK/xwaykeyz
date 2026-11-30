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
- The Hyprland IPC socket path reads the whole reply (a long non-ASCII title
  used to be cut at 1024 bytes inside a character) and decodes it leniently.
- The dispatch guard's first-failure message says the event was dropped,
  not that dispatch is disabled until a restart.
- A provider that raises makes keys pass through unmapped (the existing
  no-context behaviour) instead of being dropped by the dispatch guard.

Fake Xlib objects stand in for the X server: no display needed, but
python-xlib must be importable. Runnable standalone (accumulates a score in
main) and collectable by pytest (plain asserts).
"""
__version__ = '20261129'

import os
import sys
import json
import random
import asyncio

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
        # ESC ) F, a 94-character set (here JIS X 0201 katakana) after JIS X 0208
        (b'\x1b$)B\xc6\xfc\x1b)I\xb1\xb2',                   '日±²'),
        # ESC - F with a final byte not in the table, after ISO 8859-2
        (b'\x1b-B\xb1\x1b-Z\xb1',                             'ą±'),
        # ESC $ ) F with a final byte not in the table, after JIS X 0208
        (b'\x1b$)B\xc6\xfc\x1b$)Z\xc6\xfc',                   '日Æü'),
        # ESC $ - F, a 96^N set, after ISO 8859-5
        (b'\x1b-L\xbf\x1b$-A\xbf',                            'П¿'),
        # More intermediates after the designator are still a GR designation
        (b'\x1b-L\xbf\x1b) A\xbf',                            'П¿'),
        # A known designation after an unknown one still applies
        (b'\x1b)I\xb1\x1b-L\xbf',                             '±П'),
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

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, size):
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
        pass


def hyprland_provider(sock):
    provider = Wl_Hyprland_WindowContext.__new__(Wl_Hyprland_WindowContext)
    provider.first_run = False
    provider.sock = sock
    provider.wm_class = None
    provider.wm_name = None
    return provider


def hyprland_reply(title):
    return json.dumps({'class': 'probeclass', 'title': title}, ensure_ascii=False).encode('utf-8')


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
    ctx = hyprland_provider(sock).get_active_wdw_ctx_hypr_ipc()
    assert ctx == {'wm_class': 'probeclass', 'wm_name': title, 'wndw_ctxt_error': False}, ctx


def test_hyprland_ipc_stops_at_complete_json_on_open_socket():
    """A complete JSON reply ends the read even when the server keeps the socket open."""
    reply = hyprland_reply('probe title }')
    sock = FakeSocket([reply[:14], reply[14:]], closes=False)
    ctx = hyprland_provider(sock).get_active_wdw_ctx_hypr_ipc()
    assert ctx['wm_name'] == 'probe title }', ctx


def test_hyprland_ipc_invalid_utf8_and_bound():
    """Invalid bytes decode with replacement; the read stops at its bound."""
    reply = b'{"class": "probeclass", "title": "bad \xff title"}'
    ctx = hyprland_provider(FakeSocket([reply])).get_active_wdw_ctx_hypr_ipc()
    assert ctx['wm_name'] == 'bad \ufffd title', ctx

    provider = hyprland_provider(FakeSocket([b'x' * 100], closes=False))
    provider._MAX_IPC_REPLY_BYTES = 64
    ctx = provider.get_active_wdw_ctx_hypr_ipc()
    assert ctx['wm_name'] == 'hyprIPC_no_window', ctx
    assert sum(provider.sock.recv_sizes) == 64, provider.sock.recv_sizes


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
        test_compound_text_gl_designations_are_dropped,
        test_compound_text_extended_segments,
        test_compound_text_decoder,
        test_key_context_coerces_provider_values_to_str,
        test_key_context_bytes_title_matches_without_raising,
        test_key_context_does_not_mutate_shared_error_context,
        test_hyprland_ipc_reads_whole_reply_across_a_cut_character,
        test_hyprland_ipc_stops_at_complete_json_on_open_socket,
        test_hyprland_ipc_invalid_utf8_and_bound,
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
        except AssertionError as exc:
            print(f'  FAIL: {test.__name__} -- {exc}')
        finally:
            teardown_function(test)
    print(f'\nScore: {passed_cnt}/{len(tests)} test groups passed')
    return 0 if passed_cnt == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
