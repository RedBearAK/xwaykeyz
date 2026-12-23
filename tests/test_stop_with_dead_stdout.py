#!/usr/bin/env python3
"""
tests/test_stop_with_dead_stdout.py

A stop signal must end the keymapper whatever state its stdout and stderr are in, and logging to a
dead stdout must not raise into the caller. A desktop session's log pipe loses its reader at logout;
before the fix the SIGTERM handler's message raised BrokenPipeError, asyncio swallowed it as
"Exception in callback", and the keymapper kept running, through every later signal as well.

The real entry needs /dev/uinput and input devices, so a child Python sets up what main_loop() does
around the handlers instead: an output on a stub uinput device, the event loop with sig_term and
sig_int registered as main_loop() registers them, some log lines, and a shutdown() plus a log line in
a finally block after run_forever(). Its stdout and stderr are pipes; the cases close their read ends
at different times. Each case asserts the child ends within a few seconds with status 0 (a failed
flush at interpreter exit would give 120).

- Reader gone before any output; then a burst of log lines like key handling, which must not raise,
  must retire stdout and must stop calling print() after the first failure.
- Reader gone after the child wrote past 8 KB (part of it still in Python's buffer).
- stderr dead as well, with a half-written line waiting in its buffer.
- Healthy streams, for SIGTERM and SIGINT: the same message and status 0.
- A healthy pipe and arguments whose __str__ raises ValueError or OSError: the error reaches the
  caller, the other lines arrive, and stdout stays in use.
- In process: a replaced stdout that fails is skipped, its descriptor left alone.

Runnable standalone and collectable by pytest (plain asserts).
"""
__version__ = '20261223'

import os
import sys
import time
import signal
import select
import subprocess

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), 'src')
sys.path.insert(0, SRC_DIR)

from xwaykeyz.lib import logger  # noqa: E402

READY_TIMEOUT_S = 20    # imports in a loaded machine's child
EXIT_TIMEOUT_S = 5

CHILD_TEMPLATE = '''
import os, sys, signal
sys.dont_write_bytecode = True
sys.path[:0] = [{src!r}, {tests!r}]
from lib.uinput_stub import UInputStub
from xwaykeyz import output
from xwaykeyz import input as keymapper_input
from xwaykeyz.lib import logger
from xwaykeyz.lib.asyncio_utils import get_or_create_event_loop

logger.harden_stdio()
output.setup_uinput(UInputStub())
REPORT_FD = {report_fd}

print_calls = [0]
real_print = print
def counting_print(*args, **kwargs):
    print_calls[0] += 1
    return real_print(*args, **kwargs)
logger.print = counting_print

KEY_NAMES = ("LEFT_META", "C", "TAB", "SPACE", "Q", "LEFT_SHIFT", "F12")

def key_burst(count, start):
    for index in range(start, start + count):
        name = KEY_NAMES[(index * 3) % len(KEY_NAMES)]
        logger.info(f"(+K) {{name}} pressed, window 'Some Editor {{index % 11}}'" + "." * (index % 17))
        if index % 97 == 41:
            logger.warn("one longer line, " + "w" * 300)

loop = get_or_create_event_loop()
loop.add_signal_handler(signal.SIGINT, keymapper_input.sig_int)
loop.add_signal_handler(signal.SIGTERM, keymapper_input.sig_term)
logger.info("WATCH: Watching for new devices to hot-plug.")
logger.info("Ready to process input.")

report = ""
{case_code}
os.write(REPORT_FD, ("ready " + report + "\\n").encode())
try:
    loop.run_forever()
finally:
    keymapper_input.shutdown()
    logger.info("Ungrabbing: 'a test keyboard' (at exit)", ctx="-K")
'''

KEY_BURST_CODE = '''
key_burst(400, 0)
calls_at_retirement = print_calls[0]
key_burst(250, 400)
fd_target = os.readlink("/proc/self/fd/1")
report = f"dead={{','.join(sorted(logger.DEAD_STREAMS))}} more_prints={{print_calls[0] - calls_at_retirement}} fd1={{fd_target}}"
'''

