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


# Keeps the name it had with the Rust analyzer, so reports compare across the switch.
def test_analyze_large_file_rust(monkeypatch, benchmark, generated_gcode):
    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    path = str(generated_gcode)

    # A layered run that silently fell back to Python would still produce a
    # result and still time it. Record a completed native call so the benchmark
    # cannot measure the Python interpreter again.
    native_runs = []
    native_analyze = _native.analyze

    def recording_analyze(*args, **kwargs):
        result = native_analyze(*args, **kwargs)
        native_runs.append(True)
        return result

    monkeypatch.setattr(_native, "analyze", recording_analyze)

    def analyze():
        interpreter = GcodeInterpreter(incl_layers=True)
        interpreter.load(path)
        return interpreter.get_result()

    result = benchmark(analyze)
    assert native_runs, "the benchmark ran the Python interpreter, not the native backend"
    assert result["total_time"] > 0
