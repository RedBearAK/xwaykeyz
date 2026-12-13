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
import time
import types
import codecs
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
from lib.x_property_reply import property_reply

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
    """Answers get_property() from a dict, like a window on an X server."""
    next_id = 0x400001

    def __init__(self, props, parent=None, raises=None):
        self.id = FakeWindow.next_id
        FakeWindow.next_id += 1
        self.props = {atom: FakeProperty(ptype, data) for atom, ptype, data in props}
        self.parent = parent
        self.raises = raises
        self.reads = []
        self.requests = []

    def get_property(self, atom, prop_type, long_offset, long_length):
        self.reads.append(atom)
        self.requests.append((atom, long_offset, long_length))
        if self.raises is not None:
            raise self.raises
        prop = self.props.get(atom)
        if prop is None:
            return None
        return property_reply(prop.property_type, prop.format, prop.value,
                              prop_type, long_offset, long_length)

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


# Each shape of raw WM_CLASS value: (label, type, raw bytes, pair or None).
# None exactly where decoding the whole value and then splitting it (the rule
# before the raw split, _parse_wm_class) gives None: an empty value, or one
# without a NUL that decodes to ''. ESC N and ESC ( B are controls the compound
# text decoder drops, so a part made of them decodes to ''.
WM_CLASS_SHAPES = [
    ('empty',                       STRING,         b'',                                None),
    ('no NUL',                      STRING,         b'probeclass',                      ('probeclass', 'probeclass')),
    ('no NUL, decodes to nothing',  COMPOUND_TEXT,  b'\x1bN\x1b(B',                     None),
    ('no NUL, compound text',       COMPOUND_TEXT,  b'\x1b-Lprobe\xbf',                 ('probeП', 'probeП')),
    ('one NUL, at the end',         STRING,         b'probeclass\0',                    ('probeclass', 'probeclass')),
    ('one NUL, part is nothing',    COMPOUND_TEXT,  b'\x1bN\0',                         ('', '')),
    ('only a NUL',                  STRING,         b'\0',                              ('', '')),
    ('one NUL, in the middle',      STRING,         b'probeinst\0probeclass',           ('probeinst', 'probeclass')),
    ('two NULs',                    STRING,         b'probeinst\0probeclass\0',         ('probeinst', 'probeclass')),
    ('more NULs',                   UTF8_STRING,    b'probeinst\0probeclass\0extra\0', ('probeinst', 'probeclass')),
    ('two NULs in a row',           STRING,         b'probeinst\0\0',                   ('probeinst', '')),
    ('instance is nothing',         COMPOUND_TEXT,  b'\x1b(B\0probeclass\0',            ('', 'probeclass')),
    ('class is nothing',            COMPOUND_TEXT,  b'probeinst\0\x1bN\0',              ('probeinst', '')),
    ('both parts are nothing',      COMPOUND_TEXT,  b'\x1bN\0\x1b(B\0',                 ('', '')),
]


def test_x11_wm_class_shapes_keep_their_meaning():
    """For each shape of raw WM_CLASS value, the pair (or None) read with the
    raw split; None exactly where decoding first and splitting after gives
    None, which is what sends the walk to the parent window."""
    for label, prop_type, raw, expected in WM_CLASS_SHAPES:
        window = FakeWindow([(WM_CLASS, prop_type, raw)])
        provider = make_provider(window)
        got = provider._read_wm_class(window)
        assert got == expected, (label, got)
        decoded_first = _parse_wm_class(provider._decode_text(window, 'WM_CLASS', raw, prop_type))
        assert (got is None) == (decoded_first is None), (label, got, decoded_first)


