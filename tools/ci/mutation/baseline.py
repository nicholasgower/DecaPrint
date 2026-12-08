#!/usr/bin/env python3
"""Run a sampled mutation baseline with cosmic-ray.

The full mutation runs over ``serial_comm.py`` and ``gcodeInterpreter.py`` are
hours long, so the quarterly audit samples a fixed number of generated mutants
with a fixed seed. The sample is reproducible and the script reports the
confidence interval, the outcome counts and the mutation score.

Prerequisite: install ``cosmic-ray`` and create a session for the target first:

    cosmic-ray init tools/ci/mutation/interpreter.toml /tmp/interpreter.sqlite
    python tools/ci/mutation/baseline.py \\
        tools/ci/mutation/interpreter.toml /tmp/interpreter.sqlite \\
        --sample 50 --seed 2026 --output /tmp/interpreter.json

Only one process may mutate a given source file at a time, so this script runs
the sample sequentially. Samples for different source files may run in parallel.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import tomllib


def load_test_command(config_path: Path) -> str:
    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    return data["cosmic-ray"]["test-command"]


def load_mutants(session_path: Path) -> list[tuple[str, str, int]]:
    connection = sqlite3.connect(session_path)
    try:
        return connection.execute(
            """
            SELECT m.module_path, m.operator_name, m.occurrence
            FROM work_items AS w
            JOIN mutation_specs AS m ON w.job_id = m.job_id
            """
        ).fetchall()
    finally:
        connection.close()


def run_mutant(cosmic_ray: str, mutant, test_command: str, timeout: float):
    module_path, operator, occurrence = mutant
    command = [
        cosmic_ray,
        "mutate-and-test",
        module_path,
        operator,
        str(occurrence),
        test_command,
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "timeout", ""

    output = result.stdout.strip()
    start = output.find("{")
    end = output.rfind("}")
    if start < 0 or end < start:
        return "error", (result.stderr or output)[-500:]

    try:
        payload = json.loads(output[start : end + 1])
    except json.JSONDecodeError:
        return "error", output[-500:]

    return payload.get("test_outcome", "error"), payload.get("diff", "")


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def ensure_clean(module_paths: list[str]) -> None:
    result = git("status", "--porcelain", "--", *module_paths)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git status failed")
    if result.stdout.strip():
        raise RuntimeError(
            "mutation targets have uncommitted changes; commit or restore them first:\n"
            + result.stdout.strip()
        )


def restore(module_path: str) -> None:
    # A killed worker can leave a mutation on disk, which would make every
    # subsequent mutant fail or hang. Reset the target after every run.
    git("checkout", "--", Path(module_path).as_posix())


def wilson_interval(killed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total == 0:
        return 0.0, 0.0
    p = killed / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    margin /= denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("session", type=Path)
    parser.add_argument("--sample", type=int, default=50)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="per-mutant wall-clock limit; cosmic-ray mutate-and-test does not enforce the config timeout",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--label", default="")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="append the markdown row to GITHUB_STEP_SUMMARY when set",
    )
    args = parser.parse_args()

    cosmic_ray = shutil.which("cosmic-ray")
    if not cosmic_ray:
        print(
            "cosmic-ray not found on PATH; install it with `pip install cosmic-ray`",
            file=sys.stderr,
        )
        return 2

    test_command = load_test_command(args.config)
    mutants = load_mutants(args.session)
    if not mutants:
        print("no mutants in the session; run `cosmic-ray init` first", file=sys.stderr)
        return 2

    module_paths = sorted({Path(m[0]).as_posix() for m in mutants})
    ensure_clean(module_paths)

    sample_size = min(args.sample, len(mutants))
    sampled = random.Random(args.seed).sample(mutants, sample_size)

    outcomes = Counter()
    failures = []
    for index, mutant in enumerate(sampled, start=1):
        try:
            outcome, diff = run_mutant(cosmic_ray, mutant, test_command, args.timeout)
        finally:
            restore(mutant[0])
        outcomes[outcome] += 1
        if outcome not in ("killed", "survived"):
            failures.append({"mutant": mutant, "outcome": outcome, "diff": diff[:500]})
        print(f"[{index}/{sample_size}] {outcome} {mutant[1]} #{mutant[2]}", flush=True)

    killed = outcomes["killed"]
    survived = outcomes["survived"]
    decisive = killed + survived
    score = killed / decisive if decisive else 0.0
    low, high = wilson_interval(killed, decisive)

    report = {
        "date": date.today().isoformat(),
        "label": args.label or args.config.stem,
        "config": str(args.config),
        "session": str(args.session),
        "total_mutants": len(mutants),
        "sample_size": sample_size,
        "seed": args.seed,
        "outcomes": dict(outcomes),
        "mutation_score": round(score * 100, 1),
        "confidence_interval_95": [round(low * 100, 1), round(high * 100, 1)],
        "failures": failures,
    }

    print()
    print(
        "| {label} | {date} | {sample}/{total} | {killed} | {survived} | {timeout} | "
        "{score}% ({low}-{high}%) |".format(
            label=report["label"],
            date=report["date"],
            sample=sample_size,
            total=len(mutants),
            killed=killed,
            survived=survived,
            timeout=outcomes["timeout"],
            score=report["mutation_score"],
            low=report["confidence_interval_95"][0],
            high=report["confidence_interval_95"][1],
        )
    )

    row = (
        "| {label} | {date} | {sample}/{total} | {killed} | {survived} | {timeout} | "
        "{score}% ({low}-{high}%) |".format(
            label=report["label"],
            date=report["date"],
            sample=sample_size,
            total=len(mutants),
            killed=killed,
            survived=survived,
            timeout=outcomes["timeout"],
            score=report["mutation_score"],
            low=report["confidence_interval_95"][0],
            high=report["confidence_interval_95"][1],
        )
    )

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if args.summary and summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write(f"### Mutation baseline: {report['label']}\n\n")
            summary.write(
                "| Target | Date | Sample | Killed | Survived | Timeout | Score |\n"
            )
            summary.write("| --- | --- | --- | --- | --- | --- | --- |\n")
            summary.write(row + "\n")

    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report written to {args.output}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
