"""
Wheel events as the kernel sends them from a mouse with a high-resolution
wheel: every frame ends with SYN_REPORT, a full notch carries the
high-resolution code (120 per notch) before the classic one, and a partial
notch carries only the high-resolution code. Every test that scrolls goes
through here, so none sends a bare REL_WHEEL.

The virtual output device declares REL_WHEEL and REL_HWHEEL, not the
high-resolution codes: the kernel drops those at the virtual device.
"""
from evdev.ecodes import EV_REL, EV_SYN, REL_HWHEEL, REL_WHEEL, SYN_REPORT
from evdev.events import InputEvent

REL_WHEEL_HI_RES = 0x0b
REL_HWHEEL_HI_RES = 0x0c


def notch_events(notches=1, horizontal=False):
    """The frames of `notches` full notches (negative: the other way)."""
    classic, hires = ((REL_HWHEEL, REL_HWHEEL_HI_RES) if horizontal
                      else (REL_WHEEL, REL_WHEEL_HI_RES))
    step = 1 if notches > 0 else -1
    events = []
    for _ in range(abs(notches)):
        events += [(EV_REL, hires, 120 * step), (EV_REL, classic, step),
                   (EV_SYN, SYN_REPORT, 0)]
    return events


def partial_events(value=60, horizontal=False):
    """One frame of a partial notch: only the high-resolution code."""
    hires = REL_HWHEEL_HI_RES if horizontal else REL_WHEEL_HI_RES
    return [(EV_REL, hires, value), (EV_SYN, SYN_REPORT, 0)]


def send(events, device=None):
    from lib.api import _kb
    from xwaykeyz.transform import on_event
    for event_type, code, value in events:
        on_event(InputEvent(0, 0, event_type, code, value), device or _kb)


def scroll(notches=1, horizontal=False, device=None):
    send(notch_events(notches, horizontal), device)


def scroll_partial(value=60, horizontal=False, device=None):
    send(partial_events(value, horizontal), device)
