"""Every route without a recognised permission check must be reviewed."""

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = REPO_ROOT / "tools" / "security" / "inventory.py"
EXCEPTIONS_PATH = Path(__file__).with_name("route_exceptions.json")


def _load_inventory():
    spec = importlib.util.spec_from_file_location(
        "security_inventory_routes", INVENTORY_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _key(row):
    return f"{row.cells[1]} {row.cells[0].strip('`')}"


def _reviewed_routes():
    with EXCEPTIONS_PATH.open(encoding="utf-8") as handle:
        entries = json.load(handle)
    return {f"{entry['methods']} {entry['route']}" for entry in entries}


def _unguarded_routes():
    rows = _load_inventory().collect(REPO_ROOT)["Routes"]
    return {_key(row) for row in rows if row.cells[3] == "NONE"}


def test_every_unguarded_route_is_reviewed():
    unreviewed = _unguarded_routes() - _reviewed_routes()
    assert not unreviewed, (
        "routes without a recognised permission check and without an entry in "
        "tests/security/route_exceptions.json: " + ", ".join(sorted(unreviewed))
    )


def test_no_stale_route_exceptions():
    stale = _reviewed_routes() - _unguarded_routes()
    assert not stale, (
        "route exceptions that no longer match an unguarded route: "
        + ", ".join(sorted(stale))
    )
