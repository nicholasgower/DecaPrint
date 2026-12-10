"""Pin the shape of the plugin compatibility workflow.

The compat jobs install and execute third-party plugin code, so the controls
matter: read-only token, no secrets, no pull_request triggers (the code that
runs is neither ours nor the PR author's), advisory-only matrix, and the
plugin id reaching the shell only through the environment. A later edit that
removes any of those would quietly change the risk profile recorded in
``docs/security.md``.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "plugin-compat.yml"


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(job):
    return _workflow()["jobs"][job]["steps"]


def _step(job, name):
    return next(step for step in _steps(job) if step.get("name") == name)


def test_it_only_runs_on_a_schedule_or_by_dispatch():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request" not in text
    assert "workflow_run" not in text

    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    triggers = _workflow().get(True)
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert triggers["schedule"] == [{"cron": "31 5 * * 1"}]
    target = triggers["workflow_dispatch"]["inputs"]["target"]
    assert target["options"] == ["decaprint", "upstream"]
    assert target["default"] == "decaprint"


def test_permissions_are_read_only_and_no_secret_is_used():
    workflow = _workflow()
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}, name
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")


def test_checkouts_never_persist_credentials():
    for job_name, job in _workflow()["jobs"].items():
        for step in job.get("steps", []):
            if step.get("uses", "").startswith("actions/checkout"):
                assert step["with"]["persist-credentials"] is False, job_name


def test_actions_are_pinned_except_the_build_action_the_repo_allows():
    for job in _workflow()["jobs"].values():
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            if not uses:
                continue
            if uses == "OctoPrint/actions/build-dist@main":
                continue
            assert re.search(r"@[0-9a-f]{40}$", uses), uses


def test_the_compat_matrix_is_advisory_and_bounded():
    compat = _workflow()["jobs"]["compat"]
    assert compat["continue-on-error"] is True
    assert compat["timeout-minutes"] == 20
    assert compat["strategy"]["fail-fast"] is False
    assert (
        compat["strategy"]["matrix"]["plugin"]
        == "${{ fromJSON(needs.matrix.outputs.plugins) }}"
    )


def test_the_plugin_id_reaches_shell_through_the_environment_only():
    compat = _workflow()["jobs"]["compat"]
    assert compat["env"]["PLUGIN_ID"] == "${{ matrix.plugin }}"
    for step in compat["steps"]:
        assert "${{ matrix.plugin }}" not in step.get("run", ""), step.get("name")
    probe = _step("compat", "🔌 Probe plugin")
    assert '"$PLUGIN_ID"' in probe["run"]


def test_the_build_only_runs_for_the_decaprint_target():
    build = _workflow()["jobs"]["build"]
    assert build["if"] == "${{ needs.matrix.outputs.target == 'decaprint' }}"
    compat = _workflow()["jobs"]["compat"]
    assert compat["needs"] == ["matrix", "build"]
    assert "needs.build.result == 'skipped'" in compat["if"]


def test_the_summary_reports_every_probe_result():
    summary = _workflow()["jobs"]["summary"]
    assert summary["needs"] == ["matrix", "compat"]
    run = _step("summary", "📊 Append summary")["run"]
    assert "tools/ci/plugin_compat.py summary results" in run
