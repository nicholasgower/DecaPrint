"""The native wheel jobs live in one reusable workflow.

`build.yml` calls it for pull requests, mainline and releases; `nightly-build.yml`
calls it without macOS. Both callers are pinned here, so a change to the split
cannot quietly start building macOS wheels on every pull request, and the
nightly cannot silently lose a platform.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "native-wheels.yml"
BUILD = ROOT / ".github" / "workflows" / "build.yml"
NIGHTLY = ROOT / ".github" / "workflows" / "nightly-build.yml"

NON_MACOS = {
    "linux-x86_64",
    "linux-i686",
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


def test_it_exposes_the_macos_switch_and_a_ref():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    inputs = _workflow()[True]["workflow_call"]["inputs"]
    assert inputs["macos"]["type"] == "boolean"
    assert inputs["macos"]["default"] is True
    assert inputs["ref"]["type"] == "string"
    assert inputs["ref"]["default"] == ""


def test_the_wheel_job_has_every_platform_but_macos():
    entries = _workflow()["jobs"]["wheels"]["strategy"]["matrix"]["include"]
    assert {entry["name"] for entry in entries} == NON_MACOS


def test_the_macos_job_follows_the_switch():
    job = _workflow()["jobs"]["macos"]
    # A job-level condition, because it is evaluated before the matrix and the
    # caller's boolean is what keeps the macOS runners idle.
    assert job["if"] == "inputs.macos"
    assert {entry["name"] for entry in job["strategy"]["matrix"]["include"]} == {
        "macos-x86_64",
        "macos-arm64",
    }


def test_macos_sets_the_deployment_target_in_the_build_environment():
    # cibuildwheel only reads it from the build environment; a CIBW_* option
    # for it does not exist and was silently ignored, which left the build at
    # 10.9 while rustc emits a 10.12 minimum and delocate refused the wheel.
    configure = next(
        step
        for step in _workflow()["jobs"]["macos"]["steps"]
        if step.get("name") == "🏗 Configure the build"
    )
    assert "CIBW_ENVIRONMENT_MACOS=MACOSX_DEPLOYMENT_TARGET=" in configure["run"]


def test_linux_before_all_exports_rustup_and_installs_curl_only_when_missing():
    # The i686 manylinux image ships curl, and its dnf repositories point at a
    # vault host that does not always resolve. The rustup installer also drops
    # its binaries in ~/.cargo/bin without touching the shell that ran it, so
    # the PATH export has to come first.
    build = next(
        step
        for step in _workflow()["jobs"]["wheels"]["steps"]
        if step.get("uses", "").startswith("pypa/cibuildwheel")
    )
    before_all = build["env"]["CIBW_BEFORE_ALL_LINUX"]
    assert before_all.startswith('export PATH="$HOME/.cargo/bin:$PATH"')
    assert "if ! command -v curl" in before_all
    # The i686 image cannot resolve; public resolvers are tried, and the
    # download is checked through curl because an empty `curl | sh` exits 0.
    assert "nameserver 1.1.1.1" in before_all
    assert "for attempt in 1 2 3" in before_all


def test_the_i686_container_uses_host_networking():
    # The 386 container cannot reach anything over the bridge - DNS and direct
    # connections both fail - so nothing can be installed inside it. Host
    # networking shares the runner's, which works.
    entries = _workflow()["jobs"]["wheels"]["strategy"]["matrix"]["include"]
    i686 = next(entry for entry in entries if entry["name"] == "linux-i686")
    assert "--network=host" in i686["container_engine"]

    configure = next(
        step
        for step in _workflow()["jobs"]["wheels"]["steps"]
        if step.get("name") == "🏗 Configure the build"
    )
    assert "CIBW_CONTAINER_ENGINE=" in configure["run"]


def test_pull_requests_do_not_ask_for_macos():
    job = _workflow(BUILD)["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    assert job["with"]["macos"] == "${{ github.event_name != 'pull_request' }}"


def test_the_nightly_ships_every_platform_but_macos():
    job = _workflow(NIGHTLY)["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    assert job["with"]["macos"] is False
    # A manual nightly run still builds dev, like the distribution job.
    assert job["with"]["ref"] == "dev"


def test_the_wheel_builds_use_no_secret():
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
    assert _workflow()["permissions"] == {"contents": "read"}
