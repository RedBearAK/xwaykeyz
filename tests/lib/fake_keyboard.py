"""
A grabbed keyboard as the keymapper's input callback sees it, without opening
anything. It models the parts of the kernel's evdev client queue that matter
after an overflow (drivers/input/evdev.c):

- the queue holds 64 entries; the 64th unread event overflows it, and the
  queue is then the SYN_DROPPED marker plus that newest event
  (__pass_event());
- read() returns complete frames only, up to the last SYN_REPORT, at most 64
  events, and BlockingIOError when there are none (a non-blocking node);
- the key state changes with every key event, queued, read or discarded;
- active_keys() (EVIOCGKEY) copies the state and, in the same step, flushes
  every EV_KEY event still queued, dropping SYN_REPORT groups left empty
  (evdev_handle_get_val(), __evdev_flush_queue()). `on_query` holds key
  transitions that arrive between a read and the query: they land in the
  queue just before it, so the query flushes them.
"""
from evdev import InputEvent, ecodes

QUEUE_SIZE = 64


def _event(etype, code, value):
    return InputEvent(0, 0, etype, code, value)


def frame(code, value):
    """One key transition as a USB keyboard reports it (a repeat comes from
    the input core: no scan code)."""
    if value == 2:
        return [_event(ecodes.EV_KEY, code, 2), _event(ecodes.EV_SYN, ecodes.SYN_REPORT, 0)]
    return [_event(ecodes.EV_MSC, ecodes.MSC_SCAN, 0x70000 + code),
            _event(ecodes.EV_KEY, code, value),
            _event(ecodes.EV_SYN, ecodes.SYN_REPORT, 0)]


def motion(dx, dy):
    return [_event(ecodes.EV_REL, ecodes.REL_X, dx), _event(ecodes.EV_REL, ecodes.REL_Y, dy),
            _event(ecodes.EV_SYN, ecodes.SYN_REPORT, 0)]


def dropped_marker():
    return _event(ecodes.EV_SYN, ecodes.SYN_DROPPED, 0)


def _is_report(event):
    return event.type == ecodes.EV_SYN and event.code == ecodes.SYN_REPORT


class FakeKeyboard:

    def __init__(self, name, path):
        self.name       = name
        self.path       = path
        self.device     = path
        self.phys       = f"usb-fake/{name}/input0"
        self.down       = set()
        self.queue      = []
        self.readable   = 0         # events up to the last SYN_REPORT
        self.overflows  = 0
        self.on_query   = []        # (code, value) arriving right before a query
        self.ungrabs    = 0
        self.closed     = False
        self.gone       = False

    def leds(self):
        return []

    def emit(self, events):
        for event in events:
            if event.type == ecodes.EV_KEY and event.value in (0, 1):
                if event.value:
                    self.down.add(event.code)
                else:
                    self.down.discard(event.code)
            self.queue.append(event)
            if len(self.queue) == QUEUE_SIZE:
                self.overflows += 1
                self.queue = [dropped_marker(), event]
                self.readable = 0
            if _is_report(event):
                self.readable = len(self.queue)

    def key(self, code, value):
        self.emit(frame(code, value))

    def overflow(self):
        """Filler frames (no key events) until the queue overflows once,
        finishing the frame the overflow cut."""
        before = self.overflows
        while self.overflows == before:
            self.emit([_event(ecodes.EV_MSC, ecodes.MSC_SCAN, 0x70004)])
            if self.overflows == before:
                self.emit([_event(ecodes.EV_SYN, ecodes.SYN_REPORT, 0)])
        if not _is_report(self.queue[-1]):
            self.emit([_event(ecodes.EV_SYN, ecodes.SYN_REPORT, 0)])

    def read(self):
        if self.gone:
            raise OSError(19, "No such device")
        count = min(self.readable, QUEUE_SIZE)
        if not count:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        batch, self.queue = self.queue[:count], self.queue[count:]
        self.readable -= count
        return iter(batch)

    def active_keys(self):
        if self.gone:
            raise OSError(19, "No such device")
        for code, value in self.on_query:
            self.key(code, value)
        self.on_query = []
        state = sorted(self.down)
        # __evdev_flush_queue(): drop EV_KEY entries, then SYN_REPORT groups
        # left empty (a leading one stays)
        kept, count, readable = [], 1, 0
        for event in self.queue:
            if event.type == ecodes.EV_KEY:
                continue
            if _is_report(event) and not count:
                continue
            kept.append(event)
            count += 1
            if _is_report(event):
                count = 0
                readable = len(kept)
        self.queue, self.readable = kept, readable
        return state

    def grab(self):
        pass

    def ungrab(self):
        self.ungrabs += 1

    def close(self):
        self.closed = True


class BatchDevice:
    """Hands out the batches given, word for word, with a fixed key state."""

    def __init__(self, name, path, batches, state=()):
        self.name       = name
        self.path       = path
        self.device     = path
        self.phys       = f"usb-fake/{name}/input0"
        self.batches    = list(batches)
        self.state      = set(state)
        self.writes     = []

    def leds(self):
        return []

    def read(self):
        if not self.batches:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        return iter(self.batches.pop(0))

    def active_keys(self):
        return sorted(self.state)

    # what the registry's stuck-key repair uses
    def read_one(self):
        raise BlockingIOError(11, "Resource temporarily unavailable")

    def grab(self):
        pass

    def ungrab(self):
        pass

    def write(self, etype, code, value):
        self.writes.append((etype, code, value))


class FakeLoop:
    """Only the reader bookkeeping DeviceRegistry uses."""

    def __init__(self):
        self.readers = []

    def add_reader(self, device, callback, *args):
        self.readers.append(device)

    def remove_reader(self, device):
        if device in self.readers:
            self.readers.remove(device)

# End of File #
