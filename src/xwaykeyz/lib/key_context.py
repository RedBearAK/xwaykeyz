import os
import time
import traceback

from ..models.key import Key
from evdev import InputDevice
from .conditional_guard import report_failure
from .logger import debug, warn
from .window_context import (
    WindowContextProviderInterface as WCPI,
    NO_CONTEXT_WAS_ERROR,
    ContextQueryTimeout,
)


def _as_text(value):
    """str stays as is, bytes become text with replacement, anything else
    becomes "" (which the properties below turn into their error strings)."""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('utf-8', 'replace')
    return ""


def _report_provider_failure(exc):
    """Log a provider exception once per type and raise site, then count repeats."""
    site = 'unknown'
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        site = f'{os.path.basename(frames[-1].filename)}:{frames[-1].lineno}'
    report_failure('window context', f'{exc.__class__.__name__} at {site}', exc)


def _text_context(ctx):
    """
    Every provider's result enters here, once per query: make sure the matchers
    only ever see str for wm_class and wm_name, whatever the provider returned.
    """
    if not isinstance(ctx, dict):
        return NO_CONTEXT_WAS_ERROR
    return {
        "wm_class":         _as_text(ctx.get("wm_class")),
        "wm_name":          _as_text(ctx.get("wm_name")),
        "wndw_ctxt_error":  bool(ctx.get("wndw_ctxt_error", True)),
    }


class ContextQueryWatch:
    """
    Every window context query goes through query(): one per key press, made on
    the event loop, so the keyboard is not read while it waits. The watch times
    each query and logs the slow ones (rate-limited per provider), and decides
    the context of a key whose query got no answer (ContextQueryTimeout): the
    last window context known, which is what keys typed during a window switch
    were aimed at, for up to STALE_CONTEXT_SECONDS of queries without an answer;
    after that the error context, which passes keys through unmapped.
    """

    # A query this slow is logged. A working query takes about a millisecond;
    # 100 ms is six 60 Hz frames, noticeable, and far from the second or more of
    # fast typing that fills the kernel's per-client event buffer.
    SLOW_QUERY_MS           = 100
    # At most one slow query line per provider in this many seconds; the next
    # line counts the ones left out and gives the longest of them
    LOG_INTERVAL_SECONDS    = 10.0
    # Longest run of queries without an answer that uses the last known context
    STALE_CONTEXT_SECONDS   = 5.0

    def __init__(self, clock=time.monotonic, log=warn):
        self._clock                 = clock
        self._log                   = log
        self._last_good_ctx         = None  # text context of the last answer without error
        self._no_answer_since       = None  # clock time of the first query of a run without answer
        self._passthrough_logged    = False # the run went past STALE_CONTEXT_SECONDS and said so
        # provider name -> {'next_line_at', 'left_out', 'left_out_no_answer', 'left_out_max_ms'}
        self._log_state             = {}

    def query(self, provider):
        """Ask the provider for the window context; return a text context, whatever happens."""
        provider_name = type(provider).__name__
        start = self._clock()
        no_answer = None
        try:
            ctx = _text_context(provider.get_window_context())
        except ContextQueryTimeout as timeout:
            no_answer = timeout
            ctx = self._context_without_answer(provider_name, start)
        except Exception as exc:
            # A provider that raises must not make the key disappear: treat it
            # as no context, which passes keys through unmapped.
            debug(f"KeyContext: window context lookup failed "
                    f"('{exc.__class__.__name__}': '{exc}'), key passes through unmapped",
                    ctx='CX')
            _report_provider_failure(exc)
            ctx = NO_CONTEXT_WAS_ERROR
        waited_ms = (self._clock() - start) * 1000

        if no_answer is None:
            self._answered(provider_name)
            if not ctx["wndw_ctxt_error"]:
                self._last_good_ctx = ctx
        if waited_ms >= self.SLOW_QUERY_MS:
            self._log_slow_query(provider_name, waited_ms, no_answer, ctx)
        return ctx

    def _context_without_answer(self, provider_name, start):
        """The context for a key whose query got no answer; see the class docstring."""
        if self._no_answer_since is None:
            self._no_answer_since = start
        if (self._last_good_ctx is not None
                and start - self._no_answer_since < self.STALE_CONTEXT_SECONDS):
            return self._last_good_ctx
        if not self._passthrough_logged:
            self._passthrough_logged = True
            if self._last_good_ctx is None:
                why = 'and no window context is known from before'
            else:
                why = (f'for {start - self._no_answer_since:.0f} s, longer than the last '
                        f'known window context is used')
            self._log(f"CTX_QUERY: No answer from '{provider_name}' {why}; keys pass through "
                        f"unmapped until it answers again.")
        return NO_CONTEXT_WAS_ERROR

    def _answered(self, provider_name):
        """A query got an answer: a run without answers is over."""
        if self._passthrough_logged:
            self._log(f"CTX_QUERY: '{provider_name}' answers again, keys are mapped again.")
        self._no_answer_since       = None
        self._passthrough_logged    = False

    def _log_slow_query(self, provider_name, waited_ms, no_answer, ctx):
        """One line per provider per LOG_INTERVAL_SECONDS; the next one counts what was left out."""
        now = self._clock()
        state = self._log_state.setdefault(provider_name, {
            'next_line_at': now, 'left_out': 0, 'left_out_no_answer': 0, 'left_out_max_ms': 0.0})
        if now < state['next_line_at']:
            state['left_out']           += 1
            state['left_out_no_answer'] += no_answer is not None
            state['left_out_max_ms']    = max(state['left_out_max_ms'], waited_ms)
            return
        if no_answer is None:
            line = (f"CTX_QUERY: Window context query of '{provider_name}' took "
                    f"{waited_ms:.0f} ms; key events waited that long before they were read.")
        else:
            used = ('the last known window context' if not ctx["wndw_ctxt_error"]
                    else 'no window context (passed through unmapped)')
            line = (f"CTX_QUERY: Window context query of '{provider_name}' got no answer after "
                    f"{waited_ms:.0f} ms; key events waited that long before they were read, "
                    f"and the key used {used}. ({no_answer.detail})")
        if state['left_out']:
            line += (f" Also {state['left_out']} slow queries since the last line "
                    f"({state['left_out_no_answer']} without an answer), "
                    f"the longest {state['left_out_max_ms']:.0f} ms.")
        self._log(line)
        state.update(next_line_at=now + self.LOG_INTERVAL_SECONDS,
                    left_out=0, left_out_no_answer=0, left_out_max_ms=0.0)


