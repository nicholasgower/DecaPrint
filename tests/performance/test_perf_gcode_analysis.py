from __future__ import annotations

import pytest

from octoprint.util import _native
from octoprint.util.gcodeInterpreter import GcodeInterpreter

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_analyze_large_file(monkeypatch, benchmark, generated_gcode):
    # This is the baseline for the Python interpreter; the native backend has its
    # own benchmark in test_perf_gcode_native.py.
    monkeypatch.setenv(_native.BACKEND_ENV, "python")
    path = str(generated_gcode)

    def analyze():
        interpreter = GcodeInterpreter(incl_layers=True)
        interpreter.load(path)
        return interpreter.get_result()

    result = benchmark(analyze)
    assert result["total_time"] > 0
