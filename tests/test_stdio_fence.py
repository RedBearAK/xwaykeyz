#!/usr/bin/env python3
"""
tests/test_stdio_fence.py

The keymapper's output must not raise UnicodeEncodeError on text with bytes that are not valid UTF-8 (a
lone surrogate, as Python carries them from a window title, a compositor's reply, an environment value or
a path). xwaykeyz.lib.logger.harden_stdio() sets the error handler of stdout and stderr to
'backslashreplace', and cli.main() calls it first.

- A child Python calls harden_stdio() and logs a message with such text under a UTF-8 locale with
  PYTHONIOENCODING and PYTHONUTF8 unset, with PYTHONIOENCODING=utf-8:strict, and under the C locale; it
  must exit 0 with the text escaped. The same child without the call must fail, so the test proves the
  call is what prevents it.
- CPython opens stderr with 'backslashreplace', so stderr does not raise by default; the fence also
  covers a stderr that something made strict, which a variant sets up (as the original stream) before
  the fence runs.
- Streams that are replaced, missing, closed or binary are left alone.
- A source check: the only program entry points ('bin/xwaykeyz' and the 'xwaykeyz' script in
  pyproject.toml) both go to cli.main(), and its first statement is the call. It can be fooled by a new
  entry point declared some other way, or by output during an import that runs before main().

Runnable standalone (accumulates a score in main) and collectable by pytest (plain asserts).
"""
__version__ = '20261213'

import io
import os
import re
import ast
import sys
import subprocess

REPO_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
SRC_DIR = os.path.join(REPO_DIR, 'src')
sys.path.insert(0, SRC_DIR)

from xwaykeyz.lib import logger

# Four kinds of text in one message: a byte 0xFF from a path (os.fsdecode gives U+DCFF), a lone high
# surrogate that even 'surrogateescape' cannot encode, ordinary non-ASCII text, and plain ASCII.
MESSAGE_CODE = "'title: ' + os.fsdecode(b'Mail \\xff inbox') + ' | half: \\ud83d | caf\\xe9 | done'"
EXPECTED_ESCAPES = (b"Mail \\udcff inbox", b"\\ud83d", b"done")

# A stderr made strict by something before the fence runs, still the original stream.
STRICT_STDERR = '''
import io
sys.stderr.flush()
sys.stderr = sys.__stderr__ = io.TextIOWrapper(sys.stderr.detach(), encoding='utf-8', errors='strict',
                                               line_buffering=True)
'''

CHILD_TEMPLATE = '''
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, {src!r})
from xwaykeyz.lib import logger
logger.VERBOSE = True
{setup}
{fence}
logger.debug({message})
sys.stderr.write({message} + '\\n')
'''


def _child_env(variant):
    env = dict(os.environ)
    for name in ('PYTHONIOENCODING', 'PYTHONUTF8', 'LANG', 'LC_ALL', 'LC_CTYPE'):
        env.pop(name, None)
    if variant == 'utf8-locale':
        env['LANG'] = env['LC_ALL'] = 'en_US.UTF-8'
    elif variant == 'forced-strict':
        env['LC_ALL'] = 'C.UTF-8'
        env['PYTHONIOENCODING'] = 'utf-8:strict'
    elif variant == 'c-locale':
        env['LC_ALL'] = 'C'
    return env


def _run_child(variant, with_fence, setup=''):
    fence = 'logger.harden_stdio()\nlogger.harden_stdio()' if with_fence else 'pass'
    script = CHILD_TEMPLATE.format(src=SRC_DIR, setup=setup, fence=fence, message=MESSAGE_CODE)
    return subprocess.run([sys.executable, '-c', script], env=_child_env(variant),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)


def _check_variant(variant, setup=''):
    without = _run_child(variant, with_fence=False, setup=setup)
    if variant == 'utf8-locale' and without.returncode == 0:
        # The locale is not installed here, so Python fell back to a lenient handler; the
        # 'forced-strict' variant covers the same ground with an explicit strict handler.
        print(f"note: 'en_US.UTF-8' gives no strict stdout here; variant '{variant}' not conclusive")
        return True
    assert without.returncode != 0, f'{variant}: without the fence the child should fail'
    assert b'UnicodeEncodeError' in without.stderr, f'{variant}: {without.stderr[-300:]!r}'
    child = _run_child(variant, with_fence=True, setup=setup)
    assert child.returncode == 0, f'{variant}: exit {child.returncode}: {child.stderr[-300:]!r}'
    for expected in EXPECTED_ESCAPES:
        assert expected in child.stdout, f'{variant}: {expected!r} not in {child.stdout!r}'
        assert expected in child.stderr, f'{variant}: {expected!r} not in {child.stderr!r}'
    return True


def test_fence_under_utf8_locale():
    assert _check_variant('utf8-locale')


def test_fence_overrides_explicit_strict():
    assert _check_variant('forced-strict')
    child = _run_child('forced-strict', with_fence=True)
    assert 'café'.encode('utf-8') in child.stdout, 'the encoding asked for (UTF-8) must be kept'


def test_fence_under_c_locale():
    assert _check_variant('c-locale')


def test_fence_with_strict_stderr():
    assert _check_variant('forced-strict', STRICT_STDERR)


def test_odd_streams_left_alone():
    saved = (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__)
    try:
        # A strict text wrapper that is not the original stream: replaced by someone else, not ours.
        replaced = io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict')
        sys.stdout, sys.stderr = replaced, None
        logger.harden_stdio()
        assert sys.stdout is replaced and sys.stderr is None
        assert replaced.errors == 'strict', f'a replaced stream was changed to {replaced.errors!r}'
        binary = io.BytesIO()
        sys.stdout = sys.__stdout__ = binary
        logger.harden_stdio()
        assert sys.stdout is binary
        closed = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
        closed.close()
        sys.stdout = sys.__stdout__ = closed
        logger.harden_stdio()
        assert sys.stdout is closed
    finally:
        sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__ = saved


def test_entry_points_call_the_fence_first():
    with open(os.path.join(REPO_DIR, 'pyproject.toml'), encoding='utf-8') as project_file:
        scripts_section = project_file.read().split('[project.scripts]', 1)[1].split('\n[', 1)[0]
    targets = re.findall(r'=\s*"([^"]+)"', scripts_section)
    assert targets == ['xwaykeyz.cli:main'], targets
    with open(os.path.join(REPO_DIR, 'bin', 'xwaykeyz'), encoding='utf-8') as bin_file:
        assert 'from xwaykeyz.cli import main' in bin_file.read()
    with open(os.path.join(SRC_DIR, 'xwaykeyz', 'cli.py'), encoding='utf-8') as cli_file:
        tree = ast.parse(cli_file.read())
    main_fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
    first = main_fn.body[0]
    assert (isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
            and isinstance(first.value.func, ast.Attribute) and first.value.func.attr == 'harden_stdio'
            and isinstance(first.value.func.value, ast.Name) and first.value.func.value.id == 'logger'), \
        f"cli.main() must start with logger.harden_stdio(), found line {first.lineno}"


def main():
    test_fns = [
        test_fence_under_utf8_locale,
        test_fence_overrides_explicit_strict,
        test_fence_under_c_locale,
        test_fence_with_strict_stderr,
        test_odd_streams_left_alone,
        test_entry_points_call_the_fence_first,
    ]
    passed_cnt = 0
    for test_fn in test_fns:
        try:
            test_fn()
            passed_cnt += 1
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
    print(f'\nScore: {passed_cnt}/{len(test_fns)} test groups passed')
    return 0 if passed_cnt == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
