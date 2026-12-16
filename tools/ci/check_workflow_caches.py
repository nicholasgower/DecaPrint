#!/usr/bin/env python3
"""Ensure every workflow caches the dependency downloads it performs.

The unit suite runs this check on every workflow under ``.github/workflows``,
including workflows added later. A job that runs pip, npm, Cargo, rustup, prek
or a Docker build must restore a matching cache before the step that downloads
dependencies. The cache action must come before the download step; restoring a
cache afterwards downloads everything again.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

CACHE_ACTION = re.compile(r"^actions/cache(?:/(?:restore|save))?@")
SETUP_PYTHON = re.compile(r"^actions/setup-python@")
SETUP_NODE = re.compile(r"^actions/setup-node@")
RUST_CACHE = re.compile(r"^Swatinem/rust-cache@")
BUILD_DIST = re.compile(r"^OctoPrint/actions/build-dist@")
E2E_ACTION = re.compile(r"^OctoPrint/actions/e2e@")
CIBUILDWHEEL = re.compile(r"^pypa/cibuildwheel@")
CARGO_DENY_ACTION = re.compile(r"^EmbarkStudios/cargo-deny-action@")
DOCKER_BUILD_PUSH = re.compile(r"^docker/build-push-action@")

PIP_COMMAND = re.compile(
    r"\b(?:pip3?|python(?:\d+(?:\.\d+)?)?\s+-m\s+pip)\s+"
    r"(?P<subcommand>install|wheel|download)\b(?P<args>[^\n]*)"
)
NPM_COMMAND = re.compile(r"\b(?:npm\s+(?:ci|install|i|x)\b|npx\b)")
CARGO_COMMAND = re.compile(
    r"\b(?:cargo\s+(?:test|check|build|run|install|clippy|fmt|fetch|metadata|"
    r"deny|audit|update)\b|cargo-deny\b)"
)
RUSTUP_COMMAND = re.compile(r"\brustup\s+(?:target|toolchain|install|show|default)\b")
PREK_COMMAND = re.compile(r"\b(?:prek|pre-commit)\s+(?:run|install|autoupdate)\b")
DOCKER_BUILD_COMMAND = re.compile(r"\bdocker\s+buildx?\s+build\b")

PIP_WHEEL_VARIABLE = re.compile(r"\$\{?\w*(?:wheel|whl)\w*\}?", re.IGNORECASE)
PIP_EDITABLE_SOURCE = re.compile(
    r"(?:^|\s)(?:-e|--editable)(?:\s+|=)(?:\.|[\"']?\.[\[/])"
)
PIP_DOT_SOURCE = re.compile(r"(?:^|\s)\.(?:\[[^\]]*\])?(?=\s|$|&|;)")
PIP_RELATIVE_SOURCE = re.compile(r"(?:^|\s)\./")
PIP_INSTALLABLE_VARIABLE = re.compile(r"\$\{?INSTALLABLE\}?")
PIP_ARCHIVE_SOURCE = re.compile(r"https?://\S+\.(?:zip|tar\.gz|tgz)\b", re.IGNORECASE)

CATEGORY_LABELS = {
    "pip": "pip",
    "npm": "npm",
    "cargo": "Cargo",
    "rustup": "rustup",
    "prek": "prek hook",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(_text(item) for item in value)
    return str(value)


def _normalized_script(value: Any) -> str:
    return _text(value).replace("\\\n", " ")


def _pip_installs_from_source(script: str) -> bool:
    for match in PIP_COMMAND.finditer(script):
        args = match.group("args")
        if PIP_WHEEL_VARIABLE.search(args):
            continue
        if re.search(r"\.whl\b", args, re.IGNORECASE):
            continue
        url = re.search(r"https?://\S+", args)
        if url and not PIP_ARCHIVE_SOURCE.search(url.group(0)):
            continue
        if (
            PIP_EDITABLE_SOURCE.search(args)
            or PIP_DOT_SOURCE.search(args)
            or PIP_RELATIVE_SOURCE.search(args)
            or PIP_INSTALLABLE_VARIABLE.search(args)
            or PIP_ARCHIVE_SOURCE.search(args)
            or "git+" in args
        ):
            return True
    return False


def _native_build_disabled(job: dict[str, Any], step: dict[str, Any]) -> bool:
    for env in (job.get("env") or {}, step.get("env") or {}):
        if not isinstance(env, dict):
            continue
        value = env.get("OCTOPRINT_BUILD_NATIVE")
        if value is not None and str(value).strip().strip("\"'") == "0":
            return True
    return False


def _step_label(step: dict[str, Any], index: int) -> str:
    name = step.get("name")
    if name:
        return f"step {index + 1} ({name})"
    uses = step.get("uses")
    if uses:
        return f"step {index + 1} ({uses})"
    return f"step {index + 1}"


def _cache_providers(steps: list[Any]) -> dict[str, list[int]]:
    providers: dict[str, list[int]] = {name: [] for name in CATEGORY_LABELS}
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        uses = _text(step.get("uses"))
        with_ = step.get("with") or {}
        if not isinstance(with_, dict):
            with_ = {}
        if CACHE_ACTION.match(uses):
            path = _text(with_.get("path")).lower()
            if "pip" in path:
                providers["pip"].append(index)
            if "npm" in path:
                providers["npm"].append(index)
            if "cargo" in path:
                providers["cargo"].append(index)
            if "rustup" in path:
                providers["rustup"].append(index)
            if "prek" in path or "pre-commit" in path:
                providers["prek"].append(index)
        if SETUP_PYTHON.match(uses) and str(with_.get("cache", "")).lower() == "pip":
            providers["pip"].append(index)
        if SETUP_NODE.match(uses) and str(with_.get("cache", "")).lower() == "npm":
            providers["npm"].append(index)
        if RUST_CACHE.match(uses):
            providers["cargo"].append(index)
    return providers


def _requirements(job: dict[str, Any], steps: list[Any]) -> dict[str, tuple[int, str]]:
    requirements: dict[str, tuple[int, str]] = {}

    def require(category: str, step: dict[str, Any], index: int) -> None:
        if category not in requirements:
            requirements[category] = (index, _step_label(step, index))

    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        uses = _text(step.get("uses"))
        script = _normalized_script(step.get("run"))
        env = step.get("env") or {}
        if not isinstance(env, dict):
            env = {}
        external_text = " ".join(_text(value) for value in env.values())

        if BUILD_DIST.match(uses):
            require("pip", step, index)
            if not _native_build_disabled(job, step):
                require("cargo", step, index)
                require("rustup", step, index)
        if E2E_ACTION.match(uses):
            require("pip", step, index)
            require("npm", step, index)
        if CIBUILDWHEEL.match(uses):
            require("pip", step, index)
            require("cargo", step, index)
            require("rustup", step, index)
        if CARGO_DENY_ACTION.match(uses):
            require("cargo", step, index)
            require("rustup", step, index)

        pip_match = PIP_COMMAND.search(script)
        if pip_match:
            require("pip", step, index)
            if not _native_build_disabled(job, step) and _pip_installs_from_source(
                script
            ):
                require("cargo", step, index)
                require("rustup", step, index)
        if NPM_COMMAND.search(script):
            require("npm", step, index)
        if CARGO_COMMAND.search(script):
            require("cargo", step, index)
            require("rustup", step, index)
        if RUSTUP_COMMAND.search(script) or RUSTUP_COMMAND.search(external_text):
            require("rustup", step, index)
        if PREK_COMMAND.search(script):
            require("prek", step, index)
            # The repository hooks install hook environments and run cargo
            # fmt/clippy, so they download pip, prek and Cargo dependencies.
            require("pip", step, index)
            require("cargo", step, index)
            require("rustup", step, index)

    return requirements


def _check_docker_builds(workflow: str, job_name: str, steps: list[Any]) -> list[str]:
    errors: list[str] = []
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        uses = _text(step.get("uses"))
        script = _normalized_script(step.get("run"))
        if DOCKER_BUILD_PUSH.match(uses):
            with_ = step.get("with") or {}
            if not isinstance(with_, dict):
                with_ = {}
            missing = [
                key
                for key in ("cache-from", "cache-to")
                if not _text(with_.get(key)).strip()
            ]
            if missing:
                errors.append(
                    f"{workflow}:{job_name}: {_step_label(step, index)} "
                    f"Docker build needs {' and '.join(missing)}"
                )
        elif DOCKER_BUILD_COMMAND.search(script):
            if "--cache-from" not in script or "--cache-to" not in script:
                errors.append(
                    f"{workflow}:{job_name}: {_step_label(step, index)} "
                    "Docker build needs --cache-from and --cache-to"
                )
    return errors


def check_workflow(path: Path) -> list[str]:
    """Return the cache problems in one workflow file."""
    errors: list[str] = []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [f"{path.name}: invalid YAML: {exc}"]
    if not isinstance(data, dict):
        return []
    jobs = data.get("jobs")
    if not isinstance(jobs, dict):
        return []

    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        steps = job.get("steps")
        if not isinstance(steps, list):
            continue
        errors.extend(_check_docker_builds(path.name, str(job_name), steps))
        requirements = _requirements(job, steps)
        providers = _cache_providers(steps)
        for category, (required_at, label) in sorted(requirements.items()):
            if any(index < required_at for index in providers[category]):
                continue
            errors.append(
                f"{path.name}:{job_name}: {label} downloads "
                f"{CATEGORY_LABELS[category]} dependencies without restoring "
                f"their cache before it runs"
            )
    return errors


def check_workflows(workflows_dir: Path) -> list[str]:
    """Return the cache problems in every workflow under ``workflows_dir``."""
    errors: list[str] = []
    for path in sorted(workflows_dir.glob("*.y*ml")):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        errors.extend(check_workflow(path))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workflows",
        type=Path,
        nargs="?",
        default=Path(".github/workflows"),
        help="workflow directory (default: .github/workflows)",
    )
    args = parser.parse_args(argv)
    errors = check_workflows(args.workflows)
    if errors:
        print("Workflow dependency caching issues:", *errors, sep="\n- ", file=sys.stderr)
        return 1
    print("All workflows cache their dependency downloads.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