PREFILL_CODE = '''
key_burst(300, 5)
report = f"dead={{','.join(sorted(logger.DEAD_STREAMS))}}"
'''

STDERR_TOO_CODE = '''
try:
    sys.stderr.write("(EE) a half-written line without its newline")
except OSError:
    pass
key_burst(200, 13)
report = f"dead={{','.join(sorted(logger.DEAD_STREAMS))}}"
'''

FORMAT_ERROR_CODE = '''
class BadWindow:
    def __init__(self, error):
        self.error = error
    def __str__(self):
        raise self.error("this window cannot be described")
raised = []
logger.info("first line, before the bad values")
for error_class in (ValueError, OSError):
    try:
        logger.info("window:", BadWindow(error_class))
    except error_class:
        raised.append(error_class.__name__)
    logger.warn(f"line after the {{error_class.__name__}} value", 7)
logger.error("last line", None)
report = f"dead={{','.join(sorted(logger.DEAD_STREAMS))}} raised={{','.join(raised)}}"
'''


def _child_source(report_fd, case_code):
    return CHILD_TEMPLATE.format(src=SRC_DIR, tests=TESTS_DIR, report_fd=report_fd,
                                 case_code=case_code.format())


def _dead_pipe():
    """A pipe whose read end is already closed: the write end for the child's stream."""
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    return write_fd


def _read_report(report_fd, child):
    deadline = time.monotonic() + READY_TIMEOUT_S
    data = b''
    while not data.endswith(b'\n'):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f'no report from the child within {READY_TIMEOUT_S} s')
        readable, _, _ = select.select([report_fd], [], [], remaining)
        if not readable:
            continue
        chunk = os.read(report_fd, 4096)
        if not chunk:
            raise AssertionError(f'the child closed its report pipe early, status {child.poll()}')
        data += chunk
    return data.decode()


def _start_child(case_code, stdout, stderr):
    report_read, report_write = os.pipe()
    try:
        child = subprocess.Popen([sys.executable, '-I', '-c', _child_source(report_write, case_code)],
                                 stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                 pass_fds=(report_write,), cwd='/')
    finally:
        os.close(report_write)
    return child, report_read


def _stop_and_wait(child, sig=signal.SIGTERM):
    child.send_signal(sig)
    try:
        return child.wait(timeout=EXIT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=EXIT_TIMEOUT_S)
        raise AssertionError(f'the child was still running {EXIT_TIMEOUT_S} s after the signal')


def _run_case(case_code, stdout_fd, stderr_fd, before_signal=None):
    child, report_read = _start_child(case_code, stdout_fd, stderr_fd)
    for fd in (stdout_fd, stderr_fd):
        if isinstance(fd, int) and fd >= 0:
            os.close(fd)
    try:
        report = _read_report(report_read, child)
        if before_signal:
            before_signal()
        status = _stop_and_wait(child)
    finally:
        os.close(report_read)
        if child.poll() is None:
            child.kill()
            child.wait(timeout=EXIT_TIMEOUT_S)
    return report, status


def test_reader_gone_before_any_output():
    report, status = _run_case(KEY_BURST_CODE, _dead_pipe(), subprocess.DEVNULL)
    assert status == 0, f'exit status {status}, report {report!r}'
    assert 'dead=stdout ' in report, report
    assert 'more_prints=0 ' in report, f'the logger kept writing to a dead stdout: {report!r}'
    assert 'fd1=/dev/null' in report, report


def test_reader_gone_with_full_buffer():
    stdout_read, stdout_write = os.pipe()
    stderr_read, stderr_write = os.pipe()
    closed = []

    def reader_goes():
        os.close(stdout_read)
        closed.append(True)

    try:
        report, status = _run_case(PREFILL_CODE, stdout_write, stderr_write, reader_goes)
        stderr_text = os.read(stderr_read, 65536).decode(errors='replace')
    finally:
        if not closed:
            os.close(stdout_read)
        os.close(stderr_read)
    assert report == 'ready dead=\n', f'stdout was not healthy while the child filled it: {report!r}'
    assert status == 0, f'exit status {status}, stderr {stderr_text!r}'
    for word in ('Traceback', 'Exception', 'BrokenPipe'):
        assert word not in stderr_text, f'{word!r} on stderr: {stderr_text!r}'


