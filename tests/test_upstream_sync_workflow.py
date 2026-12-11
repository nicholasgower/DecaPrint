"""The upstream sync audit is a security control, so pin its shape.

The workflow runs an agent over untrusted upstream content with edit access. A
later change that adds a shell tool, widens the edit allowlist, drops the
OpenCode-config guard or hands a secret to the test step would quietly remove the
guards described in ``docs/security.md`` V12. This test fails on that change.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "upstream-sync.yml"
AGENT = ROOT / ".opencode" / "agents" / "upstream-auditor.md"

ALLOWED_EDITS = {
    "tests/upstream_sync/**",
    "docs/security.md",
    ".upstream-audit/report.md",
    ".upstream-audit/summary.json",
}
FORBIDDEN_ACTIONS = {"shell", "webfetch", "websearch", "subagent"}


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps():
    return _workflow()["jobs"]["sync"]["steps"]


def _step(name):
    return next(step for step in _steps() if step.get("name") == name)


def _agent():
    text = AGENT.read_text(encoding="utf-8")
    frontmatter = text.split("---", 2)[1]
    return yaml.safe_load(frontmatter)


def test_the_workflow_only_runs_on_a_schedule_or_by_dispatch():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "workflow_run" not in text

    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    triggers = _workflow().get(True)
    assert set(triggers) == {"schedule", "workflow_dispatch"}


def test_the_job_has_only_the_permissions_it_needs():
    assert _workflow()["jobs"]["sync"]["permissions"] == {
        "contents": "write",
        "pull-requests": "write",
        "actions": "read",
    }


def test_checkout_does_not_persist_credentials():
    assert _step("Checkout")["with"]["persist-credentials"] is False


def test_a_merge_that_changes_opencode_configuration_is_refused_first():
    guard = _step("Guard the OpenCode configuration")["run"]
    assert ".opencode" in guard
    assert "opencode.json" in guard
    assert "opencode.jsonc" in guard


def test_the_auditor_runs_the_expected_agent():
    assert _workflow()["env"]["AUDIT_AGENT"] == "upstream-auditor"
    audit = _step("Audit the merge with OpenCode")
    assert "--agent" in audit["run"]
    assert "${AUDIT_AGENT}" in audit["run"]
    assert audit["env"] == {"OPENCODE_API_KEY": "${{ secrets.OPENCODE_API_KEY }}"}


def test_the_audit_validation_allowlists_paths_and_the_log():
    validate = _step("Validate the audit")["run"]
    assert "tests/upstream_sync/" in validate
    assert "docs/security.md" in validate
    assert "rewrites or removes an existing audit row" in validate


def test_the_test_and_benchmark_steps_get_no_opencode_key():
    for name in ("Run the tests the audit added", "Run the performance smoke benchmarks"):
        assert "OPENCODE_API_KEY" not in (_step(name).get("env") or {})


def test_the_pull_request_says_where_the_merge_conflicted_and_how_it_was_resolved():
    resolver = _step("Resolve conflicts with OpenCode")["run"]
    assert "conflict-resolutions.md" in resolver

    context = _step("Build the audit context")["run"]
    assert "overlaps.txt" in context
    assert "merge-overlaps.md" in context

    pull_request = _step("Create or update pull request")["run"]
    assert "conflict-resolutions.md" in pull_request
    assert "merge-overlaps.md" in pull_request
    assert "changed on both sides" in pull_request


def test_the_resolver_is_asked_for_a_report_for_the_pull_request():
    text = (ROOT / ".opencode" / "agents" / "merge-resolver.md").read_text(
        encoding="utf-8"
    )
    assert "conflict report" in text.lower()
    assert "pull request" in text.lower()


def test_a_failing_unit_suite_does_not_stop_the_rest_of_the_job():
    unit = _step("Run the unit suite on the merged tree")
    assert unit["continue-on-error"] is True

    # The job continues so the audit and the pull request still happen, but the
    # pull request is left a draft and the run ends red: a red tree cannot be
    # presented as ready to merge.
    fail = _step("Fail the run when the unit suite failed")
    assert "steps.unit.outcome == 'failure'" in fail["if"]

    pull_request = _step("Create or update pull request")["run"]
    assert 'UNIT_TESTS}" = "failure"' in pull_request


def test_the_agent_denies_everything_by_default():
    permissions = _agent()["permissions"]
    assert permissions[0] == {
        "action": "*",
        "resource": "*",
        "effect": "deny",
    }


def test_the_agent_has_no_shell_network_or_subagent_tool():
    for rule in _agent()["permissions"]:
        if rule["effect"] != "allow":
            continue
        assert rule["action"] not in FORBIDDEN_ACTIONS


def test_the_agent_may_edit_only_the_audit_paths():
    for rule in _agent()["permissions"]:
        if rule["effect"] == "allow" and rule["action"] == "edit":
            assert rule["resource"] in ALLOWED_EDITS
