"""
tests/lib/crowded_socket.py

A stand-in for a compositor's IPC socket with a full connection queue, for the
tests of the providers that talk to such a socket. Holds no tests itself.
"""
__version__ = '20261228'

import socket
import threading
import time


class CrowdedServer:
    """A server whose connection queue is full, as a compositor's is while several programs ask at
    once. 'drain' takes every connection from then on, and answers those that ask."""
    def __init__(self, path, reply, queue=3):
        self.reply = reply
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(queue)
        self.others = []
        self.running = True
        self.thread = None
        while True:
            other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.others.append(other)
            other.setblocking(False)
            try:
                other.connect(path)
            except BlockingIOError:
                break                                   # the state the other programs leave
            assert len(self.others) < 50, 'the queue does not fill'

    def drain(self, after):
        def serve():
            time.sleep(after)
            for other in self.others:
                other.close()                           # asks nothing: its connection reads as ended
            self.server.settimeout(0.05)
            while self.running:
                try:
                    conn, _ = self.server.accept()
                except socket.timeout:
                    continue
                conn.settimeout(2)
                with conn:
                    try:
                        if conn.recv(64):
                            conn.sendall(self.reply)
                    except OSError:
                        pass                            # the provider gave up on the reply
        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(5)
        for sock in self.others + [self.server]:
            sock.close()

# End of file #
