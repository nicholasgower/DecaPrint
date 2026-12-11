"""The security log has to stay machine-readable.

The weekly upstream sync appends a row from an automated agent. These tests pin
the shape the validator enforces, and run it over the repository's own log so a
later edit cannot quietly break it.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "ci" / "check_security_log.py"
ROW = "| V1 | 2026-12-08 | No findings | area | checked | — | — | test |"


def _load_tool():
    spec = importlib.util.spec_from_file_location("check_security_log", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_valid_row_is_accepted():
    tool = _load_tool()
    assert tool.validate(ROW) == []


def test_a_found_open_row_is_accepted():
    tool = _load_tool()
    row = (
        "| V1 | 2026-12-08 | Found, open | area | issue | CWE-20 | "
        "follow-up | test to add |"
    )
    assert tool.validate(row) == []


def test_an_escaped_pipe_stays_in_one_cell():
    tool = _load_tool()
    cells = tool.split_cells(
        "| V1 | 2026-12-08 | No findings | area | `\\|safe` | — | — | test |"
    )
    assert len(cells) == tool.COLUMNS
    assert cells[4] == "`\\|safe`"


def test_a_fenced_example_is_ignored():
    tool = _load_tool()
    text = "\n".join(
        [
            ROW,
            "```",
            "| V8 | YYYY-MM-DD | No findings | <feature> | checked | — | — | test |",
            "```",
        ]
    )
    assert tool.validate(text) == []


def test_a_duplicate_id_is_rejected():
    tool = _load_tool()
    assert any("duplicate" in error for error in tool.validate(f"{ROW}\n{ROW}"))


def test_a_missing_cell_is_rejected():
    tool = _load_tool()
    errors = tool.validate("| V1 | 2026-12-08 | No findings | area |")
    assert any("cells" in error for error in errors)


def test_an_unknown_kind_is_rejected():
    tool = _load_tool()
    row = "| V1 | 2026-12-08 | Reviewed | area | checked | — | — | test |"
    assert any("kind" in error for error in tool.validate(row))


def test_a_bad_date_is_rejected():
    tool = _load_tool()
    row = "| V1 | 08.12.2026 | No findings | area | checked | — | — | test |"
    assert any("date" in error for error in tool.validate(row))


def test_an_empty_log_is_rejected():
    tool = _load_tool()
    assert tool.validate("# Security\n") == ["no audit rows found"]


def test_the_repository_log_is_valid():
    tool = _load_tool()
    text = (Path(__file__).resolve().parents[1] / "docs" / "security.md").read_text(
        encoding="utf-8"
    )
    assert tool.validate(text) == []
