"""
tests/test_window_property_read.py

The X11 provider reads each title and class property with one GetProperty
request for at most _PROPERTY_READ_MAX_BYTES (64 KiB), in the protocol's
4-byte units. A value up to that size is read whole and handled as before:
UTF8_STRING and STRING decoded whole, compound text through its decoder with
the decoder's own 4096-byte limit, WM_CLASS split on NUL before decoding,
other types guessed as UTF-8 on the whole value. The reply's bytes_after
tells that a property holds more, without fetching it: such a value is cut
at the read limit, decoded as cut, and logged once per window and property
with its size. A format other than 8 is rejected from that reply, with no
further request. python-xlib's get_full_property, used before, fetched the
whole rest of the value in a second request before the format was looked at.

Fake Xlib windows answer GetProperty as an X server does (lib/x_property_reply)
and record every request: no display needed.
"""
import os
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest

from Xlib import X, Xatom
from Xlib.xobject.drawable import Window

from lib.x_property_reply import property_reply
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import Xorg_WindowContext, _decode_compound_text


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


ATOMS = {'_NET_WM_NAME': 400, 'UTF8_STRING': 401, 'COMPOUND_TEXT': 402, 'PROBE_TYPE': 403}
NET_WM_NAME     = ATOMS['_NET_WM_NAME']
UTF8_STRING     = ATOMS['UTF8_STRING']
COMPOUND_TEXT   = ATOMS['COMPOUND_TEXT']
PROBE_TYPE      = ATOMS['PROBE_TYPE']
WM_CLASS        = Xatom.WM_CLASS
WM_NAME         = Xatom.WM_NAME
STRING          = Xatom.STRING
READ            = Xorg_WindowContext._PROPERTY_READ_MAX_BYTES
DECODE          = wc_mod._COMPOUND_TEXT_MAX_BYTES
TEN_MEGABYTES   = 10 * 1000 * 1000
CLASS_PROP      = (WM_CLASS, [(STRING, 8, b'probeinst\0probeclass\0')])


class ReadWindow:
    """A window that answers get_property() as an X server does and records
    each request as (atom, long_offset, long_length). A property's entry is a
    list of states (type, format, value), or None for not set; each request
    takes the next state, the last one staying: a property can change type,
    format or value, or vanish, between two requests."""
    next_id = 0x700001

    def __init__(self, props, parent=None):
        self.id = ReadWindow.next_id
        ReadWindow.next_id += 1
        self.props = {atom: list(states) for atom, states in props.items()}
        self.parent = parent
        self.requests = []

    def get_property(self, atom, prop_type, long_offset, long_length):
        self.requests.append((atom, long_offset, long_length))
        states = self.props.get(atom)
        if not states:
            return None
        state = states.pop(0) if len(states) > 1 else states[0]
        if state is None:
            return None
        return property_reply(*state, prop_type, long_offset, long_length)

    def query_tree(self):
        return type('Tree', (), {'parent': self.parent})()


class ReadDisplay:
    def __init__(self, window):
        self.window = window

    def get_atom(self, name, only_if_exists=False):
        return ATOMS[name]

    def get_input_focus(self):
        return type('Focus', (), {'focus': self.window})()


def provider_for(window):
    provider = Xorg_WindowContext()
    provider.Window = ReadWindow
    provider._display = ReadDisplay(window)
    return provider


