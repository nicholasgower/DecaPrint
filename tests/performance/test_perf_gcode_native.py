from __future__ import annotations

import pytest

from octoprint.util import _native
from octoprint.util.gcodeInterpreter import GcodeInterpreter

pytestmark = [
    pytest.mark.performance,
    pytest.mark.perf_smoke,
    pytest.mark.skipif(
        not _native.available(), reason="native G-code backend is not installed"
    ),
]


def test_analyze_large_file_native(monkeypatch, benchmark, generated_gcode):
    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    path = str(generated_gcode)

    def analyze():
        interpreter = GcodeInterpreter(incl_layers=True)
        interpreter.load(path)
        return interpreter.get_result()

    result = benchmark(analyze)
    assert result["total_time"] > 0