def test_x11_wm_class_parts_start_in_the_initial_state():
    """Each WM_CLASS part is decoded on its own: a GR designation in the
    instance does not carry over the NUL into the class, and for TEXT and
    other types each part is tested for valid UTF-8 on its own. Decoding the
    whole value first and splitting after gives the other values shown."""
    cases = [
        # ESC - L (ISO 8859-5 into GR) in the instance; the class reads Latin-1 (whole: 'clщБ')
        (COMPOUND_TEXT, b'in\x1b-L\xe9\0cl\xe9\xb1\0',      ('inщ', 'clé±')),
        # Latin-1 instance, UTF-8 class (whole: not UTF-8, so 'cafÃ©')
        (TEXT,          b'\xe9t\xe9\0caf\xc3\xa9\0',         ('été', 'café')),
        (ARBITRARY,     b'\xe9t\xe9\0caf\xc3\xa9\0',         ('été', 'café')),
        # UTF-8 instance, Latin-1 class: the same either way
        (TEXT,          b'caf\xc3\xa9\0\xe9t\xe9\0',         ('café', 'été')),
    ]
    for prop_type, raw, expected in cases:
        window = FakeWindow([(WM_CLASS, prop_type, raw)])
        assert make_provider(window)._read_wm_class(window) == expected, (raw, prop_type)
    # Only an over-long control sequence: text now (a pair), where main dropped it (None)
    for prop_type, raw in ((COMPOUND_TEXT, b'\x1b(   B'), (TEXT, b'\x9b' + b'1' * 17 + b']')):
        window = FakeWindow([(WM_CLASS, prop_type, raw)])
        text = raw.decode('iso8859-1')
        assert make_provider(window)._read_wm_class(window) == (text, text), raw


