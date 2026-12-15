"""The performance comparison uses a robust statistic.

The benchmarks on shared runners occasionally stall (disk, CPU steal). A single
stalled round can multiply the mean while the typical cost is unchanged, so the
comparator has to use the median - see ``docs/development/performance.rst``.

The ratio printed next to the two medians has to be their quotient. The
calibration-adjusted ratio is a separate column, so a reader never has to guess
why a row says 1.10x next to 42.4 us and 46.6 us.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "ci" / "perf_compare.py"
CALIBRATION = "tests/performance/test_calibration.py::test_calibration_loop"
UPLOAD = "tests/performance/test_perf_rest_api.py::test_rest_api[upload]"
NATIVE = "tests/performance/test_perf_gcode_rust.py::test_analyze_large_file_rust"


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


def _run(
    monkeypatch,
    current,
    baseline,
    tmp_path,
    mode="blocking",
    regression_pct=50,
    min_delta_us=0,
):
    thresholds = tmp_path / "thresholds.toml"
    thresholds.write_text(
        f'mode = "{mode}"\n'
        f"regression_pct = {regression_pct}\n"
        f"min_delta_us = {min_delta_us}\n",
        encoding="utf-8",
    )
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


def test_a_small_median_delta_below_the_floor_is_not_a_regression(
    tmp_path, monkeypatch, capsys
):
    # Event dispatch is around 30 us. A 30% move (30 -> 39 us) crosses a 25%
    # relative threshold but only adds 9 us, below the 10 us absolute floor.
    baseline = _write(tmp_path, "baseline.json", _report(1.0, 30e-6, 30e-6))
    current = _write(tmp_path, "current.json", _report(1.0, 39e-6, 39e-6))

    assert (
        _run(
            monkeypatch,
            current,
            baseline,
            tmp_path,
            regression_pct=25,
            min_delta_us=10,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "1.30x" in out
    assert "0 regression(s) detected" in out


def test_a_millisecond_regression_above_the_floor_still_fails(
    tmp_path, monkeypatch, capsys
):
    baseline = _write(tmp_path, "baseline.json", _report(1.0, 1e-3, 1e-3))
    current = _write(tmp_path, "current.json", _report(1.0, 3e-3, 3e-3))

    assert (
        _run(
            monkeypatch,
            current,
            baseline,
            tmp_path,
            regression_pct=25,
            min_delta_us=10,
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "3.00x" in out
    assert "1 regression(s) detected" in out


def test_ratio_is_the_quotient_of_the_printed_medians_with_calibration_drift(
    tmp_path, monkeypatch, capsys
):
    # PR #4: the run's calibration loop was 31% faster than the baseline's while
    # the upload benchmark was 10% slower. Dividing both medians by their run's
    # calibration turned 1.10x into 1.59x; the table printed the raw medians, so
    # the ratio looked wrong. It must match the columns and the drift must show.
    baseline = _write(tmp_path, "baseline.json", _report(1.355e-3, 42.4e-6, 48e-6))
    current = _write(tmp_path, "current.json", _report(0.938e-3, 46.6e-6, 53e-6))

    _run(monkeypatch, current, baseline, tmp_path, mode="advisory")
    out = capsys.readouterr().out
    assert "| 42.4 us | 46.6 us | 1.10x | 1.59x |" in out
    assert "Calibration `test_calibration_loop`: baseline 1.35 ms" in out
    assert "current 938.0 us (0.69x)" in out


def test_a_run_without_both_calibrations_compares_raw_medians(
    tmp_path, monkeypatch, capsys
):
    # A baseline recorded before the calibration benchmark existed has no such
    # entry. Normalizing only the current side would compare unrelated numbers.
    baseline = _write(
        tmp_path,
        "baseline.json",
        {
            "benchmarks": [
                {"fullname": UPLOAD, "stats": {"median": 1.0, "mean": 1.0}},
            ]
        },
    )
    current = _write(tmp_path, "current.json", _report(1.0, 2.0, 2.0))

    _run(monkeypatch, current, baseline, tmp_path, mode="advisory")
    out = capsys.readouterr().out
    assert "Normalized" not in out
    assert "| 1.00 s | 2.00 s | 2.00x |" in out


def test_a_benchmark_name_cannot_break_the_table(tmp_path, monkeypatch, capsys):
    # The table is posted as a pull request comment. A pipe, backtick or line
    # break in a parametrized id must stay inside its own cell.
    hostile = "tests/performance/test_x.py::test_x[a | b`c]"
    baseline = _write(
        tmp_path,
        "baseline.json",
        {
            "benchmarks": [
                {"fullname": hostile, "stats": {"median": 1.0, "mean": 1.0}},
                {"fullname": CALIBRATION, "stats": {"median": 1.0, "mean": 1.0}},
            ]
        },
    )
    current = _write(
        tmp_path,
        "current.json",
        {
            "benchmarks": [
                {"fullname": hostile, "stats": {"median": 2.0, "mean": 2.0}},
                {"fullname": CALIBRATION, "stats": {"median": 1.0, "mean": 1.0}},
            ]
        },
    )

    _run(monkeypatch, current, baseline, tmp_path, mode="advisory")
    out = capsys.readouterr().out
    row = next(line for line in out.splitlines() if "test_x" in line)
    assert row.replace("\\|", "").count("|") == 7
    assert row.count("`") == 2
    assert "a \\| b'c" in row


def test_a_benchmark_new_in_the_current_run_is_listed(tmp_path, monkeypatch, capsys):
    # A benchmark added by the change under review has no entry in the baseline
    # from dev. It must still show up, marked as new, or the reader cannot see
    # the improvement it was added to measure.
    baseline = _write(tmp_path, "baseline.json", _report(1.0, 1.0, 1.0))
    current = _write(
        tmp_path,
        "current.json",
        {
            "benchmarks": [
                {"fullname": CALIBRATION, "stats": {"median": 1.0, "mean": 1.0}},
                {"fullname": UPLOAD, "stats": {"median": 1.0, "mean": 1.0}},
                {"fullname": NATIVE, "stats": {"median": 0.02, "mean": 0.02}},
            ]
        },
    )

    assert _run(monkeypatch, current, baseline, tmp_path) == 0
    out = capsys.readouterr().out
    row = next(
        line for line in out.splitlines() if "test_analyze_large_file_rust" in line
    )
    assert "| — |" in row
    assert "| new |" in row


def test_a_benchmark_gone_from_the_current_run_is_listed(tmp_path, monkeypatch, capsys):
    baseline = _write(
        tmp_path,
        "baseline.json",
        {
            "benchmarks": [
                {"fullname": CALIBRATION, "stats": {"median": 1.0, "mean": 1.0}},
                {"fullname": UPLOAD, "stats": {"median": 1.0, "mean": 1.0}},
                {"fullname": NATIVE, "stats": {"median": 1.0, "mean": 1.0}},
            ]
        },
    )
    current = _write(tmp_path, "current.json", _report(1.0, 1.0, 1.0))

    assert _run(monkeypatch, current, baseline, tmp_path) == 0
    out = capsys.readouterr().out
    row = next(
        line for line in out.splitlines() if "test_analyze_large_file_rust" in line
    )
    assert "| gone |" in row
