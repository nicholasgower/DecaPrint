from __future__ import annotations

import pytest

from octoprint.util.gcodeInterpreter import GcodeInterpreter

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_analyze_large_file(benchmark, generated_gcode):
    path = str(generated_gcode)

    def analyze():
        interpreter = GcodeInterpreter(incl_layers=True)
        interpreter.load(path)
        return interpreter.get_result()

    result = benchmark(analyze)
    assert result["total_time"] > 0
