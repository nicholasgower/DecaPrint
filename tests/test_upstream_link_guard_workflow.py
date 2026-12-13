"""The upstream link guard runs with a write token on untrusted input.

A later change that adds a trigger, checks out pull request code, widens the
permissions or stops running from the default branch would remove the controls
recorded in ``docs/security.md`` V42. This test fails on that change.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "upstream-link-guard.yml"
ZIZMOR = ROOT / ".github" / "zizmor.yml"


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _triggers():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    return _workflow().get(True)


def _steps():
    return _workflow()["jobs"]["guard"]["steps"]


def test_it_reacts_to_issues_pull_requests_and_comments():
    triggers = _triggers()
    assert set(triggers) == {
        "issues",
        "pull_request_target",
        "issue_comment",
        "pull_request_review_comment",
        "pull_request_review",
    }
    assert triggers["issues"]["types"] == ["opened", "edited"]
    assert triggers["pull_request_target"]["types"] == ["opened", "edited"]
    assert triggers["issue_comment"]["types"] == [
        "created",
        "edited",
        "deleted",
    ]
    assert triggers["pull_request_review_comment"]["types"] == [
        "created",
        "edited",
        "deleted",
    ]


def test_it_has_only_the_permissions_the_comment_needs():
    assert _workflow()["permissions"] == {
        "contents": "read",
        "issues": "write",
        "pull-requests": "write",
    }


def test_it_checks_out_the_default_branch_and_never_the_pull_request():
    checkout = _steps()[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"]["ref"] == ("${{ github.event.repository.default_branch }}")
    assert checkout["with"]["persist-credentials"] is False


def test_it_runs_the_checked_in_guard_script():
    run = _steps()[1]
    assert "python3 tools/ci/upstream_links.py guard" in run["run"]
    assert "[ ! -f tools/ci/upstream_links.py ]" in run["run"]
    assert run["env"]["GITHUB_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"


def test_it_is_bounded_and_serialised_per_item():
    assert _workflow()["concurrency"]["group"].startswith("upstream-link-guard-")
    assert _workflow()["concurrency"]["cancel-in-progress"] is True
    assert _workflow()["jobs"]["guard"]["timeout-minutes"] == 5


def test_zizmor_accepts_the_dangerous_trigger_with_a_reason():
    config = yaml.safe_load(ZIZMOR.read_text(encoding="utf-8"))
    assert "upstream-link-guard.yml" in config["rules"]["dangerous-triggers"]["ignore"]
    assert "V42" in ZIZMOR.read_text(encoding="utf-8")