def test_x11_wm_class_shapes_through_the_walk():
    """A nameless child window holding each shape of WM_CLASS under a named
    parent: a class of None walks to the parent and reports its class and
    title; any pair, even of empty parts, stops at the child."""
    for label, prop_type, raw, expected in WM_CLASS_SHAPES:
        LOG.clear()
        parent = FakeWindow([(NET_WM_NAME, UTF8_STRING, b'probe parent'),
                             (WM_CLASS, STRING, b'parentinst\0parentclass\0')])
        child = FakeWindow([(WM_CLASS, prop_type, raw)], parent=parent)
        provider = make_provider(child)
        ctx = provider.get_window_context()
        check_str_context(ctx)
        if expected is None:
            assert ctx == {'wm_class': 'parentclass', 'wm_name': 'probe parent',
                           'wndw_ctxt_error': False}, (label, ctx)
            assert provider.get_actual_window(child) is parent, label
        else:
            assert ctx['wm_class'] == expected[1], (label, ctx)
            assert ctx['wm_name'] == 'ERR: Xorg_WindowContext: Bad _NET_WM_NAME and WM_NAME', (label, ctx)
            assert provider.get_actual_window(child) is child, label
            assert parent.reads == [], (label, parent.reads)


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
        def get_property(self, atom, prop_type, long_offset, long_length):
            if atom == WM_NAME:
                raise bad_window_error()
            return FakeWindow.get_property(self, atom, prop_type, long_offset, long_length)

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
    # Class and title are each read with one request, bounded by the provider's
    # read limit in 4-byte units (see test_window_property_read.py)
    class_units = title_units = -(-provider._PROPERTY_READ_MAX_BYTES // 4)
    assert parent.requests == [(WM_CLASS, 0, class_units), (NET_WM_NAME, 0, title_units)], parent.requests
    # The proxy's class decides the step up; its title is never read
    assert proxy.requests == [(WM_CLASS, 0, class_units)], proxy.requests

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


def compound_text_mixed_title(size):
    """A crafted title of `size` bytes or more: several GR sets, UTF-8 and
    extended segments, CSI, in an irregular order, one long Latin-1 run."""
    units = [
        b'\x1b-L\xbf\xe0 ', b'\x1b$)B\xc6\xfc\xcb\xdc ', b'\x1b%G' + 'Лxě日'.encode() + b'\x1b%@ ',
        b'\x1b%/1\x80\x89utf-8\x02' + 'éa'.encode() + b' ', b'\x1b)I\xb1\xdf ', b'\x9b1]q\x9b] ',
        b'\x1b-B\xb1\xf3 ', b'\x1b%/1\x80\x89nosuch-\x02\xe9 ',
    ]
    out, index, total = [], 0, 0
    while total < size:
        unit = units[(index * 3 + index // 4) % len(units)]
        if index == 13:
            unit += b'\x1b-A' + b'\xe9' * 300
        out.append(unit)
        total += len(unit)
        index += 1
    return b''.join(out)


class compound_text_limit:
    """Use another decode limit for a block (the sweep below needs small ones)."""
    def __init__(self, limit):
        self.limit = limit

    def __enter__(self):
        self.saved = wc_mod._COMPOUND_TEXT_MAX_BYTES
        wc_mod._COMPOUND_TEXT_MAX_BYTES = self.limit

    def __exit__(self, *exc):
        wc_mod._COMPOUND_TEXT_MAX_BYTES = self.saved


def test_compound_text_limit_holds_at_the_boundary():
    """4095 and 4096 bytes decode in full; 4097 and far more decode as their
    first 4096 bytes, with the same work done as for those 4096."""
    limit = wc_mod._COMPOUND_TEXT_MAX_BYTES
    assert limit == 4096, limit
    head = compound_text_mixed_title(3000)
    head = head + b'Plain tail text, ' * ((limit - len(head)) // 17 + 1)
    tail = compound_text_mixed_title(300000)
    calls = []
    saved = (wc_mod._decode_compound_text_gr, wc_mod._decode_compound_text_segment)
    def counted_gr(data, encoding):
        calls.append(len(data))
        return saved[0](data, encoding)
    def counted_segment(data):
        calls.append(len(data))
        return saved[1](data)
    wc_mod._decode_compound_text_gr, wc_mod._decode_compound_text_segment = counted_gr, counted_segment
    try:
        results = {}
        work = {}
        for size in (limit - 1, limit, limit + 1, limit + len(tail)):
            data = (head[:limit] + tail)[:size]
            calls.clear()
            results[size] = _decode_compound_text(data)
            work[size] = (len(calls), sum(calls))
        with compound_text_limit(10 ** 7):
            unbounded = {size: _decode_compound_text((head[:limit] + tail)[:size])
                         for size in (limit - 1, limit)}
    finally:
        wc_mod._decode_compound_text_gr, wc_mod._decode_compound_text_segment = saved
    assert all(type(text) is str for text in results.values()), results
    assert results[limit - 1] == unbounded[limit - 1]
    assert results[limit] == unbounded[limit]
    assert results[limit + 1] == results[limit]
    assert results[limit + len(tail)] == results[limit]
    assert work[limit + 1] == work[limit] == work[limit + len(tail)], work
    assert work[limit][1] <= limit, work


def test_compound_text_cut_inside_a_sequence():
    """A cut inside an escape, a segment header or name, a multi-byte
    character or a UTF-8 segment drops the cut sequence or gives one U+FFFD."""
    filler = b'\x1b-L' + b'\xbf' * 20 + b'x' * (wc_mod._COMPOUND_TEXT_MAX_BYTES - 23)
    filler_text = _decode_compound_text(filler)
    assert len(filler) == wc_mod._COMPOUND_TEXT_MAX_BYTES and filler_text == 'П' * 20 + 'x' * 4073
    cases = [
        # fragment, bytes of it before the cut, text the cut part gives
        (b'\x1b$)B\xc6\xfc',                                 1,  ''),
        (b'\x1b$)B\xc6\xfc',                                 3,  ''),
        (b'\x1b%/1\x80\x8butf-8\x02\xc3\xa9',               3,  ''),       # escape itself
        (b'\x1b%/1\x80\x8butf-8\x02\xc3\xa9',               5,  ''),       # length header
        (b'\x1b%/1\x80\x8butf-8\x02\xc3\xa9',               9,  ''),       # name
        (b'\x1b%/1\x80\x8butf-8\x02\xc3\xa9',               13, '�'), # inside 'é'
        (b'\x1b$)B\xc6\xfc\xcb\xdc',                         7,  '日�'), # inside '本'
        (b'\x1b%G' + 'Лx日'.encode() + b'\x1b%@',            7,  'Лx�'),
        (b'\x1b%G' + 'Лx日'.encode() + b'\x1b%@',            10, 'Лx日'),   # inside ESC % @
        (b'\x1b%G' + 'Лě12'.encode() + b'\x1b%@',            7,  'Лě'),     # ends in 0x9B, part of 'ě'
        (b'\x1b%G' + 'Лě12'.encode() + b'\x1b%@',            8,  'Лě1'),    # a digit after that 0x9B
        (b'\x1b%/1\x80\x8fiso8859-5\x02\x9b12\x1b-',          19, '\x9b12'), # segment data: 0x9B, digits
        (b'\x1b%/1\x80\x8fiso8859-5\x02\x9b12\x1b-',          21, '\x9b12\x1b-'), # and ESC, kept as data
        (b'\x9b1]probe',                                     2,  ''),
        (b'\x1b)I\xb1\xb2',                                  2,  ''),
    ]
    for fragment, kept, expected in cases:
        data = filler[:len(filler) - kept] + fragment + b'tail \x1b-A\xe9'
        result = _decode_compound_text(data)
        assert type(result) is str
        assert result == filler_text[:len(filler_text) - kept] + expected, (fragment, kept, result[-12:])


def test_compound_text_any_cut_is_a_prefix():
    """Moved over every cut position of a crafted title, the bounded result
    is the start of the full decoding plus at most one U+FFFD."""
    data = compound_text_mixed_title(700)
    with compound_text_limit(10 ** 7):
        full = _decode_compound_text(data)
    for limit in range(1, len(data)):
        with compound_text_limit(limit):
            cut = _decode_compound_text(data)
        assert type(cut) is str, limit
        kept = cut[:-1] if cut.endswith('�') and not full.startswith(cut) else cut
        assert full.startswith(kept), (limit, cut[-10:], full[len(kept) - 10:len(kept) + 2])


def compound_text_decoded_lcp(full, other):
    """Length of the common start of two decodings."""
    length = 0
    for left, right in zip(full, other):
        if left != right:
            break
        length += 1
    return length


def test_compound_text_cut_keeps_everything_before_it():
    """At every cut position, the bounded result keeps all that the bytes
    before the cut decode to (the full decoding of those bytes, up to where it
    stops agreeing with the full input's decoding) and adds at most one
    U+FFFD. Cuts fall inside UTF-8 segments whose text has 0x9B continuation
    bytes followed by digits, and inside extended segments whose data holds
    0x9B, ESC and bytes 0x30 to 0x3F."""
    utf8_digits = (b'\x1b-L' + b'\xbf' * 10 + b'\x1b%G'
                   + ('ě' + '20241213:' * 30 + 'Лě7').encode() + b'\x1b%@end')
    segment_data = b'\x9b12;\x1b-L\x9b3]\xbf0?'
    segment_controls = (b'ab' + b'\x1b%/1\x80' + bytes([0x80 | (10 + len(segment_data))])
                        + b'iso8859-5\x02' + segment_data + b' \x9b1]z\x1b-L\xbf')
    # Runs that look like a control sequence but are longer than any the
    # parser accepts: text, at a cut as in the full value
    long_runs = (b'Title \x1b-L\xbf ' * 3 + b'\x9b' + b'2024;' * 8 + b'\x80 more '
                 + b'\x1b' + b' -' * 6 + b'\xe9 rest ' + b'\x9b1' + b' ' * 5 + b'] end')
    titles = [compound_text_mixed_title(700), utf8_digits, segment_controls + utf8_digits, long_runs]
    for data in titles:
        with compound_text_limit(10 ** 7):
            full = _decode_compound_text(data)
        for limit in range(1, len(data)):
            with compound_text_limit(limit):
                cut = _decode_compound_text(data)
            with compound_text_limit(10 ** 7):
                before_cut = _decode_compound_text(data[:limit])
            kept = cut[:-1] if cut.endswith('�') and not full.startswith(cut) else cut
            assert full.startswith(kept), (limit, cut[-10:])
            # An unfinished control sequence at the cut may be dropped: the
            # bytes before the cut cannot tell whether its final byte follows
            lost = compound_text_decoded_lcp(full, before_cut) - len(kept)
            assert lost <= wc_mod._COMPOUND_TEXT_MAX_UNFINISHED, (limit, lost, cut[-10:])


def test_compound_text_control_sequence_limits():
    """Complete sequences at each limit are dropped and one past it are text,
    in a full value and where the cut falls before the final byte."""
    esc_max = wc_mod._COMPOUND_TEXT_ESC_MAX_INTERMEDIATES
    csi_params = wc_mod._COMPOUND_TEXT_CSI_MAX_PARAMETERS
    csi_inter = wc_mod._COMPOUND_TEXT_CSI_MAX_INTERMEDIATES
    assert (esc_max, csi_params, csi_inter) == (3, 16, 3)
    # sequence without its final byte, final byte, whether it is accepted
    cases = [
        (b'\x1b' + b' ' * esc_max,                         b'F', True),
        (b'\x1b' + b' ' * (esc_max + 1),                   b'F', False),
        (b'\x9b' + b'1;2' * 5 + b'3',                      b']', True),     # 16 parameter bytes
        (b'\x9b' + b'1;2' * 5 + b'34',                     b']', False),    # 17
        (b'\x9b1' + b' ' * csi_inter,                      b'@', True),
        (b'\x9b1' + b' ' * (csi_inter + 1),                b'@', False),
        (b'\x9b' + b'7' * csi_params + b'!' * csi_inter,   b'p', True),
    ]
    filler = b'\x1b-L' + b'\xbf' * 20 + b'x' * (wc_mod._COMPOUND_TEXT_MAX_BYTES - 23)
    filler_text = _decode_compound_text(filler)
    for body, final, accepted in cases:
        as_text = body.decode('iso8859-5')
        # full value
        assert _decode_compound_text(b'\x1b-La' + body + final + b'b') == (
            'ab' if accepted else 'a' + as_text + final.decode() + 'b'), body
        # the cut falls between the body and its final byte
        data = filler[:len(filler) - len(body)] + body + final + b'tail'
        expected = filler_text[:len(filler_text) - len(body)] + ('' if accepted else as_text)
        assert _decode_compound_text(data) == expected, (body, _decode_compound_text(data)[-30:])


def test_compound_text_cut_inside_a_long_utf8_segment():
    """A UTF-8 segment running past the limit keeps the text before the cut:
    its 0x9B continuation bytes and digits are text, not a control sequence."""
    body = 'ě' + '20241213:' * 600
    data = b'\x1b-L' + b'\xbf' * 10 + b'\x1b%G' + body.encode() + b'\x1b%@'
    result = _decode_compound_text(data)
    kept_body_bytes = wc_mod._COMPOUND_TEXT_MAX_BYTES - 16
    assert result == 'П' * 10 + body.encode()[:kept_body_bytes].decode('utf-8', 'replace')
    assert len(result) > 4000


def compound_text_segment(name, data):
    """An extended segment ESC % / 1 with its two length bytes, the name, STX and the data."""
    length = len(name) + 1 + len(data)
    return b'\x1b%/1' + bytes([0x80 | (length >> 7), 0x80 | (length & 0x7f)]) + name + b'\x02' + data


def compound_text_segment_codecs():
    """Each distinct Python codec of the segment map, with the first name mapping to it."""
    seen = {}
    for name, codec in sorted(wc_mod._COMPOUND_TEXT_X_CHARSETS.items()):
        seen.setdefault(codecs.lookup(codec).name, name)
    return sorted(seen.items())


def codec_registry_misses(work):
    """Run work() with a codec search function registered, and return the
    names it was asked for: the names Python's codec registry could not find
    in its cache or with the search functions before it. A name the registry
    finds is not passed on, so this sees a name only if nothing knows it."""
    seen = []
    recording = [True]

    def search(name):
        if recording[0]:
            seen.append(name)
        return None
    codecs.register(search)
    try:
        work()
    finally:
        recording[0] = False
        # codecs.unregister is new in Python 3.10; before it the search
        # function stays registered, returning None for every name
        if hasattr(codecs, 'unregister'):
            codecs.unregister(search)
    return seen


def registry_spelling(name):
    """A name as the codec registry hands it to search functions, loosely:
    case folded, with hyphens and spaces as underscores."""
    return name.lower().replace('-', '_').replace(' ', '_')


def test_compound_text_segment_names_never_reach_the_codec_registry():
    """A name from the window never reaches Python's codec registry: only the
    fixed codec names of the map do, inside bytes.decode(). Names in the map
    are X charset names the registry does not know (BIG5-0, MICROSOFT-CP1251,
    TIS620-0), names outside it are new on every run, so the registry would
    pass either on to the search function recording its misses. Punycode,
    idna and utf-7 are registry names outside the map: ISO 8859-1."""
    unlisted = f'probe-unlisted-{os.getpid()}-{time.monotonic_ns()}'
    cases = [
        (b'BIG5-0',             '中'.encode('big5'),            '中'),
        (b'big5hkscs-0',        '中'.encode('big5hkscs'),       '中'),
        (b'GB18030-0',          '中'.encode('gb18030'),         '中'),
        (b'Microsoft-CP1251',   'Ж'.encode('cp1251'),           'Ж'),
        (b'TIS620-0',           'ก'.encode('tis-620'),          'ก'),
        (b'shift_jis',          '日本'.encode('shift_jis'),     '日本'),
        (b'punycode',           b'bcher-kva',                   'bcher-kva'),
        (b'idna',               b'xn--bcher-kva',               'xn--bcher-kva'),
        (b'utf-7',              b'+BBsEMQ-',                    '+BBsEMQ-'),
        (unlisted.encode(),     b'\xe9',                        'é'),
        (unlisted.upper().encode() + b'.x', b'\xe9',            'é'),
    ]
    results = {}

    def decode_all():
        for name, data, expected in cases:
            results[name] = _decode_compound_text(compound_text_segment(name, data))
    misses = codec_registry_misses(decode_all)
    for name, data, expected in cases:
        assert results[name] == expected, (name, results[name])
    client_names = {registry_spelling(name.decode()) for name, _, _ in cases}
    assert not client_names & {registry_spelling(miss) for miss in misses}, misses
    # The search function does see a name nothing knows, so the check above can fail
    sentinel = unlisted + '-sentinel'

    def look_up_sentinel():
        try:
            b'x'.decode(sentinel)      # (empty bytes decode without a lookup)
        except LookupError:
            pass
    assert registry_spelling(sentinel) in {registry_spelling(miss) for miss in
                                           codec_registry_misses(look_up_sentinel)}
    assert not hasattr(wc_mod, 'codecs'), 'window_context imports codecs again'


def compound_text_decoder_in_c(codec):
    """How the codec's decoder is implemented in C, or None: a builtin
    function or method (the multi-byte codecs, latin-1), or a Python function
    whose only call is one builtin '*_decode' function of the codecs module
    (charmap_decode for the single-byte tables, utf_16_decode and the like)."""
    decode = codecs.lookup(codec).decode
    if isinstance(decode, (types.BuiltinFunctionType, types.BuiltinMethodType)):
        return 'builtin'
    code = getattr(getattr(decode, '__func__', decode), '__code__', None)
    if code is None:
        return None
    callees = [name for name in code.co_names if name.endswith('_decode')]
    if (len(callees) == 1 and set(code.co_names) <= {'codecs', callees[0], 'decoding_table'}
            and isinstance(getattr(codecs, callees[0], None), types.BuiltinFunctionType)):
        return 'codecs.' + callees[0]
    return None


def test_compound_text_segment_codecs_decode_in_c():
    """Every codec of the segment map decodes in C (pure-Python codecs such
    as punycode are superlinear); punycode and idna fail the same check."""
    slow = [(name, codec) for codec, name in compound_text_segment_codecs()
            if compound_text_decoder_in_c(codec) is None]
    assert slow == [], slow
    assert compound_text_decoder_in_c('punycode') is None
    assert compound_text_decoder_in_c('idna') is None


def compound_text_worst_case_segments():
    """Hostile segment data of the limit's size, one shape per codec family:
    lead bytes with bad trails, truncated multi-byte runs, valid and invalid
    bytes in turn, escape-dense input (ISO-2022, HZ, UTF-7), UTF-16 and
    surrogate units, every byte value; each with one irregular element."""
    def fill(units, size=4060):
        out = bytearray()
        index = 0
        while len(out) < size:
            out += units[(index * 5 + index // 3) % len(units)]
            if index == 11:
                out += b'\x00\xff\x1b'
            index += 1
        return bytes(out[:size])
    leads = [bytes([lead, trail]) for lead in range(0x80, 0x100) for trail in (0x20, 0x7f, 0xff)]
    return {
        'leads-bad-trail':  fill(leads[::7]),
        'truncated-runs':   fill([b'\x81', b'\x81\x30', b'\x81\x30\x81', b'\xe6\x97', b'\xf0\x9f\x98',
                                  b'\xd8\x00', b'\x8f\xa1', b'a']),
        'valid-invalid':    fill([b'\xa4\xa4', b'\xff', b'\xc3\xa9', b'\x80', b'\x82\xa0', b'\xfe\xfe\xfe', b'Q']),
        'escape-dense':     fill([b'\x1b$B', b'\x1b(B', b'\x1b(J', b'\x1b$@', b'\x1b$(D', b'\x1b.A', b'\x1bN',
                                  b'~{', b'~}', b'+AGE-', b'+']),
        'utf16-surrogates': fill([b'\xd8\x00', b'\xdc\x00', b'\x00\xd8', b'\xff\xfe', b'\xfe\xff', b'\x00\x41',
                                  b'\xd8\x3d\xde']),
        'all-bytes':        fill([bytes(range(256))[start:start + 17] for start in range(0, 256, 17)]),
    }


def best_seconds(work, repeats=5):
    best = None
    for _ in range(repeats):
        started = time.perf_counter()
        work()
        elapsed = time.perf_counter() - started
        best = elapsed if best is None else min(best, elapsed)
    return best


def test_compound_text_segment_codecs_worst_case_cost():
    """A worst-case segment at the limit decodes, for every codec of the map,
    in no more time than a title of dense designations at the limit, the
    shape that sets the per-title bound (measured here as the baseline, so
    a loaded machine slows both)."""
    designations = b''.join(
        [b'\x1b-L\xbf', b'\x1b)I\xb1', b'\x1b$)B\xc6\xfc', b'\x1b-B', b'\x1b)Z', b'\x9b1]'][(index * 2 + index // 7) % 6]
        for index in range(800))[:4096]
    baseline = best_seconds(lambda: _decode_compound_text(designations))
    shapes = compound_text_worst_case_segments()
    slow = []
    for codec, name in compound_text_segment_codecs():
        for label, data in shapes.items():
            title = compound_text_segment(name.encode(), data)
            assert len(title) <= wc_mod._COMPOUND_TEXT_MAX_BYTES
            spent = best_seconds(lambda: _decode_compound_text(title))
            if spent > baseline:
                slow.append((name, label, round(spent * 1000, 2), round(baseline * 1000, 2)))
    assert slow == [], slow


def compound_text_sample(codec):
    """Text in the codec: the sample characters it can encode, twice, then
    two invalid bytes and two more characters."""
    chars = []
    for char in 'Лě日本語中文한글カナЖжŁĘé€ab 12ﾊ°':
        try:
            char.encode(codec)
            chars.append(char)
        except UnicodeError:
            pass
    return ''.join(chars * 2).encode(codec) + b'\xff\x80' + 'ab'.encode(codec)


def test_compound_text_segment_codecs_cut_property():
    """For every codec of the map and every cut position of a title holding a
    segment of it, the cut result is the start of the full decoding plus at
    most one U+FFFD."""
    failures = []
    for codec, name in compound_text_segment_codecs():
        data = b'Q\x1b-L\xbf' + compound_text_segment(name.encode(), compound_text_sample(codec)) + b'Z'
        with compound_text_limit(10 ** 7):
            full = _decode_compound_text(data)
        for limit in range(1, len(data)):
            with compound_text_limit(limit):
                cut = _decode_compound_text(data)
            kept = cut[:-1] if cut.endswith('�') and not full.startswith(cut) else cut
            if not full.startswith(kept):
                failures.append((name, limit, cut[-6:]))
    assert failures == [], failures[:10]


def test_x11_wm_class_cut_never_changes_the_class():
    """WM_CLASS is split at its NUL bytes before decoding, so a cut instance
    part leaves the class alone, and a long class part is cut as the class."""
    long_instance = b'\x1b-L' + b'instance' * 600 + b'\x00\xbfClassName\x00'
    ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'probe'),
                             (WM_CLASS, COMPOUND_TEXT, long_instance)])
    assert ctx['wm_class'] == '¿ClassName'
    long_class = b'inst\x00\x1b-L' + b'\xbf' * 5000 + b'\x00'
    ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'probe'),
                             (WM_CLASS, COMPOUND_TEXT, long_class)])
    assert ctx['wm_class'] == 'П' * (wc_mod._COMPOUND_TEXT_MAX_BYTES - 3)
    # A NUL in an extended segment's data (UTF-16BE 'A' is 00 41) ends the
    # instance part, by the raw split python-xlib uses for STRING: the
    # instance is the segment cut before its data and the class is 'A'.
    # Decoding first would give ('A', 'ProbeClass').
    nul_in_segment = b'\x1b%/1\x80\x8bUTF-16BE\x02\x00A' + b'\x00ProbeClass\x00'
    window = FakeWindow([(NET_WM_NAME, UTF8_STRING, b'probe'),
                         (WM_CLASS, COMPOUND_TEXT, nul_in_segment)])
    assert make_provider(window)._read_wm_class(window) == ('', 'A')
    single = b'\x1b-L' + b'\xbf' * 5000
    ctx, _, _ = context_for([(NET_WM_NAME, UTF8_STRING, b'probe'),
                             (WM_CLASS, COMPOUND_TEXT, single)])
    assert ctx['wm_class'] == 'П' * (wc_mod._COMPOUND_TEXT_MAX_BYTES - 3)


def test_x11_compound_text_cut_is_logged_once_per_window():
    """A cut title is logged with the property name, its size and the limit,
    once per window, not on every query."""
    title = b'\x1b-L' + b'\xbf' * 6000
    window = FakeWindow([(NET_WM_NAME, COMPOUND_TEXT, title), CLASS_PROP])
    provider = make_provider(window)
    for extra in (0, 700, 41):
        # the title grows between queries; still one line for this window
        window.props[NET_WM_NAME] = FakeProperty(COMPOUND_TEXT, title + b'\xbf' * extra)
        ctx = provider.get_window_context()
        assert ctx['wm_name'] == 'П' * (wc_mod._COMPOUND_TEXT_MAX_BYTES - 3)
    cut_lines = [line for line in LOG if 'holds' in line]
    assert len(cut_lines) == 1, LOG
    assert '_NET_WM_NAME holds 6003 bytes' in cut_lines[0]
    assert f'first {wc_mod._COMPOUND_TEXT_MAX_BYTES}' in cut_lines[0]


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
        # A name not in the map: the data reads as ISO 8859-1
        (b'\x1b%/1\x80\x8anosuch-0\x02\xa1x',                   '¡x'),
        # An X charset name Python spells differently: BIG5-0 is Big5
        (b'\x1b%/1\x80\x89BIG5-0\x02\xa4\xa4',                  '中'),
        # A less common name in the map: KOI8-T
        (b'\x1b%/1\x80\x88koi8-t\x02\xe1',                      'А'),
        # Names of Python codecs outside the map (not text, or not in C): ISO 8859-1
        (b'\x1b%/1\x80\x88base64\x02\xa1x',                     '¡x'),
        (b'\x1b%/1\x80\x86idna\x02\xa1x',                       '¡x'),
        # A name not in the map, however long, or with other characters, is unknown
        (b'\x1b%/1\x80\xa3' + b'u' * 33 + b'\x02\xa1',             '¡'),
        (b'\x1b%/1\x80\x88utf 8\x02\xc3\xa9',                    'Ã©'),
        (b'\x1b%/1\x80\x89utf-8\xff\x02\xc3\xa9',                'Ã©'),     # not ASCII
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
        (b'\x1b-L\xbf\x1b%/1\x80\x87utf-8\x02\xbf\xbf',          'П�П'),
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


def standalone_tests():
    """Every test of this file, in the order the standalone runner runs them."""
    return [
        test_x11_invalid_utf8_title_is_replaced_not_raised,
        test_x11_other_title_types_decode_to_str,
        test_x11_wm_class_tolerant_reading,
        test_x11_wm_class_shapes_keep_their_meaning,
        test_x11_wm_class_shapes_through_the_walk,
        test_x11_wm_class_parts_start_in_the_initial_state,
        test_x11_wm_name_fallback_types_and_log_once,
        test_x11_log_once_memory_is_bounded,
        test_x11_read_errors_do_not_escape,
        test_x11_focus_proxy_walk_and_single_read,
        test_compound_text_unknown_gr_designations_reset_to_latin1,
        test_compound_text_jisx0201_katakana,
        test_compound_text_limit_holds_at_the_boundary,
        test_compound_text_cut_inside_a_sequence,
        test_compound_text_any_cut_is_a_prefix,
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
        test_compound_text_cut_keeps_everything_before_it,
        test_compound_text_control_sequence_limits,
        test_compound_text_cut_inside_a_long_utf8_segment,
        test_compound_text_segment_names_never_reach_the_codec_registry,
        test_compound_text_segment_codecs_decode_in_c,
        test_compound_text_segment_codecs_worst_case_cost,
        test_compound_text_segment_codecs_cut_property,
        test_x11_wm_class_cut_never_changes_the_class,
        test_x11_compound_text_cut_is_logged_once_per_window,
        test_standalone_runner_lists_every_test,
    ]


def test_standalone_runner_lists_every_test():
    """The standalone runner's list holds every test_* function of this file."""
    listed = {test.__name__ for test in standalone_tests()}
    defined = {name for name, value in globals().items()
               if name.startswith('test_') and callable(value)}
    assert defined == listed, (sorted(defined - listed), sorted(listed - defined))


def main():
    tests = standalone_tests()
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
