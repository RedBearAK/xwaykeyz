#!/usr/bin/env python3
"""
tests/test_sway_window_context.py

The sway provider asks sway's IPC socket for the window tree itself, with a new
connection per query, and takes the focused window from it:

- a native window by its 'app_id', an XWayland window by the class in its
  'window_properties', wherever it is in the tree (tiled, tabbed, floating);
- no focused node, and the focus on a node that is not a window (an empty
  workspace, a container), are 'no focused window', which is not an error;
- a reply that is cut off, too long, of another type, or not a JSON object is
  the error context, never a guess, and so is a socket that is missing,
  refuses or does not answer. Problems are logged when they change, and a sway
  that does not answer costs one timeout per back-off period;
- the time limit holds for the whole query, also when the reply trickles in. A
  connection queue that is full for a moment is waited out within it.

A stand-in server on a socket in a temporary folder plays sway: no compositor
is needed, and the 'SWAYSOCK' of the machine running the tests is not used.
"""
__version__ = '20261228'

import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from lib.crowded_socket import CrowdedServer
from xwaykeyz.lib import window_context as wc_mod
from xwaykeyz.lib.window_context import NO_CONTEXT_WAS_ERROR, Wl_sway_WindowContext

GET_TREE = 4
GET_TREE_REQUEST = b'i3-ipc' + struct.pack('=II', 0, GET_TREE)
NO_WINDOW = {'wm_class': 'sway-no-focused-window', 'wm_name': 'sway-no-focused-window',
                'wndw_ctxt_error': False}


def message(payload, message_type=GET_TREE, magic=b'i3-ipc', length=None):
    """A sway IPC message; 'length' announces another size than the payload has."""
    if not isinstance(payload, bytes):
        payload = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    return magic + struct.pack('=II', len(payload) if length is None else length, message_type) + payload


def native(app_id, name, **more):
    return dict({'type': 'con', 'name': name, 'app_id': app_id, 'focused': False,
                    'nodes': [], 'floating_nodes': []}, **more)


def xwayland(wm_class, name, **more):
    """sway leaves out what the X11 client did not set, and gives no 'app_id' (null)."""
    properties = {'class': wm_class, 'instance': 'probe'} if wm_class else {'instance': 'probe'}
    return native(None, name, window_properties=properties, **more)


def tree(*tiled, floating=(), workspace_focused=False):
    """Two outputs; the windows are on the second workspace of the second one, the tiled ones
    from the second on inside a tabbed container."""
    inner = {'type': 'con', 'name': None, 'layout': 'tabbed', 'focused': False,
                'nodes': list(tiled[1:]), 'floating_nodes': []}
    workspaces = [
        {'type': 'workspace', 'name': '7', 'focused': False, 'nodes': [native('other-app', 'other')],
            'floating_nodes': []},
        {'type': 'workspace', 'name': '3', 'focused': workspace_focused,
            'nodes': list(tiled[:1]) + [inner], 'floating_nodes': list(floating)},
    ]
    return {'type': 'root', 'name': 'root', 'focused': False, 'floating_nodes': [], 'nodes': [
        {'type': 'output', 'name': '__i3', 'focused': False, 'nodes': [], 'floating_nodes': []},
        {'type': 'output', 'name': 'DP-1', 'focused': False, 'nodes': workspaces, 'floating_nodes': []}]}


class StandInSway:
    """Answers each connection with the next of its replies (the last one again after that).
    A reply of None keeps the connection open without an answer; a function gets the connection."""
    def __init__(self, path):
        self.path = path
        self.replies = []
        self.requests = []
        self.held = []
        self.running = True
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(16)
        self.server.settimeout(0.05)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while self.running:
            try:
                conn, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            conn.settimeout(2)
            self.requests.append(conn.recv(64))
            reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            if reply is None:
                self.held.append(conn)
                continue
            try:
                reply(conn) if callable(reply) else conn.sendall(reply)
            except OSError:
                pass            # the provider stopped reading a reply it cannot use
            conn.close()

    def stop(self):
        self.running = False
        self.thread.join(5)
        for conn in self.held:
            conn.close()
        self.server.close()


@pytest.fixture
def log(monkeypatch):
    lines = {'error': [], 'info': []}
    for kind, kept in lines.items():
        monkeypatch.setattr(wc_mod, kind, lambda *args, kept=kept, **kw: kept.append(' '.join(map(str, args))))
    return lines


@pytest.fixture
def sway(monkeypatch, log):
    # Not tmp_path: a Unix socket path must stay under 108 bytes
    folder = tempfile.mkdtemp(prefix='sway-', dir='/tmp')
    server = StandInSway(os.path.join(folder, 'ipc.sock'))
    monkeypatch.setenv('SWAYSOCK', server.path)
    monkeypatch.delenv('I3SOCK', raising=False)
    # Time enough for a loaded test machine; the timeout test sets its own
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_TIMEOUT_SECONDS', 5)
    try:
        yield server
    finally:
        server.stop()
        shutil.rmtree(folder)


