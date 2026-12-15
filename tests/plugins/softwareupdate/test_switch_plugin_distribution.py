import ast
import importlib.metadata
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import tomllib

ROOT = Path(__file__).parents[3]
PLUGIN = ROOT / "src" / "octoprint" / "plugins" / "softwareupdate" / "switch_plugin"
SOURCES = ROOT / "src" / "octoprint" / "plugins" / "softwareupdate" / "sources.py"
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


def _project():
    return tomllib.loads((DISTRIBUTION / "pyproject.toml").read_text(encoding="utf-8"))


def _module_constants(path, prefix=""):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id.startswith(prefix)
        ):
            try:
                constants[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                pass
    return constants


def _plugin_metadata(path):
    return _module_constants(path, "__plugin_")


def test_distribution_registers_the_plugin_and_ships_its_assets():
    project = _project()

    assert project["project"]["entry-points"]["octoprint.plugin"] == {
        "decaprint_switch": "octoprint_decaprintswitch"
    }
    assert project["tool"]["setuptools"]["package-data"] == {
        "octoprint_decaprintswitch": ["templates/*", "static/js/*"]
    }


def test_versions_and_identifiers_stay_in_sync():
    project = _project()["project"]
    standalone = _plugin_metadata(PACKAGE / "__init__.py")
    in_tree = _plugin_metadata(PLUGIN / "__init__.py")
    sources = _module_constants(SOURCES, "SWITCH_PLUGIN_")

    version = project["version"]
    assert standalone["__plugin_version__"] == version
    assert in_tree["__plugin_version__"] == version
    assert sources["SWITCH_PLUGIN_VERSION"] == version
    assert project["entry-points"]["octoprint.plugin"] == {
        sources["SWITCH_PLUGIN_KEY"]: "octoprint_decaprintswitch"
    }


def test_distribution_metadata_matches_plugin_and_readme():
    project = _project()["project"]
    plugin = _plugin_metadata(PACKAGE / "__init__.py")
    readme = (DISTRIBUTION / "README.md").read_text(encoding="utf-8")

    assert project["name"] == "OctoPrint-" + plugin["__plugin_name__"].replace(" ", "")
    assert project["description"] == plugin["__plugin_description__"]
    assert re.sub(r"\s+", "", project["requires-python"]) == re.sub(
        r"\s+", "", plugin["__plugin_pythoncompat__"]
    )
    min_python = re.search(r">=\s*(\d+\.\d+)", project["requires-python"])
    assert min_python is not None
    assert readme.startswith(f"# {project['name']}\n")
    assert f"Python {min_python.group(1)}" in readme
    assert project["license"] in readme
    wheel_name = (
        f"{re.sub(r'[-_.]+', '_', project['name']).lower()}-"
        f"{project['version']}-py3-none-any.whl"
    )
    assert wheel_name in readme
    assert f"pip install dist/{wheel_name}" in readme


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_switch_plugin_wheel", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build_wheel(tmp_path):
    versions = {}
    for distribution in ("pip", "setuptools", "wheel"):
        try:
            versions[distribution] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            pytest.skip(f"{distribution} is not available to build the wheel")
    try:
        setuptools_major = int(versions["setuptools"].split(".")[0])
    except ValueError:
        pytest.skip("setuptools version is not usable to build the wheel")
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
