"""Bounded rolling statistics for plugin hook and mixin call timings.

Every mixin method and hook handed out by the plugin manager is wrapped so
its duration is recorded here in addition to the historical
``PLUGIN_TIMINGS`` log line.  Recording happens whether or not
``devel.pluginTimings`` logging is enabled; the log line is still only
written when the ``PLUGIN_TIMINGS`` logger is enabled at DEBUG level, which
is what that setting controls.

The recorder is deliberately cheap on the hot path: one
:func:`time.perf_counter` pair (on top of the pair the old ``time_this``
wrapper already took), one lock acquisition and one ``deque`` append per
call.  Percentiles are computed on snapshot, not on record.  If a future
profiling run shows the recorder itself becoming measurable, construct it
with ``sample_every=N`` to record only every Nth call per entry instead of
changing the call sites; the snapshot then reports the sampled window.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

import logging
import math
import threading
import time
from collections import deque
from functools import wraps

DEFAULT_MAX_SAMPLES = 500
DEFAULT_WINDOW_SECONDS = 24 * 60 * 60


def _percentile(sorted_values, percent):
    if not sorted_values:
        return 0.0
    # nearest-rank method
    rank = math.ceil(percent / 100 * len(sorted_values))
    index = min(max(rank - 1, 0), len(sorted_values) - 1)
    return sorted_values[index]


class PluginTimingsRecorder:
    """Keeps the last ``max_samples`` durations per ``(plugin, name)`` entry.

    An entry is bounded twice: at most ``max_samples`` samples and only
    samples younger than ``window_seconds`` are kept, whichever bound is
    hit first.  Expired samples are dropped on record and on snapshot.
    """

    def __init__(
        self,
        max_samples=DEFAULT_MAX_SAMPLES,
        window_seconds=DEFAULT_WINDOW_SECONDS,
        sample_every=1,
        clock=None,
    ):
        if max_samples < 1:
            raise ValueError("max_samples must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if sample_every < 1:
            raise ValueError("sample_every must be at least 1")

        self.max_samples = int(max_samples)
        self.window_seconds = float(window_seconds)
        self.sample_every = int(sample_every)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._samples = {}
        self._sample_counters = {}

    @property
    def window(self):
        return {
            "max_calls_per_entry": self.max_samples,
            "window_seconds": int(self.window_seconds),
            "sample_every": self.sample_every,
        }

    def record(self, plugin, name, duration_ms):
        key = (str(plugin), str(name))
        with self._lock:
            if self.sample_every > 1:
                counter = self._sample_counters.get(key, 0) + 1
                self._sample_counters[key] = counter
                if counter % self.sample_every != 0:
                    return

            now = self._clock()
            samples = self._samples.get(key)
            if samples is None:
                samples = deque()
                self._samples[key] = samples

            self._prune(samples, now)
            samples.append((now, float(duration_ms)))
            while len(samples) > self.max_samples:
                samples.popleft()

    def snapshot(self):
        now = self._clock()
        rows = []
        with self._lock:
            for (plugin, name), samples in list(self._samples.items()):
                self._prune(samples, now)
                if not samples:
                    del self._samples[(plugin, name)]
                    self._sample_counters.pop((plugin, name), None)
                    continue

                values = [duration for _, duration in samples]
                ordered = sorted(values)
                rows.append(
                    {
                        "plugin": plugin,
                        "name": name,
                        "count": len(values),
                        "last_ms": round(values[-1], 2),
                        "p50_ms": round(_percentile(ordered, 50), 2),
                        "p95_ms": round(_percentile(ordered, 95), 2),
                        "max_ms": round(ordered[-1], 2),
                    }
                )

        rows.sort(key=lambda row: row["p95_ms"], reverse=True)
        return {"window": self.window, "timings": rows}

    def clear(self):
        with self._lock:
            self._samples.clear()
            self._sample_counters.clear()

    def _prune(self, samples, now):
        cutoff = now - self.window_seconds
        while samples and samples[0][0] < cutoff:
            samples.popleft()


def _fqfn(func):
    if hasattr(func, "__self__"):
        owner = func.__self__.__class__
        return f"{owner.__module__}.{owner.__name__}.{func.__name__}"
    module = getattr(func, "__module__", "?")
    name = getattr(func, "__name__", repr(func))
    return f"{module}.{name}"


def wrap_timed(
    func,
    plugin,
    name,
    recorder,
    logtarget="PLUGIN_TIMINGS",
    message="{func} - {timing:05.2f}ms",
    expand_logtarget=True,
):
    """Wrap ``func`` recording its duration and preserving the log line.

    The log line keeps the historical ``PLUGIN_TIMINGS`` shape and is only
    emitted when that logger is enabled at DEBUG level (i.e. when
    ``devel.pluginTimings`` is on), exactly as :func:`octoprint.util.time_this`
    behaved.  Recording into ``recorder`` happens unconditionally.
    """

    func_name = _fqfn(func)
    logger_name = logtarget + "." + func_name if expand_logtarget else logtarget
    logger = logging.getLogger(logger_name)

    @wraps(func)
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            timing = (time.perf_counter() - start) * 1000
            recorder.record(plugin, name, timing)
            if logger.isEnabledFor(logging.DEBUG):
                data = {
                    "func": func_name,
                    "func_args": "?",
                    "func_kwargs": "?",
                    "timing": timing,
                }
                logger.debug(message.format(**data), extra=data)

    return wrapper
