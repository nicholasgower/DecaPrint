"""The CodeQL setup excludes vendored code and nothing else.

The analysis runs from ``.github/workflows/codeql.yml`` with
``.github/codeql/codeql-config.yml``. The only directory it may skip is vendored
third-party code, because a later edit to the ignore list is the quiet way to
lose coverage, and a vendored library that is not in the manifest is the quiet
way to reintroduce a vendor's alerts.
"""

import json
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / ".github" / "codeql" / "codeql-config.yml"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "codeql.yml"
VENDORED_MANIFEST = REPO_ROOT / "tools" / "security" / "vendored.json"

VENDORED_ROOTS = (
    "src/octoprint/static/js/lib",
    "src/octoprint/static/vendor",
    "src/octoprint/vendor",
)
EXPECTED_IGNORED = {root + "/**" for root in VENDORED_ROOTS}
EXPECTED_LANGUAGES = {"actions", "javascript-typescript", "python", "rust"}
FIRST_PARTY_FILES = (
    "src/octoprint/server/views.py",
    "src/octoprint/server/upload.py",
    "src/octoprint/settings/__init__.py",
    "src/octoprint/plugins/pluginmanager/__init__.py",
    "src/octoprint/static/js/app/main.js",
    "src/octoprint/static/js/login/login.js",
    "src/octoprint/static/js/login/mfa.js",
    "rust/crates/gcode-core/src/lib.rs",
)


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _is_ignored(path):
    return any(path == root or path.startswith(root + "/") for root in VENDORED_ROOTS)


def test_the_ignore_list_is_exactly_the_vendored_roots():
    config = _load(CONFIG)
    assert set(config["paths-ignore"]) == EXPECTED_IGNORED


def test_no_first_party_file_is_ignored():
    for path in FIRST_PARTY_FILES:
        assert not _is_ignored(path), path


def test_every_vendored_manifest_entry_is_inside_an_ignored_root():
    entries = json.loads(VENDORED_MANIFEST.read_text(encoding="utf-8"))
    assert entries
    for entry in entries:
        assert _is_ignored(entry["path"]), entry["path"]


def test_the_workflow_analyzes_the_languages_the_default_setup_analyzed():
    workflow = _load(WORKFLOW)
    matrix = workflow["jobs"]["analyze"]["strategy"]["matrix"]["include"]
    assert {entry["language"] for entry in matrix} == EXPECTED_LANGUAGES
    assert all(entry["build-mode"] == "none" for entry in matrix)


def test_the_workflow_references_the_config_file():
    workflow = _load(WORKFLOW)
    init = next(
        step
        for step in workflow["jobs"]["analyze"]["steps"]
        if step.get("name") == "Initialize CodeQL"
    )
    assert init["with"]["config-file"] == "./.github/codeql/codeql-config.yml"


def test_every_action_is_pinned_to_a_commit_sha():
    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith(("uses:", "- uses:")):
            continue
        reference = stripped.split("uses:", 1)[1].strip().split()[0]
        assert "@" in reference, reference
        sha = reference.split("@", 1)[1]
        assert len(sha) == 40, reference
        assert all(character in "0123456789abcdef" for character in sha), reference


def test_the_workflow_scopes_its_token_and_keeps_no_checkout_credentials():
    workflow = _load(WORKFLOW)
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["analyze"]
    assert job["permissions"] == {"security-events": "write", "contents": "read"}
    checkout = next(
        step for step in job["steps"] if step.get("name") == "Check out the repository"
    )
    assert checkout["with"]["persist-credentials"] is False


def test_the_workflow_runs_on_dev_pushes_pull_requests_and_a_schedule():
    workflow = _load(WORKFLOW)
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"push", "pull_request", "schedule", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["dev"]
    assert triggers["pull_request"]["branches"] == ["dev"]
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