# The one watch of the keymapper's process (one provider per process)
context_query_watch = ContextQueryWatch()


class KeyContext:
    def __init__(self, device: InputDevice, window_context: WCPI):
        self._X_ctx = None
        self._device = device
        self._win_ctx_provider = window_context

    @classmethod
    def from_cache(cls, device, cached_ctx_data):
        """Create a KeyContext with pre-populated window context state.

        Used for release/repeat events where we don't need to query
        window context again — we use the state from the original press.
        """
        instance = cls.__new__(cls)
        instance._device = device
        instance._win_ctx_provider = None
        instance._X_ctx = cached_ctx_data
        return instance

    def _query_window_context(self):
        # Query window context only if we don't have one already
        if self._X_ctx is not None:
            return
        # Make sure that the window context provider is valid before query
        if self._win_ctx_provider is not None:
            self._X_ctx = context_query_watch.query(self._win_ctx_provider)
        # No valid window context provider? Prevent crash, use context error
        else:
            self._X_ctx = NO_CONTEXT_WAS_ERROR

    @property
    def wm_class(self):
        self._query_window_context()
        # guarantee string type returned
        return self._X_ctx["wm_class"] or "ERR: KeyContext: NoneType in wm_class"

    @property
    def wm_name(self):
        self._query_window_context()
        # guarantee string type returned
        return self._X_ctx["wm_name"] or "ERR: KeyContext: NoneType in wm_name"

    @property
    def wndw_ctxt_error(self):
        self._query_window_context()
        return self._X_ctx["wndw_ctxt_error"]

    @property
    def device_name(self):
        # guarantee string type returned
        return self._device.name or "ERR: KeyContext: NoneType in device_name"

    @property
    def capslock_on(self):
        return Key.LED_CAPSL in self._device.leds()

    @property
    def numlock_on(self):
        return Key.LED_NUML in self._device.leds()
