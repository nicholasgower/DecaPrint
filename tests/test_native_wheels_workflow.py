"""The native wheel jobs live in one reusable workflow.

`build.yml` calls it for pull requests, mainline and releases, and
`nightly-build.yml` calls it for the nightly release. Both callers are pinned
here, so a change to the split cannot quietly add a platform the release does
not build, or drop one from the nightly.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "native-wheels.yml"
BUILD = ROOT / ".github" / "workflows" / "build.yml"
NIGHTLY = ROOT / ".github" / "workflows" / "nightly-build.yml"

PLATFORMS = {
    "linux-x86_64",
    "linux-aarch64",
    "linux-armv7l",
    "linux-musl-x86_64",
    "linux-musl-aarch64",
    "windows-amd64",
    "windows-x86",
    "windows-arm64",
}


def _workflow(path=WORKFLOW):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_it_takes_a_ref_and_nothing_else():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    inputs = _workflow()[True]["workflow_call"]["inputs"]
    assert set(inputs) == {"ref"}
    assert inputs["ref"]["type"] == "string"
    assert inputs["ref"]["default"] == ""


def test_the_wheel_job_has_every_platform():
    entries = _workflow()["jobs"]["wheels"]["strategy"]["matrix"]["include"]
    assert {entry["name"] for entry in entries} == PLATFORMS


def test_there_is_no_macos_job():
    # macOS has no native wheel: it installs the universal py3-none-any wheel and
    # runs the Python backend, and macOS runners are scarce.
    assert set(_workflow()["jobs"]) == {"wheels"}


def test_linux_before_all_exports_rustup_and_installs_curl_only_when_missing():
    # The rustup installer drops its binaries in ~/.cargo/bin without touching
    # the shell that ran it, so the PATH export has to come first, and the
    # download is checked through curl because an empty `curl | sh` exits 0.
    build = next(
        step
        for step in _workflow()["jobs"]["wheels"]["steps"]
        if step.get("uses", "").startswith("pypa/cibuildwheel")
    )
    before_all = build["env"]["CIBW_BEFORE_ALL_LINUX"]
    assert before_all.startswith('export PATH="$HOME/.cargo/bin:$PATH"')
    assert "if ! command -v curl" in before_all
    assert "for attempt in 1 2 3" in before_all


def test_pull_requests_call_it_without_arguments():
    job = _workflow(BUILD)["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    assert "with" not in job


def test_the_nightly_builds_the_same_wheels():
    job = _workflow(NIGHTLY)["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    # A manual nightly run still builds dev, like the distribution job.
    assert job["with"] == {"ref": "dev"}


def test_the_wheel_builds_use_no_secret():
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
    assert _workflow()["permissions"] == {"contents": "read"}