def test_stderr_dead_too():
    report, status = _run_case(STDERR_TOO_CODE, _dead_pipe(), _dead_pipe())
    assert 'dead=stdout' in report, report
    assert status == 0, f'exit status {status}, report {report!r}'


def _healthy(sig, message):
    child, report_read = _start_child(PREFILL_CODE, subprocess.PIPE, subprocess.PIPE)
    try:
        report = _read_report(report_read, child)
        child.send_signal(sig)
        try:
            stdout, stderr = child.communicate(timeout=EXIT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=EXIT_TIMEOUT_S)
            raise AssertionError(f'the child was still running {EXIT_TIMEOUT_S} s after the signal')
    finally:
        os.close(report_read)
    assert report == 'ready dead=\n', report
    assert child.returncode == 0, f'exit status {child.returncode}, stderr {stderr!r}'
    lines = stdout.decode().splitlines()
    assert message in lines, f'{message!r} missing from stdout'
    assert lines.index(message) < lines.index("(-K) Ungrabbing: 'a test keyboard' (at exit)")
    assert "(--) Ready to process input." in lines
    assert stderr == b'', stderr


def test_healthy_streams_sigterm():
    _healthy(signal.SIGTERM, 'signal TERM received')


def test_healthy_streams_sigint():
    _healthy(signal.SIGINT, 'signal INT received')


def test_format_error_reaches_caller_and_keeps_stdout():
    child, report_read = _start_child(FORMAT_ERROR_CODE, subprocess.PIPE, subprocess.PIPE)
    try:
        report = _read_report(report_read, child)
        child.send_signal(signal.SIGTERM)
        try:
            stdout, stderr = child.communicate(timeout=EXIT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=EXIT_TIMEOUT_S)
            raise AssertionError(f'the child was still running {EXIT_TIMEOUT_S} s after the signal')
    finally:
        os.close(report_read)
    assert report == 'ready dead= raised=ValueError,OSError\n', \
        f'a value that failed to format was taken for a dead stdout, or did not raise: {report!r}'
    assert child.returncode == 0, f'exit status {child.returncode}, stderr {stderr!r}'
    lines = stdout.decode().splitlines()
    for line in ('(--) first line, before the bad values', '(WW) line after the ValueError value 7',
                 '(WW) line after the OSError value 7', '(EE) last line None', 'signal TERM received'):
        assert line in lines, f'{line!r} missing from stdout: {lines!r}'
    assert not any('window:' in line for line in lines), lines
    assert stderr == b'', stderr


class _FailingStream:
    def __init__(self):
        self.writes = 0

    def write(self, text):
        self.writes += 1
        raise BrokenPipeError(32, 'Broken pipe')

    def flush(self):
        raise BrokenPipeError(32, 'Broken pipe')

    def fileno(self):
        raise AssertionError('a replaced stream must not have its descriptor redirected')


def test_replaced_stream_is_skipped():
    saved_stdout, saved_dead = sys.stdout, set(logger.DEAD_STREAMS)
    failing = _FailingStream()
    try:
        logger.DEAD_STREAMS.clear()
        sys.stdout = failing
        logger.info('first line')
        writes_after_first = failing.writes
        logger.warn('second line')
        logger.safe_print('third line', flush=True)
        sys.stdout = saved_stdout
        assert logger.DEAD_STREAMS == {'stdout'}
        assert writes_after_first >= 1
        assert failing.writes == writes_after_first, 'the logger kept writing to a dead stream'
    finally:
        sys.stdout = saved_stdout
        logger.DEAD_STREAMS.clear()
        logger.DEAD_STREAMS.update(saved_dead)


if __name__ == '__main__':
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith('test_') and callable(func):
            try:
                func()
                print(f'PASS {name}')
            except AssertionError as exc:
                failures += 1
                print(f'FAIL {name}: {exc}')
    sys.exit(1 if failures else 0)


# End of file #
