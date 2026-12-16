"""The hardware workflow reaches self-hosted bench runners, so pin its shape.

A later change that adds a pull-request trigger, needs repository secrets, or
runs unpinned actions could expose a bench machine to untrusted code. This test
fails on that change.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "hardware.yml"
SHA_PIN = re.compile(r"@[0-9a-f]{40}(\s|$)")


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(job):
    return _workflow()["jobs"][job]["steps"]


def test_it_only_runs_on_a_schedule_or_by_dispatch():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    triggers = _workflow().get(True)
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert len(triggers["schedule"]) == 1


def test_it_never_runs_untrusted_branch_code_on_a_bench_runner():
    condition = _workflow()["jobs"]["hardware"]["if"]
    assert "refs/heads/dev" in condition
    assert "refs/heads/main" in condition
    assert "refs/tags/" in condition


def test_it_uses_read_only_permissions_and_no_secrets():
    workflow = _workflow()
    assert workflow["permissions"] == {"contents": "read"}
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text
    assert "github.token" not in text
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_every_action_is_pinned_to_a_commit():
    for job in _workflow()["jobs"].values():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses and not uses.startswith("./"):
                assert SHA_PIN.search(uses), uses


def test_checkout_does_not_persist_credentials():
    for job_name in ("proxy", "hardware"):
        checkout = _steps(job_name)[0]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"]["persist-credentials"] is False


def test_the_hardware_job_covers_both_tier_one_families():
    hardware = _workflow()["jobs"]["hardware"]
    assert hardware["runs-on"][0] == "self-hosted"
    assert hardware["timeout-minutes"] <= 15
    matrix = hardware["strategy"]["matrix"]["include"]
    assert [entry["family"] for entry in matrix] == ["klipper", "marlin"]
    assert hardware["env"]["HARDWARE_ALLOW_HEAT"] == "0"
    assert hardware["env"]["HARDWARE_ALLOW_MOTION"] == "1"


def test_artifacts_are_uploaded_even_after_failure():
    upload = next(
        step
        for step in _steps("hardware")
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )
    assert upload["if"] == "always()"
    assert upload["with"]["if-no-files-found"] == "warn"


def test_job_env_does_not_use_the_step_only_runner_context():
    for job in _workflow()["jobs"].values():
        assert "runner." not in json.dumps(job.get("env", {}))
    run_step = next(
        step
        for step in _steps("hardware")
        if step.get("name") == "🧪 Run hardware smoke suite"
    )
    assert run_step["env"]["HARDWARE_ARTIFACT_DIR"] == (
        "${{ runner.temp }}/hardware-artifacts"
    )
