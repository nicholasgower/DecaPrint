"""The nightly build publishes with a write token, so pin its shape.

A later change that adds a trigger, hands the build job a secret, gives the
publish job a checkout, or publishes something other than the release layout
would quietly remove the controls described in ``docs/security.md`` V18 and V23.
This test fails on that change.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "nightly-build.yml"


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(job):
    return _workflow()["jobs"][job]["steps"]


def _step(job, name):
    return next(step for step in _steps(job) if step.get("name") == name)


def test_it_only_runs_on_a_schedule_or_by_dispatch():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "workflow_run" not in text

    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    triggers = _workflow().get(True)
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert triggers["schedule"] == [{"cron": "23 3 * * *"}]


def test_only_the_publish_job_can_write():
    assert _workflow()["permissions"] == {"contents": "read"}
    assert _workflow()["jobs"]["publish"]["permissions"] == {"contents": "write"}
    assert "permissions" not in _workflow()["jobs"]["build"]


def test_it_builds_the_head_of_dev_with_history_and_no_credentials():
    checkout = _step("build", "⬇ Checkout dev")
    assert checkout["with"]["ref"] == "dev"
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False


def test_it_reuses_the_release_build_action():
    build = _step("build", "🔨 Build distribution")
    assert build["uses"] == "OctoPrint/actions/build-dist@main"
    assert build["with"]["artifact"] == "dist"


def test_it_builds_every_wheel_but_macos():
    job = _workflow()["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    assert job["with"]["macos"] is False
    assert job["with"]["ref"] == "dev"


def test_the_publish_job_waits_for_the_wheels():
    assert _workflow()["jobs"]["publish"]["needs"] == ["build", "native-wheels"]


def test_the_publish_job_downloads_every_artifact():
    download = next(
        step
        for step in _steps("publish")
        if step.get("uses", "").startswith("actions/download-artifact")
    )
    assert download["with"]["pattern"] == "dist*"
    assert download["with"]["merge-multiple"] is True


def test_the_publish_job_checks_out_nothing():
    assert not any(
        step.get("uses", "").startswith("actions/checkout") for step in _steps("publish")
    )


def test_the_publish_job_verifies_the_release_layout():
    run = _step("publish", "📦 Publish nightly release")["run"]
    assert "sha512sum --check sha512sums.txt" in run
    # The build's sums cover only what the build job produced; the publish job
    # extends them over the platform wheels.
    assert "sha512sum ./*.whl ./*.tar.gz > sha512sums.txt" in run
    assert "octoprint-{version}.source.tar.gz" in run
    assert "octoprint-{version}.tar.gz" in run
    assert '"-py3-none-any.whl"' in run
    for platform in (
        "manylinux_2_28_x86_64",
        "manylinux_2_28_i686",
        "manylinux_2_28_aarch64",
        "manylinux_2_31_armv7l",
        "musllinux_1_2_x86_64",
        "musllinux_1_2_aarch64",
        "win_amd64",
        "win32",
        "win_arm64",
    ):
        assert f'"{platform}"' in run


def test_it_replaces_a_prerelease_and_its_assets():
    run = _step("publish", "📦 Publish nightly release")["run"]
    assert "gh release upload nightly" in run
    assert "--clobber" in run
    assert "gh release delete-asset nightly" in run
    assert "gh release create nightly" in run
    assert "--prerelease" in run
    assert "repos/${GH_REPO}/git/refs/tags/nightly" in run
    assert "-F force=true" in run


def test_no_secret_is_used():
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
