"""Pin the shape of the E2E sharding.

The suite is the long pole of a run, so each browser is split into two shards
that execute side by side. The split only works if the workflow hands the shard
to Playwright, if each shard uploads its artifacts under its own name, and if
every matrix still asks for both halves: a single shard would silently run half
the suite and still report green.

See ``.github/workflows/e2e-tests.yml`` and
``tests/playwright/playwright.config.js``.
"""

import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "e2e-tests.yml"
BUILD = ROOT / ".github" / "workflows" / "build.yml"
CONFIG = ROOT / "tests" / "playwright" / "playwright.config.js"
SHARD_TEST = ROOT / "tests" / "playwright" / "test-shard.js"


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
    assert set(inputs) == {"python", "project", "shard", "shards"}
    # Empty means the whole suite, which is what a local or manual run gets.
    assert inputs["shard"]["type"] == "string"
    assert inputs["shard"]["default"] == ""
    assert inputs["shards"]["default"] == ""


def test_the_shard_reaches_playwright_through_the_environment():
    # GitHub expressions have no string replace, so current and total are
    # separate inputs and only the format call joins them.
    assert _workflow()["jobs"]["e2e"]["env"]["PLAYWRIGHT_SHARD"] == (
        "${{ inputs.shard && format('{0}/{1}', inputs.shard, inputs.shards) || '' }}"
    )
    config = CONFIG.read_text(encoding="utf-8")
    assert "PLAYWRIGHT_SHARD" in config
    # The parsed shard is handed to Playwright, which splits whole spec files
    # between shards so a spec never runs in two of them at once.
    assert "...(shard ? {shard} : {})" in config


def test_an_empty_shard_is_the_whole_suite():
    config = CONFIG.read_text(encoding="utf-8")
    assert 'require("./shard")' in config
    assert "parseShard(process.env.PLAYWRIGHT_SHARD)" in config


def test_the_shard_parser_accepts_valid_shards_and_rejects_the_rest():
    # The parser lives in its own module so this runs without the Playwright
    # package; a malformed shard must throw instead of selecting no tests.
    node = shutil.which("node")
    assert node is not None, "node is required to test the Playwright shard parser"
    result = subprocess.run(
        [node, str(SHARD_TEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_each_shard_names_its_own_job_and_artifacts():
    job = _workflow()["jobs"]["e2e"]
    assert "inputs.shard" in job["name"]
    suffix = _e2e_step()["with"]["suffix"]
    # upload-artifact refuses two artifacts with one name in a run, so the shard
    # has to change the suffix, and a slash is not allowed in an artifact name.
    assert "format('-shard{0}of{1}', inputs.shard, inputs.shards)" in suffix
    assert "/" not in suffix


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
        assert matrix["shard"] == ["1", "2"], name
        assert job["with"]["shard"] == "${{ matrix.shard }}", name
        assert job["with"]["shards"] == "2", name
