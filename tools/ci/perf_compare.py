#!/usr/bin/env python3
"""Compare two pytest-benchmark JSON reports and apply the regression policy.

Two ratios are reported. ``Ratio`` is ``Current / Baseline`` of the medians
printed in the table, so a reader can reproduce it by dividing the two columns.
``Normalized`` divides each median by the calibration loop of the same run
first, which cancels runner speed differences between the two reports; the
verdict uses it when both runs carry a calibration.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import tomllib

CALIBRATION = "test_calibration_loop"


def format_duration(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.2f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.2f} ms"
    return f"{seconds * 1e6:.1f} us"


def load_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def format_name(name: str) -> str:
    # The table is posted as a pull request comment by the workflow token. A
    # benchmark id is repository content, but a stray pipe, backtick or newline
    # still must not break the row or inject Markdown into the comment.
    name = name.replace("tests/performance/", "")
    name = name.replace("\\", "\\\\").replace("`", "'")
    name = name.replace("|", "\\|")
    return " ".join(name.splitlines())


def collect_medians(report: dict) -> dict[str, float]:
    # Medians, not means: a handful of CI stalls (disk, CPU steal) can move a
    # mean by several hundred percent while the typical cost is unchanged.
    medians: dict[str, float] = {}
    for entry in report.get("benchmarks") or []:
        name = entry.get("fullname") or entry.get("name")
        if not name:
            continue
        stats = entry.get("stats") or {}
        value = stats.get("median")
        if value is None:
            value = stats.get("mean", 0.0)
        medians[name] = float(value or 0.0)
    return medians


def find_calibration(medians: dict[str, float]) -> float | None:
    for name, value in medians.items():
        if name.split("::")[-1] == CALIBRATION and value > 0:
            return value
    return None


def normalize(medians: dict[str, float], calibration: float | None) -> dict[str, float]:
    if not calibration:
        return dict(medians)
    return {name: value / calibration for name, value in medians.items()}


def load_thresholds(path: Path) -> tuple[str, float]:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    return (
        str(data.get("mode", "advisory")),
        float(data.get("regression_pct", 50)),
    )


def render(
    rows: list[tuple[str, float, float, float, float, bool]],
    mode: str,
    regression_pct: float,
    calibration: tuple[float, float] | None = None,
) -> str:
    calibrated = calibration is not None
    header = "| Benchmark | Baseline | Current | Ratio |"
    divider = "| --- | ---: | ---: | ---: |"
    if calibrated:
        header += " Normalized |"
        divider += " ---: |"
    header += " Verdict |"
    divider += " --- |"

    lines = ["### Performance comparison", "", header, divider]
    for name, baseline, current, ratio, normalized, regression in sorted(rows):
        verdict = "regression" if regression else "ok"
        cells = [
            f"`{format_name(name)}`",
            format_duration(baseline),
            format_duration(current),
            f"{ratio:.2f}x",
        ]
        if calibrated:
            cells.append(f"{normalized:.2f}x")
        cells.append(verdict)
        lines.append("| " + " | ".join(cells) + " |")

    if calibration is not None:
        baseline_cal, current_cal = calibration
        lines.append("")
        lines.append(
            f"Calibration `{CALIBRATION}`: baseline {format_duration(baseline_cal)}, "
            f"current {format_duration(current_cal)} "
            f"({current_cal / baseline_cal:.2f}x). `Normalized` divides each median "
            "by its run's calibration; the verdict uses it."
        )

    regressions = sum(1 for row in rows if row[5])
    lines.append("")
    lines.append(
        f"Policy: `{mode}` at {regression_pct:g}% threshold; "
        f"{regressions} regression(s) detected."
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare performance benchmark reports against a baseline."
    )
    parser.add_argument("current", type=Path, help="Current benchmark JSON report.")
    parser.add_argument(
        "baseline",
        nargs="?",
        type=Path,
        default=None,
        help="Baseline benchmark JSON report.",
    )
    parser.add_argument(
        "--thresholds",
        type=Path,
        default=Path("tests/performance/thresholds.toml"),
        help="Threshold policy file.",
    )
    args = parser.parse_args()

    mode, regression_pct = load_thresholds(args.thresholds)

    if args.baseline is None or not args.baseline.is_file():
        print("### Performance comparison\n")
        print("_No baseline report was available; results are advisory only._\n")
        return 0

    current_medians = collect_medians(load_report(args.current))
    baseline_medians = collect_medians(load_report(args.baseline))

    # The calibration only helps when both reports carry one; normalizing a
    # single side would compare normalized microseconds with raw microseconds.
    current_cal = find_calibration(current_medians)
    baseline_cal = find_calibration(baseline_medians)
    calibration = (baseline_cal, current_cal) if current_cal and baseline_cal else None
    current_norm = normalize(current_medians, current_cal if calibration else None)
    baseline_norm = normalize(baseline_medians, baseline_cal if calibration else None)

    rows: list[tuple[str, float, float, float, float, bool]] = []
    for name, baseline in baseline_norm.items():
        if name.split("::")[-1] == CALIBRATION:
            continue
        current = current_norm.get(name)
        if current is None or baseline <= 0:
            continue
        raw_baseline = baseline_medians[name]
        raw_current = current_medians[name]
        if raw_baseline <= 0:
            continue
        normalized_ratio = current / baseline
        rows.append(
            (
                name,
                raw_baseline,
                raw_current,
                raw_current / raw_baseline,
                normalized_ratio,
                normalized_ratio > 1 + regression_pct / 100,
            )
        )

    print(render(rows, mode, regression_pct, calibration))

    if mode == "blocking" and any(row[5] for row in rows):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
