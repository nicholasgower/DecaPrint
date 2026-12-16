"""Every workflow must cache the dependencies it downloads.

The guard scans all workflow files, so a workflow added later is covered too.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ci" / "check_workflow_caches.py"
ZIZMOR = ROOT / ".github" / "zizmor.yml"


def _tool():
    spec = importlib.util.spec_from_file_location("check_workflow_caches", TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_every_workflow_caches_its_dependency_downloads():
    errors = _tool().check_workflows(ROOT / ".github" / "workflows")
    assert errors == []


def _write(tmp_path, text):
    workflow = tmp_path / "new.yml"
    workflow.write_text(text, encoding="utf-8")
    return workflow


def test_uncached_downloads_in_a_new_workflow_are_reported(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: New workflow
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - name: Install everything
        run: |
          pip install -e .
          npm ci
          cargo test --locked
          rustup target add wasm32-unknown-unknown
          prek run --all-files
""",
    )
    tool = _tool()
    errors = tool.check_workflow(workflow)
    assert len(errors) == 5
    for category in ("pip", "npm", "Cargo", "rustup", "prek hook"):
        assert any(f"downloads {category} dependencies" in error for error in errors)


def test_caches_after_the_download_do_not_count(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: Late cache
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: pip install -e .
      - uses: actions/setup-python@v7
        with:
          cache: pip
          cache-dependency-path: pyproject.toml
""",
    )
    errors = _tool().check_workflow(workflow)
    assert any("downloads pip dependencies" in error for error in errors)
    assert any("downloads Cargo dependencies" in error for error in errors)


def test_setup_actions_and_cache_steps_satisfy_the_guard(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: Cached workflow
jobs:
  test:
    runs-on: ubuntu-latest
    env:
      OCTOPRINT_BUILD_NATIVE: "0"
    steps:
      - uses: actions/setup-python@v7
        with:
          cache: pip
          cache-dependency-path: pyproject.toml
      - uses: actions/setup-node@v5
        with:
          cache: npm
          cache-dependency-path: package-lock.json
      - uses: actions/cache@v6
        with:
          path: |
            ~/.cargo/registry
            ~/.rustup
          key: deps
      - uses: actions/cache@v6
        with:
          path: "~/.cache/prek"
          key: prek
      - run: |
          pip install -e .
          npm ci
          cargo test --locked
          prek run --all-files
""",
    )
    assert _tool().check_workflow(workflow) == []


def test_native_builds_disabled_do_not_need_cargo_caches(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: Pure Python build
jobs:
  build:
    runs-on: ubuntu-latest
    env:
      OCTOPRINT_BUILD_NATIVE: "0"
    steps:
      - uses: actions/setup-python@v7
        with:
          cache: pip
          cache-dependency-path: pyproject.toml
      - uses: OctoPrint/actions/build-dist@main
        with:
          artifact: dist
""",
    )
    assert _tool().check_workflow(workflow) == []


def test_source_installs_without_native_disabled_need_cargo_caches(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: Source build
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v7
        with:
          cache: pip
          cache-dependency-path: pyproject.toml
      - uses: OctoPrint/actions/build-dist@main
""",
    )
    errors = _tool().check_workflow(workflow)
    assert any("downloads Cargo dependencies" in error for error in errors)
    assert any("downloads rustup dependencies" in error for error in errors)


def test_the_release_workflow_cache_ignore_is_documented():
    config = yaml.safe_load(ZIZMOR.read_text(encoding="utf-8"))
    assert "build.yml" in config["rules"]["cache-poisoning"]["ignore"]
    assert "V95" in ZIZMOR.read_text(encoding="utf-8")


def test_docker_builds_need_layer_caches(tmp_path):
    workflow = _write(
        tmp_path,
        """
name: Docker build
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: docker/build-push-action@v7
        with:
          push: false
""",
    )
    errors = _tool().check_workflow(workflow)
    assert len(errors) == 1
    assert "cache-from and cache-to" in errors[0]
