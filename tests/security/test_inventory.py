"""Tests for the security surface inventory generator.

The script lives under ``tools/``, which is not a package, so it is loaded by
file path. Every fixture builds a small tree under ``tmp_path``; the real
checkout is never scanned and OctoPrint is never imported.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = REPO_ROOT / "tools" / "security" / "inventory.py"


@pytest.fixture(scope="module")
def inventory() -> ModuleType:
    spec = importlib.util.spec_from_file_location("security_inventory", INVENTORY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    """A miniature checkout with one of each surface the inventory reports."""
    package = tmp_path / "src" / "octoprint"

    (package / "zeta").mkdir(parents=True)
    (package / "zeta" / "routes.py").write_text(
        '@api.route("/zeta")\ndef zeta_route():\n    return None\n',
        encoding="utf-8",
    )

    (package / "alpha").mkdir(parents=True)
    (package / "alpha" / "routes.py").write_text(
        "import subprocess\n"
        "\n"
        "from flask import request\n"
        "\n"
        "from octoprint.access.permissions import Permissions\n"
        "from octoprint.server.api import api\n"
        "\n"
        "\n"
        '@api.route("/alpha/open", methods=["GET"])\n'
        "def open_route():\n"
        '    return "ok"\n'
        "\n"
        "\n"
        '@api.route("/alpha/closed", methods=["POST"])\n'
        "@Permissions.ADMIN.require(403)\n"
        "def closed_route():\n"
        '    request.files["file"].save("/tmp/upload.bin")\n'
        '    subprocess.run(["true"], shell=True)\n'
        "    handler = UploadStorageFallbackHandler()\n"
        '    suffix = settings.get(["server", "uploads", "nameSuffix"])\n'
        "\n"
        "\n"
        '@api.route("/alpha/body", methods=["GET"])\n'
        "def body_route():\n"
        "    if not Permissions.SETTINGS.can():\n"
        "        return None\n"
        "    return None\n"
        "\n"
        "\n"
        '@api.route("/alpha/permission", methods=["GET"])\n'
        "def permission_route():\n"
        "    if not current_user.has_permission(Permissions.ADMIN):\n"
        "        return None\n"
        "    return None\n",
        encoding="utf-8",
    )

    templates = package / "templates"
    templates.mkdir()
    (templates / "demo.jinja2").write_text(
        '<div data-bind="html: summary">{{ summary|safe }}</div>\n',
        encoding="utf-8",
    )

    scripts = package / "static" / "js" / "app"
    scripts.mkdir(parents=True)
    (scripts / "demo.js").write_text(
        'document.getElementById("x").innerHTML = value;\n',
        encoding="utf-8",
    )

    return tmp_path


def test_routes_report_permission_checks(inventory, tree):
    routes = {row.cells[0]: row for row in inventory.collect(tree)["Routes"]}

    assert set(routes) == {
        "`/alpha/body`",
        "`/alpha/closed`",
        "`/alpha/open`",
        "`/alpha/permission`",
        "`/zeta`",
    }
    assert routes["`/alpha/open`"].cells[3] == "NONE"
    assert routes["`/alpha/body`"].cells[3] == "body: Permissions.SETTINGS.can()"
    assert (
        routes["`/alpha/permission`"].cells[3]
        == "body: current_user.has_permission(Permissions.ADMIN)"
    )
    assert "Permissions.ADMIN.require(403)" in routes["`/alpha/closed`"].cells[3]
    assert routes["`/alpha/closed`"].cells[1] == "POST"
    assert routes["`/zeta`"].cells[1] == "?"


def test_shell_upload_and_escaping_are_detected(inventory, tree):
    sections = inventory.collect(tree)

    shell = sections["Shell and subprocess calls"]
    assert [(row.cells[0], row.cells[1]) for row in shell] == [
        ("`subprocess.run`", "yes")
    ]

    uploads = sections["Upload entry points"]
    assert {row.cells[0] for row in uploads} == {
        "request.files",
        ".save()",
        "multipart parser",
        "upload contract",
    }
    assert all(row.path.endswith("alpha/routes.py") for row in uploads)

    unescaped = sections["Unescaped output"]
    # Pipes are escaped so the cell cannot break the Markdown table.
    constructs = {row.cells[0] for row in unescaped}
    assert constructs == {"`\\|safe`", "`html: binding`", "`innerHTML`"}


def test_rows_are_sorted_and_stable(inventory, tree):
    sections = inventory.collect(tree)
    for rows in sections.values():
        locations = [(row.path, row.line) for row in rows]
        assert locations == sorted(locations)

    assert inventory.render(tree) == inventory.render(tree)


def test_check_fails_on_a_stale_document(inventory, tree):
    document = tree / "docs" / "security-inventory.md"
    document.parent.mkdir()
    document.write_text("stale\n", encoding="utf-8")

    assert inventory.main(["--root", str(tree), "--check"]) == 1


def test_generate_then_check_succeeds(inventory, tree):
    document = tree / "docs" / "security-inventory.md"

    assert inventory.main(["--root", str(tree)]) == 0
    assert document.read_text(encoding="utf-8").startswith("# Security surface inventory")
    assert inventory.main(["--root", str(tree), "--check"]) == 0


def test_stdout_does_not_write_a_document(inventory, tree, capsys):
    assert inventory.main(["--root", str(tree), "--stdout"]) == 0

    assert "## Routes" in capsys.readouterr().out
    assert not (tree / "docs" / "security-inventory.md").exists()
