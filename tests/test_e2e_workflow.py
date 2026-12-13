"""Pin the shape of the E2E sharding.

The suite is the long pole of a run, so each browser is split into two shards
that execute side by side. The split only works if the workflow hands the shard
to Playwright, if each shard uploads its artifacts under its own name, and if
every matrix still asks for both halves: a single shard would silently run half
the suite and still report green.

See ``.github/workflows/e2e-tests.yml`` and
``tests/playwright/playwright.config.js``.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "e2e-tests.yml"
BUILD = ROOT / ".github" / "workflows" / "build.yml"
CONFIG = ROOT / "tests" / "playwright" / "playwright.config.js"


def _workflow(path=WORKFLOW):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _e2e_step():
    return next(
        step
        for step in _workflow()["jobs"]["e2e"]["steps"]
        if step.get("uses", "").startswith("OctoPrint/actions/e2e")
    )


def test_the_workflow_takes_a_shard_next_to_the_browser():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    inputs = _workflow()[True]["workflow_call"]["inputs"]
    assert set(inputs) == {"python", "project", "shard"}
    assert inputs["shard"]["type"] == "string"
    # Empty means the whole suite, which is what a local or manual run gets.
    assert inputs["shard"]["default"] == ""


def test_the_shard_reaches_playwright_through_the_environment():
    assert _workflow()["jobs"]["e2e"]["env"]["PLAYWRIGHT_SHARD"] == (
        "${{ inputs.shard }}"
    )
    config = CONFIG.read_text(encoding="utf-8")
    assert "PLAYWRIGHT_SHARD" in config
    # The parsed shard is handed to Playwright, which splits whole spec files
    # between shards so a spec never runs in two of them at once.
    assert "...(shard ? {shard} : {})" in config


def test_an_empty_shard_is_the_whole_suite():
    config = CONFIG.read_text(encoding="utf-8")
    assert "parseShard(process.env.PLAYWRIGHT_SHARD)" in config
    # A value outside <current>/<total>, or a current past the total, fails the
    # run instead of silently selecting nothing.
    assert "current > total" in config


def test_each_shard_names_its_own_job_and_artifacts():
    job = _workflow()["jobs"]["e2e"]
    assert "inputs.shard" in job["name"]
    suffix = _e2e_step()["with"]["suffix"]
    assert "inputs.shard" in suffix
    # upload-artifact refuses two artifacts with one name in a run, so the shard
    # has to change the suffix.
    assert "replace(inputs.shard, '/', 'of')" in suffix


def test_every_e2e_version_runs_both_shards_of_both_browsers():
    jobs = _workflow(BUILD)["jobs"]
    e2e = {name: job for name, job in jobs.items() if name.endswith("-e2e")}
    assert set(e2e) == {
        "test-311-e2e",
        "test-312-e2e",
        "test-313-e2e",
        "test-314-e2e",
        "test-315-e2e",
    }
    for name, job in e2e.items():
        matrix = job["strategy"]["matrix"]
        assert matrix["project"] == ["chromium", "firefox"], name
        assert matrix["shard"] == ["1/2", "2/2"], name
        assert job["with"]["shard"] == "${{ matrix.shard }}", name