@pytest.mark.parametrize('windows, floating, wm_class, wm_name', [
    ([native('foot', 'a terminal', focused=True)], [], 'foot', 'a terminal'),
    ([native('foot', 'a'), native('org.gnome.TextEditor', 'b'), xwayland('XTerm', 'Größe 日本', focused=True)],
        [], 'XTerm', 'Größe 日本'),
    ([native('foot', 'a')], [native('calc', 'c'), xwayland('jetbrains-idea', 'splash', focused=True)],
        'jetbrains-idea', 'splash'),
    ([xwayland(None, 'no class set', focused=True)], [], 'sway-ctx-error', 'no class set'),
    ([native('foot', None, focused=True)], [], 'foot', 'sway-ctx-error'),
    ([native(None, 'odd', focused=True, window_properties=['class', 'XTerm'])], [], 'sway-ctx-error', 'odd'),
    ([None, 7, 'text', ['foot'], native('foot', 'among oddities', focused=True, nodes=None)], [None, 'text'],
        'foot', 'among oddities'),
])
def test_the_focused_window_is_found_wherever_it_is(sway, log, windows, floating, wm_class, wm_name):
    sway.replies = [message(tree(*windows, floating=floating))]
    context = Wl_sway_WindowContext().get_window_context()
    assert context == {'wm_class': wm_class, 'wm_name': wm_name, 'wndw_ctxt_error': False}
    assert sway.requests == [GET_TREE_REQUEST]
    assert log['error'] == []


@pytest.mark.parametrize('reply', [
    tree(native('foot', 'a terminal')),                                 # a launcher or a lock screen
    tree(native('foot', 'a terminal'), workspace_focused=True),         # a workspace
    tree(native('foot', 'a'), {'type': 'con', 'name': None, 'focused': True, 'floating_nodes': [],
                                'nodes': [native('calc', 'c')]}),       # a container of windows
    {},
])
def test_no_focused_window_is_not_an_error(sway, log, reply):
    sway.replies = [message(reply)]
    assert Wl_sway_WindowContext().get_window_context() == NO_WINDOW
    assert log['error'] == []


def test_each_query_sees_the_window_as_it_is_then(sway, log):
    """A class or title that changes while the window keeps the focus, and invalid UTF-8 in
    one of the titles, which must not stick."""
    broken = message(tree(native('foot', 'BROKEN', focused=True))).replace(b'BROKEN', b'bro\xffen')
    sway.replies = [message(tree(xwayland('Loading', 'x', focused=True))),
                    message(tree(xwayland('Editor', 'x', focused=True))), broken,
                    message(tree(xwayland('Editor', 'file.py', focused=True)))]
    provider = Wl_sway_WindowContext()
    answers = [provider.get_window_context() for _ in range(4)]
    assert [(answer['wm_class'], answer['wm_name']) for answer in answers] == [
        ('Loading', 'x'), ('Editor', 'x'), ('foot', 'bro\ufffden'), ('Editor', 'file.py')]
    assert log['error'] == []


@pytest.mark.parametrize('reply, said', [
    (b'', 'closed the connection'),
    (message(tree())[:9], 'closed the connection'),
    (message(tree(native('foot', 'a', focused=True)))[:-5], 'closed the connection'),
    (message(tree(), message_type=1), 'not the start of a window tree'),
    (message(tree(), magic=b'i4-ipc'), 'not the start of a window tree'),
    (message(b''), 'not a usable JSON object'),
    (message(['not', 'an', 'object']), 'not a usable JSON object'),
    (message(b'{"nodes": [' + b'[' * 100000 + b']' * 100000 + b']}'), 'not a usable JSON object'),
])
def test_an_unusable_reply_is_the_error_context(sway, log, reply, said):
    sway.replies = [reply]
    provider = Wl_sway_WindowContext()
    assert [provider.get_window_context() for _ in range(3)] == [NO_CONTEXT_WAS_ERROR] * 3
    assert len(log['error']) == 1 and said in log['error'][0], log


def test_the_size_limit(sway, log, monkeypatch):
    payload = json.dumps(tree(native('foot', 'a terminal', focused=True))).encode()
    monkeypatch.setattr(Wl_sway_WindowContext, '_MAX_IPC_PAYLOAD_BYTES', len(payload))
    sway.replies = [message(payload), message(payload + b' ')]
    provider = Wl_sway_WindowContext()
    assert provider.get_window_context()['wm_class'] == 'foot'
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR
    assert len(log['error']) == 1 and f'more than the limit of {len(payload)} bytes' in log['error'][0], log


