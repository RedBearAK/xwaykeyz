"""
tests/test_window_walk_empty_class.py

The walk up from the focused window goes past a window whose WM_CLASS gives
no pair and which has no title. A WM_CLASS that is set and not empty but
decodes to nothing (compound text of control sequences only; no toolkit
sets one) costs a decode of up to 4096 bytes, so the walk goes past at most
_MAX_EMPTY_CLASS_WINDOWS of them: at the next one it ends with no window
context, logged once per focused window. A window without the property, or
with an empty one, costs nothing and does not count; neither does a
FocusProxy window (bounded on its own) or a window with a title (where the
walk ends).

The fakes are those of test_window_walk_depth.py: no display needed.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_window_walk_depth import (WalkWindow, walk_provider, app_window, focus_proxy,
                                    COMPOUND_TEXT, NET_WM_NAME, UTF8_STRING, WM_CLASS, UNIDENTIFIED)
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import Xorg_WindowContext


LOG = []
_saved = None
DECODES = []


def setup_function(function=None):
    """Collect error lines in LOG and compound text decoder calls in DECODES."""
    global _saved
    _saved = (wc_mod.error, wc_mod._decode_compound_text_limited)
    LOG.clear()
    DECODES.clear()
    wc_mod.error = lambda *args, **kw: LOG.append(' '.join(str(a) for a in args))

    def counted(data, cut=False):
        DECODES.append(len(data))
        return _saved[1](data, cut)
    wc_mod._decode_compound_text_limited = counted


def teardown_function(function=None):
    wc_mod.error, wc_mod._decode_compound_text_limited = _saved


# WM_CLASS values of compound text that decode to nothing, in irregular shapes
EMPTY_CLASSES = [
    b'\x1b$(B\x1b-L\x9b1]',
    b'\x1b(J' * 5 + b'\x9b]',
    b'\x1b-A',
    b'\x9b2]\x1b$)C\x1b(B\x1b$(A' * 40,
]


def empty_class_window(parent, index):
    return WalkWindow([(WM_CLASS, COMPOUND_TEXT, EMPTY_CLASSES[(index * 3 + index // 2) % len(EMPTY_CLASSES)])],
                      parent=parent)


def chain(top, kinds):
    """Windows under `top`, the last kind the focused window: 'empty' (class
    decodes to nothing), 'none' (no property), 'blank' (an empty property),
    'proxy' (FocusProxy). Returns the focused window."""
    window = top
    for index, kind in enumerate(kinds):
        if kind == 'empty':
            window = empty_class_window(window, index)
        elif kind == 'none':
            window = WalkWindow([], parent=window)
        elif kind == 'blank':
            window = WalkWindow([(WM_CLASS, COMPOUND_TEXT, b'')], parent=window)
        else:
            window = focus_proxy(window)
    return window


def test_class_that_decodes_to_nothing_is_what_it_was():
    """The decoder gives '' for each shape: these are the windows counted."""
    assert all(wc_mod._decode_compound_text(value) == '' for value in EMPTY_CLASSES)


def test_up_to_the_bound_the_application_window_is_found():
    """0, 1 and 2 such windows, among windows without a class property, with
    an empty one and FocusProxy windows, give the application window as
    before; each costs one decode."""
    assert Xorg_WindowContext._MAX_EMPTY_CLASS_WINDOWS == 2
    rows = [
        [],
        ['none', 'blank', 'none'],
        ['empty'],
        ['none', 'empty', 'blank', 'none'],
        ['empty', 'proxy', 'empty'],
        ['none', 'empty', 'none', 'none', 'blank', 'empty', 'none'],
        ['proxy', 'empty', 'none', 'empty', 'proxy'],
    ]
    for kinds in rows:
        DECODES.clear()
        app = app_window('found', b'found\0Found\0')
        ctx = walk_provider(chain(app, kinds)).get_window_context()
        assert ctx == {'wm_class': 'Found', 'wm_name': 'found', 'wndw_ctxt_error': False}, (kinds, ctx)
        assert len(DECODES) == kinds.count('empty'), (kinds, DECODES)
    assert LOG == [], LOG


def test_past_the_bound_no_window_is_identified():
    """3 and 16 such windows, also mixed with the others: no window context
    at the third, after three decodes, logged once over several queries; the
    windows above it are not read."""
    rows = [
        ['empty', 'empty', 'empty'],
        ['none', 'empty', 'blank', 'empty', 'proxy', 'empty', 'none'],
        ['empty'] * 16,
        ['empty', 'none'] * 7 + ['blank', 'empty'],
    ]
    for kinds in rows:
        LOG.clear()
        DECODES.clear()
        app = app_window('past', b'past\0Past\0')
        focused = chain(app, kinds)
        provider = walk_provider(focused)
        results = [provider.get_window_context() for _ in range(3)]
        assert results == [UNIDENTIFIED] * 3, (kinds, results)
        assert len(DECODES) == 3 * 3, (kinds, DECODES)
        assert len(LOG) == 1, (kinds, LOG)
        assert 'More than 2 windows whose class decodes to nothing from the focused window up' in LOG[0], LOG
        assert f'{focused.id:#x}' in LOG[0], LOG
        assert app.reads == [], (kinds, app.reads)


def test_a_title_ends_the_walk_before_the_count():
    """A third such window that has a title is the window found, as before."""
    app = app_window('above', b'above\0Above\0')
    titled = WalkWindow([(WM_CLASS, COMPOUND_TEXT, EMPTY_CLASSES[1]),
                         (NET_WM_NAME, UTF8_STRING, b'titled')], parent=app)
    focused = chain(titled, ['empty', 'none', 'empty'])
    ctx = walk_provider(focused).get_window_context()
    assert ctx == {'wm_class': '', 'wm_name': 'titled', 'wndw_ctxt_error': False}, ctx
    assert len(DECODES) == 3 and LOG == [], (DECODES, LOG)


def test_windows_without_a_class_do_not_count():
    """Fifteen windows without a class property or with an empty one, under
    the 16-step walk bound, and two that decode to nothing: found."""
    app = app_window('many', b'many\0Many\0')
    kinds = (['none', 'blank', 'none'] * 5)[:14] + ['empty', 'empty']
    ctx = walk_provider(chain(app, kinds)).get_window_context()
    assert ctx['wm_class'] == 'Many', ctx
    assert len(DECODES) == 2 and LOG == [], (DECODES, LOG)


# End of file #
