#!/usr/bin/env python3
"""Compare two pytest-benchmark JSON reports and apply the regression policy."""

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
        float(data.get("regression_pct", 25)),
    )


def render(
    rows: list[tuple[str, float, float, float, bool]], mode: str, regression_pct: float
) -> str:
    lines = [
        "### Performance comparison",
        "",
        "| Benchmark | Baseline | Current | Ratio | Verdict |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name, baseline, current, ratio, regression in sorted(rows):
        verdict = "regression" if regression else "ok"
        lines.append(
            f"| `{name.replace('tests/performance/', '')}` "
            f"| {format_duration(baseline)} "
            f"| {format_duration(current)} "
            f"| {ratio:.2f}x "
            f"| {verdict} |"
        )

    regressions = sum(1 for row in rows if row[4])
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

    current_norm = normalize(current_medians, find_calibration(current_medians))
    baseline_norm = normalize(baseline_medians, find_calibration(baseline_medians))

    rows: list[tuple[str, float, float, float, bool]] = []
    for name, baseline in baseline_norm.items():
        if name.split("::")[-1] == CALIBRATION:
            continue
        current = current_norm.get(name)
        if current is None or baseline <= 0:
            continue
        ratio = current / baseline
        rows.append(
            (
                name,
                baseline_medians[name],
                current_medians[name],
                ratio,
                ratio > 1 + regression_pct / 100,
            )
        )

    print(render(rows, mode, regression_pct))

    if mode == "blocking" and any(row[4] for row in rows):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