def test_a_sway_that_does_not_answer_costs_one_timeout_per_back_off(sway, log, monkeypatch):
    sway.replies = [None, message(tree(native('foot', 'a terminal', focused=True)))]
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_BACKOFF_SECONDS', 600)
    provider = Wl_sway_WindowContext()
    assert [provider.get_window_context() for _ in range(50)] == [NO_CONTEXT_WAS_ERROR] * 50
    provider._IPC_TIMEOUT_SECONDS = 5
    provider.backoff_until = 0.0                        # the back-off is over
    assert provider.get_window_context()['wm_class'] == 'foot'
    # Counted now: the server takes connections in their order, so it has seen every earlier
    # one. The first query and this one; the 49 between them left the socket alone.
    assert len(sway.requests) == 2
    assert len(log['error']) == 1 and 'not answering' in log['error'][0], log
    assert len(log['info']) == 1 and 'works again' in log['info'][0], log


@pytest.fixture
def crowded(sway, monkeypatch):
    server = CrowdedServer(sway.path + '.crowded', message(tree(native('foot', 'a terminal', focused=True))))
    monkeypatch.setenv('SWAYSOCK', sway.path + '.crowded')
    try:
        yield server
    finally:
        server.stop()


def test_a_queue_that_is_full_for_a_moment_is_waited_out(crowded, log):
    crowded.drain(after=0.05)
    provider = Wl_sway_WindowContext()
    assert provider.get_window_context()['wm_class'] == 'foot'
    assert provider.backoff_until == 0.0 and log['error'] == []


def test_a_queue_that_stays_full_ends_in_time_and_backs_off(crowded, log, monkeypatch):
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_TIMEOUT_SECONDS', 0.2)
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_BACKOFF_SECONDS', 600)
    provider = Wl_sway_WindowContext()
    start = time.monotonic()
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR
    assert 0.2 <= time.monotonic() - start < 5          # all of the time, and not much more
    crowded.drain(after=0)
    provider._IPC_TIMEOUT_SECONDS = 5
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR    # still backing off
    provider.backoff_until = 0.0
    assert provider.get_window_context()['wm_class'] == 'foot'
    assert len(log['error']) == 1 and 'not answering' in log['error'][0], log


def test_the_time_limit_is_for_the_whole_reply(sway, log, monkeypatch):
    """Each piece comes well within the limit, all of them together do not."""
    def trickle(conn):
        reply = message(tree(native('foot', 'a terminal', focused=True)))
        size = len(reply) // 30 + 1
        for start in range(0, len(reply), size):
            conn.sendall(reply[start:start + size])
            time.sleep(0.05)
    sway.replies = [trickle]
    monkeypatch.setattr(Wl_sway_WindowContext, '_IPC_TIMEOUT_SECONDS', 0.4)
    provider = Wl_sway_WindowContext()
    limits = []
    set_remaining_timeout = provider._set_remaining_timeout
    def noted(sock):
        set_remaining_timeout(sock)
        limits.append(sock.gettimeout())
    provider._set_remaining_timeout = noted
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR
    # A piece that never comes must not get the full time again
    assert len(limits) > 2 and limits == sorted(set(limits), reverse=True), limits
    assert len(log['error']) == 1 and 'no whole reply within 400 ms' in log['error'][0], log


def test_a_missing_socket_is_found_once_it_appears(sway, log, monkeypatch):
    """The keymapper starts before sway's socket is there; a refused connection backs off."""
    sway.replies = [message(tree(native('foot', 'a terminal', focused=True)))]
    provider = Wl_sway_WindowContext()
    monkeypatch.setenv('SWAYSOCK', sway.path + '.later')
    assert [provider.get_window_context() for _ in range(3)] == [NO_CONTEXT_WAS_ERROR] * 3
    os.link(sway.path, sway.path + '.later')
    assert provider.get_window_context()['wm_class'] == 'foot'
    assert len(log['error']) == 1 and "'No such file or directory'" in log['error'][0], log
    assert 'restart the keymapper' in log['error'][0], log

    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(sway.path + '.dead')
    dead.close()                                        # the file stays, nothing listens
    monkeypatch.setenv('SWAYSOCK', sway.path + '.dead')
    assert provider.get_window_context() == NO_CONTEXT_WAS_ERROR
    assert 'connection refused' in log['error'][1] and provider.backoff_until > 0, log


def test_the_socket_path_comes_from_the_environment_only(sway, log, monkeypatch):
    sway.replies = [message(tree(native('foot', 'a terminal', focused=True)))]
    monkeypatch.delenv('SWAYSOCK')
    monkeypatch.setenv('I3SOCK', sway.path)             # sway sets both variables
    assert Wl_sway_WindowContext().get_window_context()['wm_class'] == 'foot'
    monkeypatch.delenv('I3SOCK')
    monkeypatch.setenv('XDG_RUNTIME_DIR', os.path.dirname(sway.path))
    assert Wl_sway_WindowContext().get_window_context() == NO_CONTEXT_WAS_ERROR
    assert len(log['error']) == 1 and "'SWAYSOCK' is not set" in log['error'][0], log
    assert len(sway.requests) == 1

# End of file #