def units(limit):
    return -(-limit // 4)


def value_of(fmt, size):
    """A property value of `size` bytes in this format, text-like for format 8."""
    if fmt == 8:
        return (b'probe ' * (size // 6 + 1))[:size]
    return array('H' if fmt == 16 else 'I', bytes(size - size % (fmt // 8)))


def whole_reader(window):
    """A provider that reads any value whole: the reference for values up to
    the read limit, which the bounded provider must read the same way."""
    provider = provider_for(window)
    provider._PROPERTY_READ_MAX_BYTES = 100 * TEN_MEGABYTES
    return provider


def title_of(prop_type, value, reader=provider_for):
    window = ReadWindow(dict([(NET_WM_NAME, [(prop_type, 8, value)]), CLASS_PROP]))
    return reader(window).get_window_context()['wm_name']


def test_each_property_is_read_with_one_bounded_request():
    """Title and class of 0, limit-1, limit, limit+1 bytes and 10 MB, in
    formats 8, 16 and 32: one request each, from offset 0, for the read
    limit in 4-byte units; only format 8 is used."""
    for fmt in (8, 16, 32):
        for size in (0, DECODE + 1, READ - 1, READ, READ + 1, TEN_MEGABYTES):
            window = ReadWindow({
                NET_WM_NAME:    [(UTF8_STRING, fmt, value_of(fmt, size))],
                WM_CLASS:       [(STRING, fmt, value_of(fmt, size))],
                WM_NAME:        [(STRING, fmt, value_of(fmt, size))],
            })
            ctx = provider_for(window).get_window_context()
            label = (fmt, size)
            atoms = [atom for atom, _, _ in window.requests]
            assert len(atoms) == len(set(atoms)) and WM_CLASS in atoms, (label, window.requests)
            for atom, offset, length in window.requests:
                assert offset == 0 and length == units(READ), (label, atom, offset, length)
            if fmt != 8:
                # neither class nor title: the walk goes up, and there is no parent
                assert ctx == {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': False}, (label, ctx)
                assert atoms == [WM_CLASS, NET_WM_NAME], (label, window.requests)
            elif size:
                assert ctx['wm_name'] == value_of(8, min(size, READ)).decode(), label


def test_read_limit_at_the_limit_and_one_past():
    """For limits in bytes that are and are not a whole number of 4-byte
    units: a value one short of the limit and at it is read whole and not
    cut; one past it is cut to the limit, and that is logged once with the
    property's size."""
    for limit in (READ - 3, READ - 2, READ - 1, READ, READ + 1, 4, 1):
        for size in (limit - 1, limit, limit + 1):
            if size < 0:
                continue
            LOG.clear()
            value = value_of(8, size)
            window = ReadWindow({NET_WM_NAME: [(UTF8_STRING, 8, value)]})
            provider = provider_for(window)
            for _ in range(3):
                data, prop_type, cut = provider._read_property_bytes(
                    window, NET_WM_NAME, '_NET_WM_NAME', limit)
                assert data == value[:limit] and prop_type == UTF8_STRING, (limit, size)
                assert cut == (size > limit), (limit, size)
            assert all(length == units(limit) for _, _, length in window.requests), window.requests
            if size > limit:
                assert LOG == [f'_NET_WM_NAME holds {size} bytes; only the first {limit} are read '
                               f'(window {window.id:#x})'], LOG
            else:
                assert LOG == [], LOG


def test_values_up_to_the_read_limit_read_as_whole_values():
    """Titles of every type and WM_CLASS values up to the read limit give
    what a read of the whole value gives (sizes past the compound text
    decoder's 4096 bytes included): the read limit cuts nothing there."""
    cjk = '漢字かなカナ 한국어 probe '.encode() * 700          # about 12 kB, as a real CJK title
    latin = 'Café über naïve probe '.encode('latin-1') * 300
    designations = b''.join([b'\x1b-L\xbf', b'\x1b)I\xb1', b'\x1b$)B\xc6\xfc', b'\x1b-B',
                             b'\x1b)Z', b'\x9b1]', b'probe'][(index * 2 + index // 7) % 7]
                            for index in range(30000))
    titles = [(UTF8_STRING, cjk), (STRING, latin), (COMPOUND_TEXT, designations),
              (PROBE_TYPE, cjk), (PROBE_TYPE, latin), (PROBE_TYPE, b'a' * 4095 + b'\xc3' + b'xyz')]
    for prop_type, value in titles:
        for size in (DECODE - 1, DECODE, DECODE + 1, 12000, READ - 1, READ):
            part = value[:size]
            assert title_of(prop_type, part) == title_of(prop_type, part, whole_reader), (prop_type, size)
    classes = [b'i' * (READ - 12) + b'\0ProbeClass\0',
               b'\x1b-L' + b'\xbf' * 9000 + b'\0' + b'\x1b)I' + b'\xb1' * 9000 + b'\0',
               b'inst\0' + cjk[:READ - 6],
               b'i' * READ,
               b'\x1bN\x1b(B' * 100,
               b'inst\0' + b'K' * (READ - 6) + b'\0']
    for raw in classes:
        assert len(raw) <= READ, len(raw)
        for prop_type in (STRING, UTF8_STRING, COMPOUND_TEXT):
            window = ReadWindow({WM_CLASS: [(prop_type, 8, raw)]})
            assert (provider_for(window)._read_wm_class(window)
                    == whole_reader(window)._read_wm_class(window)), (raw[:12], prop_type)


def test_titles_past_the_read_limit():
    """Past the read limit, each type is decoded from the bytes read: UTF-8
    cut inside a character gives one U+FFFD, Latin-1 is cut anywhere,
    compound text was already cut by its decoder, and another type is
    guessed as UTF-8 on the bytes read without a character cut at the end."""
    utf8 = b'x' + 'é'.encode() * READ                      # the cut falls inside an 'é'
    assert title_of(UTF8_STRING, utf8) == 'x' + 'é' * ((READ - 1) // 2) + '�'
    latin = 'Café über probe '.encode('latin-1') * (READ // 8)
    assert title_of(STRING, latin) == latin[:READ].decode('latin-1')
    compound = b'\x1b-L' + b'\xbf' * (2 * READ)
    assert title_of(COMPOUND_TEXT, compound) == _decode_compound_text(compound)
    assert title_of(PROBE_TYPE, utf8) == 'x' + 'é' * ((READ - 1) // 2) + '�'
    # not UTF-8 before the cut: the guess falls back to compound text, as for a whole value
    odd = b'\xe9t\xe9 ' * READ
    assert title_of(PROBE_TYPE, odd) == _decode_compound_text(odd)
    LOG.clear()
    title_of(UTF8_STRING, utf8)
    assert LOG == [f'_NET_WM_NAME holds {len(utf8)} bytes; only the first {READ} are read '
                   f'(window {ReadWindow.next_id - 1:#x})'], LOG


def test_wm_class_past_the_read_limit():
    """Past the read limit: a class part whose NUL is not within the read is
    unknown, '', never a prefix of the class (keymap conditions are regular
    expressions on the class, so a prefix could match a condition the real
    class does not); so is the class after an instance part longer than the read,
    or whose NUL is the last byte read."""
    cases = [
        # (label, raw, pair); READ bytes are read
        ('class and its NUL end at the read end',
            b'i' * (READ - 12) + b'\0ProbeClass\0',              ('i' * (READ - 12), 'ProbeClass')),
        ('class ends at the read end, its NUL one past',
            b'i' * (READ - 11) + b'\0ProbeClass\0',              ('i' * (READ - 11), '')),
        ('class one byte further',
            b'i' * (READ - 10) + b'\0ProbeClass\0',              ('i' * (READ - 10), '')),
        ('only the first byte of the class read',
            b'i' * (READ - 2) + b'\0ProbeClass\0',               ('i' * (READ - 2), '')),
        ('class without a NUL, value at the read limit',
            b'inst\0' + b'K' * (READ - 5),                        ('inst', 'K' * (READ - 5))),
        ('class running far past the read',
            b'inst\0' + b'K' * READ + b'\0',                      ('inst', '')),
        ('a third part past the read does not matter',
            b'inst\0ProbeClass\0' + b'x' * READ,                  ('inst', 'ProbeClass')),
    ]
    for label, raw, expected in cases:
        for prop_type in (STRING, COMPOUND_TEXT):
            window = ReadWindow({WM_CLASS: [(prop_type, 8, raw)]})
            got = provider_for(window)._read_wm_class(window)
            if prop_type == COMPOUND_TEXT:
                # the decoder's own limit cuts a long instance part
                expected = (expected[0][:DECODE], expected[1][:DECODE])
            assert got == expected, (label, prop_type, got[0][-4:], got[1][:12])
    long_instance = b'i' * TEN_MEGABYTES + b'\0ProbeClass\0'
    window = ReadWindow({WM_CLASS: [(STRING, 8, long_instance)]})
    assert provider_for(window)._read_wm_class(window) == ('i' * READ, '')
    # The instance's NUL is the last byte read: the class follows, unread
    at_the_end = b'i' * (READ - 1) + b'\0ProbeClass\0'
    window = ReadWindow({WM_CLASS: [(STRING, 8, at_the_end)]})
    assert provider_for(window)._read_wm_class(window) == ('i' * (READ - 1), '')
    # Compound text past both limits: the decoder's line says the part is
    # longer than what was read, and the read's line gives the real size
    LOG.clear()
    no_nul = b'\x1b-L' + b'\xbf' * (2 * READ)
    window = ReadWindow({WM_CLASS: [(COMPOUND_TEXT, 8, no_nul)]})
    provider_for(window)._read_wm_class(window)
    assert f'WM_CLASS holds {len(no_nul)} bytes; only the first {READ} are read' in LOG[0], LOG
    assert f'WM_CLASS instance holds more than {READ} bytes of compound text' in LOG[1], LOG
    assert len(LOG) == 2, LOG


def test_compound_text_cut_by_a_read_limit_below_the_decoder_limit():
    """With a read limit below the decoder's own, the read's cut reaches the
    decoder as its cut flag: a control sequence cut before its final byte at
    the end of the read is dropped, not shown as text. The shipped read
    limit (64 KiB) is far past the decoder's 4096 bytes, so only a smaller
    read limit shows this."""
    lead = b'Caf\xe9 probe \x1b-L\xb6\xd8 text '
    rows = [
        # (read limit, bytes read: lead + tail, rest of the value)
        (999,  b'\x1b$(',                         b'BF|K\\'),             # 94x94 designation
        (1000, b'\x1b%/',                         b'2\x80\x88gbk-0\x02\xa7\xa8'),  # extended segment
        (1003, b'\x1b%G\xc3\xa9 utf \x1b%',          b'@ after'),          # end of a UTF-8 segment
        (2049, b'\x1b',                           b'-A\xe9'),              # designation into GR
        (4095, b'\x9b1',                          b']'),                    # CSI direction
    ]
    for limit, tail, rest in rows:
        head = (lead * (limit // len(lead) + 1))[:limit - len(tail)]
        value = head + tail + rest
        expected = _decode_compound_text(head)
        if tail.startswith(b'\x1b%G'):
            expected += '\xe9 utf '
        window = ReadWindow(dict([(NET_WM_NAME, [(COMPOUND_TEXT, 8, value)]), CLASS_PROP]))
        provider = provider_for(window)
        provider._PROPERTY_READ_MAX_BYTES = limit
        got = provider.get_window_context()['wm_name']
        assert got == expected, (limit, tail, got[-12:], expected[-12:])
        assert (NET_WM_NAME, 0, units(limit)) in window.requests
    # A WM_CLASS instance part running past such a read: its unfinished
    # sequence is dropped too, and the class is unknown
    window = ReadWindow({WM_CLASS: [(COMPOUND_TEXT, 8, b'inst' * 250 + b'\x1b-' + b'A\xe9\0Class\0')]})
    provider = provider_for(window)
    provider._PROPERTY_READ_MAX_BYTES = 1002
    assert provider._read_wm_class(window) == ('inst' * 250, '')


def test_property_that_changes_or_vanishes_between_requests():
    """Each property is one request, so one reply: a property that changes
    format or type, or vanishes, right after it is read cannot mix two
    replies. python-xlib's get_full_property, used before, sends a second
    request for a value past its first one, and joins the two replies."""
    long_title = 'probe title '.encode() * 100
    changing = {
        'format 8 then 32':     [(UTF8_STRING, 8, long_title), (UTF8_STRING, 32, array('I', [7] * 300))],
        'set then vanished':    [(UTF8_STRING, 8, long_title), None],
        'type then another':    [(UTF8_STRING, 8, long_title), (COMPOUND_TEXT, 8, b'\x1b-L\xbf' * 300)],
    }
    for label, states in changing.items():
        window = ReadWindow(dict([(NET_WM_NAME, list(states)), CLASS_PROP]))
        ctx = provider_for(window).get_window_context()
        assert ctx['wm_name'] == long_title.decode() and ctx['wm_class'] == 'probeclass', (label, ctx)
        assert [atom for atom, _, _ in window.requests].count(NET_WM_NAME) == 1, (label, window.requests)
    # What the two requests of get_full_property make of the same windows:
    # an exception, or the first reply's bytes under the second reply's format or type
    window = ReadWindow({NET_WM_NAME: list(changing['set then vanished'])})
    with pytest.raises(AttributeError):
        Window.get_full_property(window, NET_WM_NAME, X.AnyPropertyType, sizehint=10)
    window = ReadWindow({NET_WM_NAME: list(changing['format 8 then 32'])})
    mixed = Window.get_full_property(window, NET_WM_NAME, X.AnyPropertyType, sizehint=10)
    assert mixed.format == 32 and mixed.value.startswith(b'probe title'), mixed.value[:20]
    window = ReadWindow({NET_WM_NAME: list(changing['type then another'])})
    mixed = Window.get_full_property(window, NET_WM_NAME, X.AnyPropertyType, sizehint=10)
    assert mixed.property_type == COMPOUND_TEXT and mixed.value.startswith(b'probe title'), mixed.value[:20]


# End of file #
