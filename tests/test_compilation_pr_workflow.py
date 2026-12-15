"""Compilation pull requests run the full mainline matrix.

A compilation PR combines several approved PRs into one branch. CI recognizes it
from the branch prefix or the label and must run every job a push to ``dev``
runs, including the extra Python versions, all native wheels and the performance
smoke job. These tests pin that the reduced PR matrix does not swallow it.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".github" / "workflows" / "build.yml"
NATIVE = ROOT / ".github" / "workflows" / "native-wheels.yml"
WORKFLOWS = ROOT / "docs" / "development" / "agent-workflows.md"

FULL_MATRIX_JOBS = {
    "performance-smoke",
    "test-312-unit",
    "test-312-e2e",
    "test-312-http",
    "test-312-install",
    "test-313-e2e",
    "test-313-http",
    "test-313-install",
    "test-314-e2e",
    "test-314-http",
    "test-314-install",
    "test-315-e2e",
    "test-315-http",
}

SELECTORS = (
    "startsWith(github.head_ref, 'compilation/')",
    "startsWith(github.head_ref, 'compile/')",
    "startsWith(github.head_ref, 'chore/merge-prs-')",
    "contains(github.event.pull_request.labels.*.name, 'compilation')",
)


def _workflow(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _condition(entry):
    return entry.get("if", "")


def test_every_mainline_only_job_accepts_a_compilation_pr():
    jobs = _workflow(BUILD)["jobs"]
    for name in FULL_MATRIX_JOBS:
        condition = _condition(jobs[name])
        assert "github.event_name != 'pull_request'" in condition, name
        for selector in SELECTORS:
            assert selector in condition, (name, selector)


def test_ordinary_pull_request_matrix_stays_reduced():
    jobs = _workflow(BUILD)["jobs"]
    for name in ("test-311-unit", "test-311-e2e", "test-311-http", "test-311-install"):
        assert "if" not in jobs[name], name


def test_native_wheels_builds_every_platform_on_a_compilation_pr():
    jobs = _workflow(NATIVE)["jobs"]
    steps = jobs["wheels"]["steps"]
    gated = [
        step
        for step in steps
        if "matrix.pr" in _condition(step) and "github.event_name" in _condition(step)
    ]
    assert gated
    for step in gated:
        for selector in SELECTORS:
            assert selector in _condition(step), (
                step.get("name", step.get("uses")),
                selector,
            )


def test_the_procedure_is_documented():
    text = WORKFLOWS.read_text(encoding="utf-8")
    assert "## Compilation pull requests" in text
    assert "compilation/" in text
    assert "full mainline matrix" in text
