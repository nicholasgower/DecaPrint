from __future__ import annotations

import pytest
import workloads

from octoprint.plugins.serial_connector.serial_comm import parse_temperature_line

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_parse_temperature_stream(benchmark):
    lines = workloads.TEMPERATURE_LINES

    def parse_stream():
        current = 0
        for line in lines:
            current, _ = parse_temperature_line(line, current)
        return current

    benchmark(parse_stream)
