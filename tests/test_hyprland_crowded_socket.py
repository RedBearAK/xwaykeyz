#!/usr/bin/env python3
"""
tests/test_hyprland_crowded_socket.py

Hyprland's command socket has a short connection queue, which a few programs
that ask at the same moment fill:

- a queue that is full for a moment is waited out, within the query's time, and
  the query gives the window;
- a queue that stays full ends when that time is over, and then the provider
  backs off. The two places a socket can be in share the time.

A stand-in server on a socket in a temporary folder plays Hyprland. The clock is
a fake one where a test is about how long something takes.
"""
__version__ = '20261228'

import os
import sys
import time
import shutil
import socket
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from lib.crowded_socket import CrowdedServer
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import NO_CONTEXT_WAS_ERROR, Wl_Hyprland_WindowContext

SIGNATURE = 'crowded_1765600000_4242'
REPLY = b'{"class": "foot", "title": "a terminal"}'
QUEUE = 10                                              # what Hyprland asks for


class FakeClock:
    """In place of the module's 'time': only a pause makes time pass."""
    def __init__(self):
        self.now = 100.0
        self.pauses = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.pauses += 1
        assert self.pauses < 5000, 'the attempts to connect do not end'


@pytest.fixture
def log(monkeypatch):
    lines = []
    monkeypatch.setattr(wc_mod, 'error', lambda *args, **kw: lines.append(' '.join(map(str, args))))
    return lines


@pytest.fixture
def places(monkeypatch, log):
    """The two paths a command socket can have, the newer one first; no socket is there yet."""
    # Not tmp_path: a Unix socket path must stay under 108 bytes
    folder = tempfile.mkdtemp(prefix='hypr-', dir='/tmp')
    monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', SIGNATURE)
    monkeypatch.setenv('XDG_RUNTIME_DIR', folder)
    monkeypatch.setattr(Wl_Hyprland_WindowContext, '_LEGACY_SOCKET_BASE', os.path.join(folder, 'old'))
    paths = [os.path.join(folder, base, SIGNATURE, '.socket.sock') for base in ('hypr', 'old')]
    for path in paths:
        os.makedirs(os.path.dirname(path))
    try:
        yield paths
    finally:
        shutil.rmtree(folder)


@pytest.fixture
def crowded(places):
    """Makes a server with a full queue at a path."""
    servers = []
    def crowd(path):
        servers.append(CrowdedServer(path, REPLY, queue=QUEUE))
        return servers[-1]
    try:
        yield crowd
    finally:
        for server in servers:
            server.stop()


def refusing(path):
    """A socket file that nobody listens on, as a crashed Hyprland leaves it."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.bind(path)


@pytest.mark.parametrize('first_place', ['the socket', 'missing', 'refusing'])
def test_a_queue_that_is_full_for_a_moment_is_waited_out(places, crowded, log, monkeypatch, first_place):
    # Time enough for a loaded test machine
    monkeypatch.setattr(Wl_Hyprland_WindowContext, '_IPC_TIMEOUT_SECONDS', 5)
    newer, older = places
    if first_place == 'refusing':
        refusing(newer)
    crowded(newer if first_place == 'the socket' else older).drain(after=0.05)
    provider = Wl_Hyprland_WindowContext()
    assert provider.get_window_context() == {
        'wm_class': 'foot', 'wm_name': 'a terminal', 'wndw_ctxt_error': False}
    assert provider.backoff_until == 0.0 and log == []


@pytest.mark.parametrize('full, first_is_refusing', [((0,), False), ((1,), True), ((0, 1), False)])
def test_a_queue_that_stays_full_ends_in_time_and_backs_off(places, crowded, log, monkeypatch, full,
                                                            first_is_refusing):
    clock = FakeClock()
    monkeypatch.setattr(wc_mod, 'time', clock)
    if first_is_refusing:
        refusing(places[0])
    servers = [crowded(places[index]) for index in full]
    provider = Wl_Hyprland_WindowContext()
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR
    # All of the 200 ms, once, however many places there are; at most one pause more
    assert 0.2 <= clock.now - 100.0 < 0.2 + 2 * wc_mod.SOCKET_CONNECT_RETRY_SECONDS
    assert len(log) == 1 and 'no connection within 200 ms' in log[0] and repr(places[full[0]]) in log[0], log

    pauses = clock.pauses
    assert [provider.get_window_context() for _ in range(3)] == [NO_CONTEXT_WAS_ERROR] * 3
    assert clock.pauses == pauses                       # backing off: the socket is left alone
    monkeypatch.setattr(wc_mod, 'time', time)           # the real clock again, and an answer
    provider.backoff_until = 0.0
    provider._IPC_TIMEOUT_SECONDS = 5
    for server in servers:
        server.drain(after=0)
    assert provider.get_window_context()['wm_class'] == 'foot'
    assert len(log) == 1, log

# End of file #
