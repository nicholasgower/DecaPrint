"""The performance comparison uses a robust statistic.

The benchmarks on shared runners occasionally stall (disk, CPU steal). A single
stalled round can multiply the mean while the typical cost is unchanged, so the
comparator has to use the median - see ``docs/development/performance.rst``.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "ci" / "perf_compare.py"
CALIBRATION = "tests/performance/test_manifest.py::test_calibration_loop"
UPLOAD = "tests/performance/test_perf_rest_api.py::test_rest_api[upload]"


def _load_tool():
    spec = importlib.util.spec_from_file_location("perf_compare", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report(calibration, median, mean):
    return {
        "benchmarks": [
            {
                "fullname": CALIBRATION,
                "stats": {"median": calibration, "mean": calibration},
            },
            {"fullname": UPLOAD, "stats": {"median": median, "mean": mean}},
        ]
    }


def _write(tmp_path, name, report):
    path = tmp_path / name
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _run(monkeypatch, current, baseline, tmp_path, mode="blocking"):
    thresholds = tmp_path / "thresholds.toml"
    thresholds.write_text(f'mode = "{mode}"\nregression_pct = 50\n', encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["perf_compare", str(current), str(baseline), "--thresholds", str(thresholds)],
    )
    return _load_tool().main()


def test_mean_outliers_do_not_become_a_regression(tmp_path, monkeypatch, capsys):
    baseline = _write(tmp_path, "baseline.json", _report(1.0, 1.0, 1.0))
    # same typical cost, but one stalled round inflates the mean tenfold
    current = _write(tmp_path, "current.json", _report(1.0, 1.05, 10.0))

    assert _run(monkeypatch, current, baseline, tmp_path) == 0
    out = capsys.readouterr().out
    assert "1.05x" in out
    assert "0 regression(s) detected" in out


def test_a_real_median_regression_still_fails_in_blocking_mode(
    tmp_path, monkeypatch, capsys
):
    baseline = _write(tmp_path, "baseline.json", _report(1.0, 1.0, 1.0))
    current = _write(tmp_path, "current.json", _report(1.0, 2.0, 2.0))

    assert _run(monkeypatch, current, baseline, tmp_path) == 1
    out = capsys.readouterr().out
    assert "2.00x" in out
    assert "1 regression(s) detected" in out
