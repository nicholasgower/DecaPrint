#!/usr/bin/env python3
"""Render a pytest-benchmark JSON report as a GitHub step summary table."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def format_duration(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.2f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.2f} ms"
    return f"{seconds * 1e6:.1f} us"


def format_name(name: str) -> str:
    # A benchmark id must not break the row or inject Markdown into the
    # rendered step summary: no pipes, no backtick escape, no line breaks.
    name = name.replace("tests/performance/", "")
    name = name.replace("\\", "\\\\").replace("`", "'")
    name = name.replace("|", "\\|")
    return " ".join(name.splitlines())


def render(report: dict) -> str:
    benchmarks = report.get("benchmarks") or []
    if not benchmarks:
        return "### Performance smoke\n\n_No benchmark results were produced._\n"

    lines = [
        "### Performance smoke",
        "",
        "| Benchmark | Mean | Median | Min | Max | Stddev | Rounds |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    entries = sorted(
        benchmarks,
        key=lambda entry: entry.get("fullname") or entry.get("name") or "",
    )
    for entry in entries:
        stats = entry.get("stats") or {}
        name = entry.get("fullname") or entry.get("name") or "unknown"
        name = format_name(name)
        lines.append(
            "| `{}` | {} | {} | {} | {} | {} | {} |".format(
                name,
                format_duration(stats.get("mean", 0.0)),
                format_duration(stats.get("median", 0.0)),
                format_duration(stats.get("min", 0.0)),
                format_duration(stats.get("max", 0.0)),
                format_duration(stats.get("stddev", 0.0)),
                stats.get("rounds", 0),
            )
        )

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render a pytest-benchmark JSON report as a Markdown table."
    )
    parser.add_argument(
        "report",
        nargs="?",
        default=Path("benchmark.json"),
        type=Path,
        help="Path to the benchmark JSON report.",
    )
    args = parser.parse_args()

    if not args.report.is_file():
        print("### Performance smoke\n\n_No benchmark report was produced._\n")
        return 0

    report = json.loads(args.report.read_text(encoding="utf-8-sig"))
    print(render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
