"""
tests/test_compound_text_gl.py

Compound text designates 94-character sets into GL with ESC ( F and 94x94
sets with ESC $ ( F. xterm and xmessage write such titles (WM_NAME as
COMPOUND_TEXT) for Japanese, Chinese and Korean text in any locale, UTF-8
included, through libX11. The decoder keeps GL designation state:

- 94x94 sets in GL (ESC $ ( A, B, C: GB 2312, JIS X 0208, KS C 5601) take
  bytes 0x21 to 0x7E in pairs, decoded as their GR forms with the high bit
  set. A lone byte (an odd count, or one ended by space, a control, DEL or
  a GR byte) gives one U+FFFD; an undefined pair gives one U+FFFD and the
  next pair starts two bytes on. Any other 94x94 set gives one U+FFFD per
  pair.
- 94-sets in GL: ASCII (ESC ( B), JIS X 0201 Roman (ESC ( J: yen sign at
  0x5C, overline at 0x7E), JIS X 0201 katakana (ESC ( I). Any other 94-set
  reads as ASCII.
- The short forms ESC $ @, A, B are not written by libX11, which returns
  them unchanged, ESC included, and stay unknown sequences here: dropped,
  GL unchanged.
- GL and GR keep their sets across each other's designations and across
  UTF-8 and extended segments. A NUL starts both afresh, as libX11 splits a
  value at each NUL first: in text, in a UTF-8 segment and in an extended
  segment's length or name, each of which ends there, what follows read as
  plain text until the next sequence. A NUL in an extended segment's
  declared data is data: libX11 does not read those segments, and UTF-16
  and UTF-32 data holds NUL bytes.

The rows marked libX11 were produced by libX11 1.8.14 on a private Xvfb (a
small C program calling XmbTextListToTextProperty and
XmbTextPropertyToTextList); they are fixed here, no compiler needed.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import _decode_compound_text

REPLACEMENT = '�'


def in_gr(codec, gl_bytes):
    """GL bytes of a 94x94 set decoded as its GR form, the reference."""
    return bytes(byte | 0x80 for byte in gl_bytes).decode(codec)


class compound_text_limit:
    """Use another decode limit for a block."""
    def __init__(self, limit):
        self.limit = limit

    def __enter__(self):
        self.saved = wc_mod._COMPOUND_TEXT_MAX_BYTES
        wc_mod._COMPOUND_TEXT_MAX_BYTES = self.limit

    def __exit__(self, *exc):
        wc_mod._COMPOUND_TEXT_MAX_BYTES = self.saved


# Titles as libX11 1.8.14 encodes them (XmbTextListToTextProperty, compound
# text style), in the locale named, and the title that was encoded
LIBX11_ENCODED = [
    ('ja_JP.eucJP',     b'\x1b$(BF|K\\8l$N%?%$%H%k',                          '日本語のタイトル'),
    ('en_US.UTF-8',     b'\x1b$(BCfJ8\x1b$(A1jLb\x1b(B \x1b$(ACGUb',          '中文标题 们这'),
    ('ko_KR.EUC-KR',    b'\x1b$(CGQ19>n\x1b(B \x1b$(CA&8q',                   '한국어 제목'),
    ('ko_KR.UTF-8',     b'\x1b$(Clm\\be^*N+?+$+H+k',                          '日本語のタイトル'),
    ('ko_KR.UTF-8',     b'\x1b$(CqiY~\x1b$(A1jLb\x1b(B \x1b$(ACGUb',          '中文标题 们这'),
    ('zh_CN.UTF-8',     b'\x1b$(AHU1>\x1b%G\xe8\xaa\x9e\x1b%@$N%?%$%H%k',      '日本語のタイトル'),
    ('zh_CN.UTF-8',     b'\x1b$(AVPND1jLb\x1b(B \x1b$(ACGUb',                 '中文标题 们这'),
    ('en_US.UTF-8',     b'abc \x1b$(B4A;z\x1b(B d\xe9j\xe0 \x1b)I\xb6\xc5 \x1b-A\xa5~\\',
                                                                             'abc 漢字 déjà ｶﾅ ¥~\\'),
    ('ko_KR.UTF-8',     b'abc \x1b$(CySm.\x1b(B d\xe9j\xe0 \x1b)I\xb6\xc5 \x1b-A\xa5~\\',
                                                                             'abc 漢字 déjà ｶﾅ ¥~\\'),
    ('ja_JP.UTF-8',     b"\x1b$(B'(\x1b(B \x1b$(B'Z\x1b(B \xe9",              'Ж и é'),
    ('zh_CN.UTF-8',     b"\x1b$(A'(\x1b(B \x1b$(A'Z\x1b(B \xe9",              'Ж и é'),
    ('ko_KR.UTF-8',     b'\x1b$(C,(\x1b(B \x1b$(C,Z\x1b(B \xe9',              'Ж и é'),
    ('ja_JP.UTF-8',     b'\xa5 \x1b(J~',                                     '¥ ‾'),
    ('zh_CN.GBK',       b'\x1b%/2\x80\x8egbk-0\x02\xd6\xd0\xce\xc4\xb1\xea\xcc\xe2\x1b(B '
                        b'\x1b%/2\x80\x8agbk-0\x02\xc3\xc7\xd5\xe2',          '中文标题 们这'),
]


def test_titles_as_libx11_encodes_them():
    for locale, data, title in LIBX11_ENCODED:
        assert _decode_compound_text(data) == title, (locale, data, _decode_compound_text(data))


# Values libX11 1.8.14 decodes (XmbTextPropertyToTextList, ja_JP.UTF-8 and
# en_US.UTF-8 alike), its list elements joined with NUL, and this decoder's
# text where it differs on purpose
LIBX11_DECODED = [
    # value,                                              libX11,           here (None: the same)
    (b'\x1b$(BF|K\\',                                     '日本',           None),
    (b'\x1b$(BF|\x1b(BA',                                 '日A',            None),
    (b'\x1b$(AVP',                                        '中',             None),
    (b'\x1b$(CGQ',                                        '한',             None),
    (b'\x1b(Ja\\~b',                                      'a¥‾b',           None),
    (b'\x1b$(BF%\x1b%G\xe8\xaa\x9e\x1b%@N%',              '謄語離',         None),     # GL kept across a UTF-8 segment
    (b'\x1b$(BF|\x1b-A\xe9K\\',                           '日é本',          None),     # and across a GR designation
    (b'\x1b$(BF|\xe9K\\',                                 '日é本',          None),     # GR bytes between pairs
    (b'\x1b$)B\xc6\xfc\x1b$(CGQ',                         '日한',           None),     # 94x94 sets in GR and GL
    (b'\x1b-L\xe9\0\xe9',                                 'щ\0é',           None),     # GR starts afresh at a NUL
    (b'\x1b$)B\xc6\xfc\0\xc6\xfc',                        '日\0Æü',         None),
    (b'\x1b$(BF\0|K\\',                                   '\0|K\\',         '�\0|K\\'),  # and GL; a lone byte
    (b'\x1b$(BF|K',                                       '日',             '日�'),      # libX11 drops it
    (b'\x1b$BF|K\\',                                      '\x1b$BF|K\\',    'F|K\\'),         # short form: libX11 1.8.14 keeps it, ESC included
    # the reset at a NUL shows after the next control sequence too
    (b'\x1b$(BF|\0F|\x9b1]F|',                            '日\0F|F|',       None),
    (b'\x1b-L\xe9\0\xe9\x1b(B\xe9',                         'щ\0éé',          None),
    # a NUL ends a UTF-8 segment: what follows is plain text until the next
    # sequence (ESC % @ outside a segment changes nothing)
    (b'\x1b$(BF|\x1b%Ga\0b\x1b%@F|',                       '日a\0bF|',       None),
    (b'\x1b-L\xe9\x1b%Ga\0b\x1b%@\xe9',                     'щa\0bé',         None),
    (b'\x1b%G\0ab\x1b%@F|',                                '\0abF|',         None),
    (b'\x1b%Gab\0\x1b%@F|',                                'ab\0F|',         None),
    (b'\x1b%G\xc3\xa9\0\xc3\xa9\x1b%@',                      'é\0Ã©',          None),
    (b'\x1b$\0(BF|',                                       '\x1b$\0(BF|',    None),     # in a designation
    # an extended segment, whose header libX11 1.8.14 shows as text: a NUL
    # in its declared data is data, one in its length or name ends it
    (b'\x1b%/1\x80\x88utf-8\x02a\0b\xe9',      '\x1b%/1\x80\x88utf-8\x02a\0bé',   'a\0bé'),           # in the data
    (b'\x1b%/1\x80\x88utf-8\x02\0ab',          '\x1b%/1\x80\x88utf-8\x02\0ab',   '\0ab'),            # at its start
    (b'\x1b%/1\x80\x88utf-8\x02ab\0F|',        '\0F|',                           'ab\0F|'),          # at its end
    (b'\x1b%/1\x80\x88ut\0f-8\x02ab\xe9',      '\x1b%/1\x80\x88ut\0f-8\x02abé',  '\0f-8\x02abé'),    # in the name
    (b'\x1b%/1\x80\0utf-8\x02ab',              '\x1b%/1\x80\0utf-8\x02ab',       '\0utf-8\x02ab'),   # in the length
    (b'\x1b$(ZF|',                                        'F|',             '�'),        # unknown 94x94 set
    (b'\x1b$(D+1F|',                                      'é泒',            '��'),  # JIS X 0212: not written by libX11
    (b'\x1b(I6E',                                         '6E',             'ｶﾅ'),            # katakana in GL: ISO 2022's meaning
    (b'\x1b(Za\\b',                                       'a\\b',           None),            # unknown 94-set: ASCII
]


def test_values_as_libx11_decodes_them():
    for data, libx11, here in LIBX11_DECODED:
        expected = libx11 if here is None else here
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


def test_94x94_pairs_at_their_edges():
    """Pairs ended early, undefined pairs, unknown sets, controls and GR
    bytes inside pairs: each defined, in irregular rows."""
    jis = lambda gl_bytes: in_gr('euc_jp', gl_bytes)
    cases = [
        # odd counts
        (b'\x1b$(BF',                                     REPLACEMENT),
        (b'\x1b$(BF|K',                                   '日' + REPLACEMENT),
        (b'\x1b$(BF|K\\8',                                '日本' + REPLACEMENT),
        # space, controls and DEL end a pair and are kept
        (b'\x1b$(BF|K F|\tK\\',                           '日' + REPLACEMENT + ' 日\t本'),
        (b'\x1b$(B$N8\nlF|',                              'の' + REPLACEMENT + '\n' + jis(b'lF') + REPLACEMENT),
        (b'\x1b$(B%?\x7f%$%H\x7f',                        'タ\x7fイト\x7f'),
        # a GR byte inside a pair ends it and decodes in GR
        (b'\x1b-L\x1b$(B4\xbfA;z',                        REPLACEMENT + 'П' + jis(b'A;') + REPLACEMENT),
        # undefined pairs: one U+FFFD each, the next pair two bytes on
        (b'\x1b$(B)!F|',                                  REPLACEMENT + '日'),
        (b'\x1b$(B)!F|/~*"K\\',                           REPLACEMENT + '日' + REPLACEMENT * 2 + '本'),
        (b'\x1b$(C$T$!',                                  REPLACEMENT + 'ㄱ'),        # KS C 5601 filler alone
        # unknown 94x94 sets: one U+FFFD per pair, until another designation
        (b'\x1b$(ZF|K',                                   REPLACEMENT * 2),
        (b'\x1b$(GD!D!\x1b(Bok',                          REPLACEMENT * 2 + 'ok'),
        (b'\x1b$( BF|\x1b$(BF|',                          REPLACEMENT + '日'),        # DRCS set, not JIS X 0208
        # the short forms change nothing
        (b'\x1b$(BF|\x1b$AVP',                            '日' + jis(b'VP')),
        (b'\x1b$@F|',                                     'F|'),
        # 94-sets
        (b'\x1b(J\\\x1b(B\\',                             '¥\\'),
        (b'\x1b-L\x1b(J\\\xbf~',                          '¥П‾'),
        (b'\x1b(I6E`!',                                   'ｶﾅ' + REPLACEMENT + '｡'),
        (b'\x1b( Ja\\',                                   'a\\'),                       # DRCS set, not Roman
        (b'\x1b$(BF|\x1b(Ja\\',                           '日a¥'),
        # GL kept across an extended segment and a GR designation; GR across GL ones
        (b'\x1b$(BF|\x1b%/1\x80\x88utf-8\x02\xc3\xa9K\\', '日é本'),
        (b'\x1b-L\xbf\x1b$(BF|\xbf\x1b(B\xbfa',           'П日ППa'),
        # a NUL: both sets start afresh, for the rest of the run
        (b'\x1b-L\x1b$(BF|\xbf\0F|\xbf',                  '日П\0F|¿'),
        (b'\x1b(J\\\0\\\x1b(J\\',                         '¥\0\\¥'),
        # a NUL in an extended segment's data is data: GL keeps its set after it
        (b'\x1b$(BF|\x1b%/1\x80\x88utf-8\x02\0abF|',         '日\0a' + jis(b'bF') + REPLACEMENT),
        (b'\x1b%/1\x80\x89utf-16\x02A\0\x1b-L\xbf',            'AП'),
        (b'\x1b%/1\xff\xffutf-16\x02A\0B\0',                   'AB'),          # declared past the end
        # one in its name ends the segment, and both sets start afresh
        (b'\x1b$(BF|\x1b-L\x1b%/1\x80\x88ut\0f-8\x02ab\xbfF|', '日\0f-8\x02ab¿F|'),
        (b'\x1b$(BF|\x1b%/1\0\x88utf-8\x02F|',                 '日\0\x88utf-8\x02F|'),  # in its length
    ]
    for data, expected in cases:
        assert _decode_compound_text(data) == expected, (data, _decode_compound_text(data))


def test_each_value_starts_with_ascii_in_gl():
    first = _decode_compound_text(b'\x1b-L\x1b$(BF|')
    second = _decode_compound_text(b'F|\xbf')
    assert (first, second) == ('日', 'F|¿')


def separate_reference(data, gl_set, gr_encoding):
    """A run decoded part by part, for runs of many parts."""
    texts = []
    for index, part in enumerate(re.split(rb'([\x21-\x7e]+)', data)):
        if index & 1:
            texts.append(wc_mod._decode_compound_text_gl_pairs(part, gl_set))
        else:
            texts.append(wc_mod._decode_compound_text_gr(part, gr_encoding))
    return ''.join(texts)


def test_runs_of_many_parts_decode_as_part_by_part():
    """A run with many parts decodes with one decode for its GL runs, and one
    for the parts between them when GR holds a single-byte set; it gives what
    decoding part by part gives, for each GL and GR set. KS C 5601's filler
    (0xA4 0xD4) starts a make-up sequence that a NUL after it would change,
    in GR (where multi-byte sets go part by part) and in GL (where the error
    handler keeps the NULs between runs)."""
    gl_sets = ['euc_jp', 'gb2312', 'euc_kr', wc_mod._COMPOUND_TEXT_GL_UNKNOWN_94N]
    gr_sets = ['iso8859-1', 'iso8859-5', 'euc_jp', 'euc_kr', wc_mod._JISX0201_KATAKANA]
    rows = [
        b'F| K\\\xbf8l\t$N )!\xb0F K\\ \x7f;z',
        b'\xa4\xd4$!\xb0\xa1 $! $!\x1f$! $! a',
        b'$T \xa4\xd4' * 4 + b'\xa4\xd4$!\xa4\xa1',
        b' '.join([b'4A', b'$', b'\xc6\xfc', b'!!', b'~~', b'\xff', b'#0']) * 3,
    ]
    rows += [bytes([0x21 + (index * 37 + index // 5) % 0x5e, 0x20 + (index * 11) % 3,
                    0xa1 + (index * 7) % 0x5e]) * (2 + index % 5) for index in range(12)]
    for data in rows:
        parts = re.split(rb'([\x21-\x7e]+)', data)
        assert len(parts) > wc_mod._COMPOUND_TEXT_FEW_PARTS or data in rows[4:], data
        for gl_set in gl_sets:
            for gr_encoding in gr_sets:
                got = wc_mod._decode_compound_text_run(data, gl_set, gr_encoding)
                assert got == separate_reference(data, gl_set, gr_encoding), (data, gl_set, gr_encoding, got)
    # Why EUC-KR in GR goes part by part: joined, its filler decodes otherwise
    assert b'\xa4\xd4\0'.decode('euc_kr', 'replace') != b'\xa4\xd4'.decode('euc_kr', 'replace') + '\0'


def gl_title():
    """A crafted title of GL designations among GR, UTF-8 and extended
    segments, in an irregular order, with lone bytes and undefined pairs."""
    units = [data for _, data, _ in LIBX11_ENCODED] + [
        b'\x1b$(B)!F|K', b'\x1b(J\\x~', b'\x1b$(ZF|\x1b(B ', b'\x1b-L\xbf\x1b$(CGQ\xbf',
        b'\x1b(I6E', b'\x1b$(BF|\0F|', b'\x1b$(AVP\x9b1]ND',
    ]
    out = []
    for index in range(31):
        out.append(units[(index * 5 + index // 4) % len(units)])
    return b''.join(out)


def test_any_cut_of_a_gl_title_is_a_prefix():
    """At every cut position, the bounded result is the start of the full
    decoding plus at most one U+FFFD, and keeps all that the bytes before the
    cut decode to, up to an unfinished control sequence at the cut."""
    data = gl_title()
    with compound_text_limit(10 ** 7):
        full = _decode_compound_text(data)
    for limit in range(1, len(data)):
        with compound_text_limit(limit):
            cut = _decode_compound_text(data)
        with compound_text_limit(10 ** 7):
            before_cut = _decode_compound_text(data[:limit])
        kept = cut[:-1] if cut.endswith(REPLACEMENT) and not full.startswith(cut) else cut
        assert full.startswith(kept), (limit, cut[-10:])
        common = 0
        for left, right in zip(full, before_cut):
            if left != right:
                break
            common += 1
        assert common - len(kept) <= wc_mod._COMPOUND_TEXT_MAX_UNFINISHED, (limit, cut[-10:])


def test_a_designation_cut_by_the_limit():
    limit = wc_mod._COMPOUND_TEXT_MAX_BYTES
    filler = b'\x1b-L' + b'\xbf' * 17 + b'x' * (limit - 20)
    filler_text = _decode_compound_text(filler)
    cases = [
        # fragment, bytes of it before the cut, text the cut part gives
        (b'\x1b$(BF|',      1,  ''),
        (b'\x1b$(BF|',      3,  ''),
        (b'\x1b$(BF|',      5,  REPLACEMENT),     # the first byte of a pair
        (b'\x1b$(BF|',      6,  '日'),
        (b'\x1b(J\\',       2,  ''),
        (b'\x1b$(BF|K\\',   7,  '日' + REPLACEMENT),
    ]
    for fragment, kept, expected in cases:
        data = filler[:limit - kept] + fragment + b'tail'
        assert _decode_compound_text(data) == filler_text[:len(filler_text) - kept] + expected, (fragment, kept)


def cpu_seconds(data, rounds=5, repeats=2):
    best = None
    for _ in range(rounds):
        started = time.process_time()
        for _ in range(repeats):
            _decode_compound_text(data)
        spent = (time.process_time() - started) / repeats
        best = spent if best is None else min(best, spent)
    return best


def test_gl_decoding_cost_grows_linearly():
    """The worst shapes for GL decoding, with the decode limit raised so that
    quadratic work would show: 2 kB and 32 kB of each, sixteen times the
    bytes, take under twenty-four times the CPU time (linear work takes
    about sixteen). The worst measured at the real limit is the first, runs
    that mix a 94x94 set in GL with GR bytes after every designation (about
    8 ms at 4096 bytes); the second is one long run of pairs ended by space
    and GR bytes, the third the same with a multi-byte set in GR (decoded
    part by part), the fourth undefined pairs, the fifth NULs in text, in
    UTF-8 segments and in extended segments' names and data, the sixth UTF-8
    segments each ended by a NUL, never by ESC % @ (a search for ESC % @ to
    the end of the value would make it quadratic)."""
    size = 32768
    units = [b'\x1b$(BF|\xc6\xfc ', b'\x1b$)AK\\\xb0\xa1', b'\x1b$(C8l\xb0', b'\x1b-L\xbf']
    mixed = b''.join(units[(index * 5 + index // 3) % len(units)] for index in range(size // 5))
    spaced = b'\x1b$(B' + b''.join([b'F ', b'|\xa1', b'K\n', b'8l ', b'\\ '][(index * 3) % 5]
                                   for index in range(size // 2))
    multibyte = b'\x1b$)B\x1b$(B' + b''.join([b'F\xc6', b'|\xfc', b'K\xa1 ', b'\\\xb0', b'8l\xc6\xfc'][(index * 3) % 5]
                                             for index in range(size // 2))
    undefined = b'\x1b$(B' + b''.join([b')!', b'*"', b'/~', b'F|', b'(#'][(index * 2 + index // 7) % 5]
                                      for index in range(size // 2))
    nul_units = [b'\x1b$(BF|\0', b'\x1b%Ga\0', b'\x1b%/1\x80\x84u\0f\x02', b'\x1b-L\xbf\0\xbf',
                 b'\x1b%/1\x80\x89utf-16\x02A\0', b'\0\0', b'\x1b%G\xc3\0\xa9\x1b%@']
    nuls = b''.join(nul_units[(index * 3 + index // 5) % len(nul_units)] for index in range(size // 6))
    utf8_units = [b'\x1b%Ga\0', b'\x1b%G\xc3\xa9\0', b'\x1b%Gxy\0z', b'\x1b%G\0']
    utf8_nuls = b''.join(utf8_units[(index * 3 + index // 7) % len(utf8_units)] for index in range(size // 4))
    with compound_text_limit(size):
        for label, data in (('mixed', mixed), ('spaced', spaced), ('multibyte', multibyte),
                            ('undefined', undefined), ('nuls', nuls), ('utf8_nuls', utf8_nuls)):
            small, large = data[:size // 16], data[:size]
            ratio = cpu_seconds(large) / max(cpu_seconds(small), 1e-9)
            assert ratio < 24, (label, ratio)


# End of file #
