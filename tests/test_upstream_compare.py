from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_tool():
    """Import the harness without running it (its CLI is under ``__main__``)."""
    path = REPO_ROOT / "tools" / "perf" / "upstream_compare.py"
    spec = importlib.util.spec_from_file_location("upstream_compare", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = load_tool()


def test_gcode_fixture_is_deterministic(tmp_path):
    first = tool.write_gcode(tmp_path / "a.gcode").read_text(encoding="utf-8")
    second = tool.write_gcode(tmp_path / "b.gcode").read_text(encoding="utf-8")

    assert first == second
    assert first.startswith("; generated performance fixture\n")
    assert first.count("\n") > tool.GCODE_MOVES
    assert "G2 " in first


def test_storage_tree_shape(tmp_path):
    base = tool.create_storage_tree(tmp_path / "storage", folders=3, files=4)

    folders = sorted(entry.name for entry in base.iterdir())
    assert folders == ["folder00", "folder01", "folder02"]
    assert len(list((base / "folder00").iterdir())) == 4


def test_measure_returns_counted_medians():
    calls = [0]

    def workload():
        calls[0] += 1

    result = tool.measure(workload, repeats=5, warmup=2)

    assert result["samples"] == 5
    assert calls[0] == 7
    assert result["median"] > 0
    assert result["min"] <= result["median"]


def test_per_op_divides_by_operation_count():
    result = tool.per_op({"median": 1.0, "mean": 2.0, "min": 0.5, "samples": 3}, 10)

    assert result == {"median": 0.1, "mean": 0.2, "min": 0.05, "samples": 3}


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not JSON")
        return self._payload


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"files": [{}, {}]}, 2),
        ({"children": [{}]}, 1),
        ({"settings": {}}, None),
        (None, None),
        ([], None),
    ],
)
def test_entry_count_reads_listings_only(payload, expected):
    assert tool._entry_count(_Response(payload)) == expected
