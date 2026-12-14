import importlib.metadata
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import tomllib

ROOT = Path(__file__).parents[3]
PLUGIN = ROOT / "src" / "octoprint" / "plugins" / "softwareupdate" / "switch_plugin"
DISTRIBUTION = ROOT / "standalone" / "decaprint_switch"
PACKAGE = DISTRIBUTION / "src" / "octoprint_decaprintswitch"
CHECKER = ROOT / "tools" / "ci" / "check_switch_plugin_wheel.py"

FILES = (
    "__init__.py",
    "templates/decaprint_switch_settings.jinja2",
    "static/js/decaprint_switch.js",
)


@pytest.mark.parametrize("relative", FILES)
def test_distribution_copy_is_identical_to_the_plugin(relative):
    assert (PACKAGE / relative).read_bytes() == (PLUGIN / relative).read_bytes()


def test_distribution_registers_the_plugin_and_ships_its_assets():
    project = tomllib.loads((DISTRIBUTION / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["entry-points"]["octoprint.plugin"] == {
        "decaprint_switch": "octoprint_decaprintswitch"
    }
    assert project["tool"]["setuptools"]["package-data"] == {
        "octoprint_decaprintswitch": ["templates/*", "static/js/*"]
    }


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_switch_plugin_wheel", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build_wheel(tmp_path):
    for module in ("pip", "setuptools", "wheel"):
        if importlib.util.find_spec(module) is None:
            pytest.skip(f"{module} is not available to build the wheel")
    try:
        setuptools_major = int(importlib.metadata.version("setuptools").split(".")[0])
    except (importlib.metadata.PackageNotFoundError, ValueError) as exc:
        pytest.skip(f"setuptools is not usable to build the wheel: {exc}")
    if setuptools_major < 80:
        pytest.skip("setuptools>=80 is needed to build the wheel")

    source = tmp_path / "source"
    shutil.copytree(
        DISTRIBUTION,
        source,
        ignore=shutil.ignore_patterns("build", "dist", "*.egg-info", "__pycache__"),
    )
    wheel_dir = tmp_path / "wheel"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            str(source),
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(wheel_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    wheels = list(wheel_dir.glob("*.whl"))
    assert len(wheels) == 1
    return wheels[0]


def test_built_wheel_ships_the_plugin_assets_and_metadata(tmp_path):
    wheel = _build_wheel(tmp_path)

    errors = _load_checker().verify_wheel(wheel)

    assert errors == []
