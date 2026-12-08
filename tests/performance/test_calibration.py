from __future__ import annotations

import pytest

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_calibration_loop(benchmark):
    """A fixed pure-Python workload used to normalize results across machines."""

    def loop():
        total = 0
        for index in range(20_000):
            total += index * index % 7
        return total

    assert benchmark(loop) >= 0
