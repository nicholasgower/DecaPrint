"""The native wheel jobs live in one reusable workflow.

`build.yml` calls it twice on a pull request, once for the three core wheels the
installation tests wait for and once for the slow extra group, which it skips
when the native build did not change; `nightly-build.yml` calls it for the
nightly release and asks for every wheel. Both callers are pinned here, so a
change to the split cannot quietly add a platform the release does not build,
drop one from the nightly, or put the QEMU wheel back in front of the
installation tests.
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


def test_it_takes_a_ref_and_a_group():
    # PyYAML reads the YAML 1.1 ``on`` key as the boolean True.
    inputs = _workflow()[True]["workflow_call"]["inputs"]
    assert set(inputs) == {"ref", "group"}
    assert inputs["ref"]["type"] == "string"
    assert inputs["ref"]["default"] == ""
    # Without a group the caller gets every wheel, which is what the nightly and
    # the release build rely on.
    assert inputs["group"]["type"] == "string"
    assert inputs["group"]["default"] == "all"


def test_the_wheel_job_has_every_platform():
    entries = _workflow()["jobs"]["wheels"]["strategy"]["matrix"]["include"]
    assert {entry["name"] for entry in entries} == PLATFORMS


def test_the_wheels_are_split_into_a_core_and_an_extra_group():
    # The installation tests wait for the core group, so it has to stay the one
    # wheel per OS and architecture they can install. The slow QEMU build and the
    # cross-compiled wheels are the extra group.
    entries = _workflow()["jobs"]["wheels"]["strategy"]["matrix"]["include"]
    groups = {entry["name"]: entry["group"] for entry in entries}
    core = {"linux-x86_64", "linux-aarch64", "windows-amd64"}
    assert {name for name, group in groups.items() if group == "core"} == core
    assert {name for name, group in groups.items() if group == "extra"} == (
        PLATFORMS - core
    )
    assert set(groups.values()) == {"core", "extra"}


def test_a_named_group_skips_the_other_wheels():
    wheels = _workflow()["jobs"]["wheels"]
    # The matrix context is not available in a job-level `if`, so the gate is an
    # environment value that every step tests; the entries of the other group
    # still create jobs, run no step, upload nothing and finish green as no-ops.
    assert wheels["env"]["WHEEL_BUILD"] == (
        "${{ inputs.group == 'all' || matrix.group == inputs.group }}"
    )
    for step in wheels["steps"]:
        assert "env.WHEEL_BUILD == 'true'" in step["if"], (
            step.get("name") or (step["uses"])
        )


def test_there_is_no_macos_job():
    # macOS has no native wheel: it installs the universal py3-none-any wheel and
    # runs the Python backend, and macOS runners are scarce.
    assert set(_workflow()["jobs"]) == {"wheels"}


def test_linux_before_all_exports_rustup_and_installs_curl_only_when_missing():
    # The rustup installer drops its binaries in $CARGO_HOME/bin without
    # touching the shell that ran it, so the export has to come first. The
    # download is skipped when the mounted cache already has cargo, and is
    # checked through curl because an empty `curl | sh` exits 0.
    build = next(
        step
        for step in _workflow()["jobs"]["wheels"]["steps"]
        if step.get("uses", "").startswith("pypa/cibuildwheel")
    )
    before_all = build["env"]["CIBW_BEFORE_ALL_LINUX"]
    assert before_all.startswith(
        'export CARGO_HOME="/host${{ runner.temp }}/cibuildwheel-cache/cargo"'
    )
    assert 'export PATH="$CARGO_HOME/bin:$PATH"' in before_all
    assert 'if [ ! -x "$CARGO_HOME/bin/cargo" ]' in before_all
    assert "if ! command -v curl" in before_all
    assert "for attempt in 1 2 3" in before_all


def test_every_wheel_job_caches_its_downloads_before_building():
    steps = _workflow()["jobs"]["wheels"]["steps"]
    cache_steps = [
        (index, step)
        for index, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/cache@")
    ]
    assert len(cache_steps) == 2
    build_index = next(
        index
        for index, step in enumerate(steps)
        if step.get("uses", "").startswith("pypa/cibuildwheel")
    )
    for index, step in cache_steps:
        assert index < build_index
        assert "env.WHEEL_BUILD == 'true'" in step["if"]
        assert "matrix.pr" in step["if"]
        paths = step["with"]["path"].lower()
        for expected in ("pip", "cargo", "rustup"):
            assert expected in paths, expected


def test_a_pull_request_builds_the_core_wheels():
    core = _workflow(BUILD)["jobs"]["native-wheels-core"]
    assert core["uses"] == "./.github/workflows/native-wheels.yml"
    assert core["with"] == {"group": "core"}


def test_the_extra_wheels_run_only_on_a_native_change_for_a_pull_request():
    jobs = _workflow(BUILD)["jobs"]
    extra = jobs["native-wheels-extra"]
    assert extra["uses"] == "./.github/workflows/native-wheels.yml"
    assert extra["with"] == {"group": "extra"}
    assert extra["needs"] == ["native-changes"]
    condition = extra["if"]
    assert condition.startswith("needs.native-changes.outputs.changed == 'true'")
    # A compilation PR gets the full mainline matrix even when it does not
    # touch the native build.
    assert "startsWith(github.head_ref, 'compilation/')" in condition
    assert "contains(github.event.pull_request.labels.*.name, 'compilation')" in condition

    # The change detection has to name every input of the native build, and it
    # has to build the extra wheels on the events that are not a pull request.
    step = next(
        step for step in jobs["native-changes"]["steps"] if step.get("id") == "diff"
    )
    run = step["run"]
    assert 'if [ "$EVENT_NAME" != "pull_request" ]' in run
    # The base ref and base SHA reach the shell through the environment, not
    # through a template expansion inside the script, and the base is fetched
    # explicitly rather than trusting origin/<base> from checkout.
    assert step["env"] == {
        "EVENT_NAME": "${{ github.event_name }}",
        "BASE_REF": "${{ github.event.pull_request.base.ref }}",
        "BASE_SHA": "${{ github.event.pull_request.base.sha }}",
    }
    assert "${{" not in run
    assert "git fetch" in run
    assert 'origin "$BASE_SHA"' in run
    assert "refs/heads/${BASE_REF}:refs/remotes/origin/${BASE_REF}" in run
    assert 'git diff --name-only "${base}...HEAD"' in run
    # A base or diff that cannot be resolved has to build the wheels rather than
    # skip them.
    assert "no diff against the pull request base" in run
    assert "building the extra wheels" in run
    for path in (
        "rust/",
        "src/octoprint_setuptools/",
        r"setup\.py",
        r"pyproject\.toml",
        r"MANIFEST\.in",
        r"\.github/workflows/native-wheels\.yml",
    ):
        assert path in run, path


def test_the_installation_tests_wait_only_for_the_core_wheels():
    # This is the point of the split: the install jobs used to wait for the QEMU
    # armv7l wheel, which takes longer than the whole rest of the run.
    jobs = _workflow(BUILD)["jobs"]
    installs = {name: job for name, job in jobs.items() if name.endswith("-install")}
    assert installs
    for name, job in installs.items():
        assert "native-wheels-core" in job["needs"], name
        assert "native-wheels-extra" not in job["needs"], name


def test_the_release_publishes_every_wheel():
    needs = _workflow(BUILD)["jobs"]["publish-on-release"]["needs"]
    assert "native-wheels-core" in needs
    assert "native-wheels-extra" in needs


def test_the_nightly_builds_the_same_wheels():
    job = _workflow(NIGHTLY)["jobs"]["native-wheels"]
    assert job["uses"] == "./.github/workflows/native-wheels.yml"
    # A manual nightly run still builds dev, like the distribution job, and an
    # unset group builds all eight.
    assert job["with"] == {"ref": "dev"}


def test_the_wheel_builds_use_no_secret():
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
    assert _workflow()["permissions"] == {"contents": "read"}
