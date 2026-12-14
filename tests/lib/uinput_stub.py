from evdev.ecodes import EV_KEY, EV_SYN


class UInputStub:
    def __init__(self):
        self.queue = []

    def syn(self):
        self.write(EV_SYN, 0, 0)

    def write_event(self, event):
        self.write(event.type, event.code, event.value)

    def write(self, type, code, value):
        self.queue.append((type, code, value))

    def keys(self):
        return [(x[2], x[1]) for x in self.queue if x[0] == EV_KEY]

    def held(self):
        """Keys whose last event on this device was a press: still down."""
        down = set()
        for event_type, code, value in self.queue:
            if event_type != EV_KEY:
                continue
            if value == 0:
                down.discard(code)
            else:
                down.add(code)
        return down

    def close(self):
        pass  # NOP
