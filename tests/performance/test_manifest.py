from __future__ import annotations

import ast
from pathlib import Path

import tomllib

PERFORMANCE_DIR = Path(__file__).parent
MANIFEST = PERFORMANCE_DIR / "manifest.toml"


def load_manifest() -> dict:
    with MANIFEST.open("rb") as handle:
        return tomllib.load(handle)


def test_manifest_entries_are_well_formed():
    manifest = load_manifest()
    assert manifest, "manifest.toml must not be empty"

    for name, entry in manifest.items():
        assert entry.get("entry_point"), f"{name}: entry_point is required"
        assert bool(entry.get("benchmark")) ^ bool(entry.get("excluded")), (
            f"{name}: set exactly one of benchmark or excluded"
        )
        if "excluded" in entry:
            assert entry["excluded"].strip(), f"{name}: exclusion needs a reason"


def test_benchmarks_listed_in_the_manifest_exist():
    for name, entry in load_manifest().items():
        benchmark = entry.get("benchmark")
        if not benchmark:
            continue

        file_name, separator, function_name = benchmark.partition("::")
        assert separator, f"{name}: benchmark must use <file>::<function>"

        path = PERFORMANCE_DIR / file_name
        assert path.is_file(), f"{name}: {file_name} does not exist"

        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        assert function_name in functions, (
            f"{name}: {file_name} does not define {function_name}"
        )


def test_fixed_round_benchmarks_use_the_sample_policy():
    # A literal count is easy to let drift; keep every pedantic call on a
    # constant from policy.py, which is where the sample budget is reviewed.
    for path in sorted(PERFORMANCE_DIR.glob("test_perf_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "pedantic"
            ):
                continue

            rounds = next(
                (keyword.value for keyword in node.keywords if keyword.arg == "rounds"),
                None,
            )
            assert isinstance(rounds, ast.Name) and rounds.id.isupper(), (
                f"{path.name}: pedantic rounds must be a policy.py constant, "
                "not a literal"
            )


def test_every_benchmark_is_claimed_by_the_manifest():
    listed = {
        entry["benchmark"] for entry in load_manifest().values() if entry.get("benchmark")
    }

    for path in sorted(PERFORMANCE_DIR.glob("test_*.py")):
        if path.name == "test_manifest.py":
            continue

        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
                node.name.startswith("test_")
            ):
                benchmark = f"{path.name}::{node.name}"
                assert benchmark in listed, (
                    f"{benchmark} is not claimed by the coverage manifest"
                )
