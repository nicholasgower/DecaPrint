"""Tests for ``octoprint analysis``."""

import pytest

GCODE = """G90
G1 X10 Y10 Z0.2 E1
G1 X20 Y20 Z0.4 E2
"""


def _write(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_analysis_help_lists_gcode(invoke):
    result = invoke(["analysis", "--help"])

    assert result.exit_code == 0
    assert "gcode" in result.output


def test_analysis_gcode_reports_result(invoke, tmp_path):
    path = _write(tmp_path, "cube.gcode", GCODE)

    result = invoke(["analysis", "gcode", path])

    assert result.exit_code == 0
    assert result.output.startswith("DONE:")
    assert "RESULTS:" in result.output
    assert "dimensions:" in result.output
    assert "extrusion_length:" in result.output


def test_analysis_gcode_empty_file(invoke, tmp_path):
    path = _write(tmp_path, "empty.gcode", "")

    result = invoke(["analysis", "gcode", path])

    assert result.exit_code == 0
    assert (
        "EMPTY:There are no extrusions in the file, nothing to analyse" in result.output
    )


def test_analysis_gcode_without_extrusions(invoke, tmp_path):
    path = _write(tmp_path, "travel-only.gcode", "G90\nG1 X10 Y10 Z5\n")

    result = invoke(["analysis", "gcode", path])

    assert result.exit_code == 0
    assert "EMPTY:" in result.output
    assert "RESULTS:" not in result.output


@pytest.mark.xfail(
    strict=True,
    reason="GcodeInterpreter.load() ignores unreadable paths, so the CLI reports "
    "EMPTY with exit code 0 instead of failing",
)
@pytest.mark.parametrize("kind", ["missing", "directory"])
def test_analysis_gcode_invalid_path_fails(invoke, tmp_path, kind):
    if kind == "missing":
        path = str(tmp_path / "does-not-exist.gcode")
    else:
        path = str(tmp_path)
        tmp_path.joinpath("unrelated").mkdir()

    result = invoke(["analysis", "gcode", path])

    assert result.exit_code != 0
    assert "EMPTY:" not in result.output
