import os
import unittest

import pytest

import octoprint.filemanager  # noqa: F401  (import order workaround)
from octoprint.printer.resume import (
    ResumeUnsafeError,
    ResumeValidationError,
    effective_temperatures,
    generate_preamble,
    is_safe_line,
    sanitize_preamble,
    scan_gcode,
    validate_request,
)


def _write(tmp_path, lines, encoding="utf-8"):
    path = os.path.join(str(tmp_path), "test.gcode")
    with open(path, "w", encoding=encoding, newline="") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


SIMPLE_GCODE = [
    "; generated test",
    "G21",
    "G90",
    "M82",
    "M140 S60",
    "M104 S200",
    "G28",
    "G1 Z0.2 F600",
    "G1 X10 Y20 F3000",
    ";LAYER:0",
    "G1 X10 Y20 E1.0 F1800",
    "G1 X20 Y20 E2.0",
    ";LAYER:1",
    "G1 Z0.4",
    "G1 X20 Y30 E3.0",
]


def _offset_of_line(path, line):
    """Independent helper to calculate the byte offset of a line."""

    offset = 0
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        for index, raw in enumerate(handle, start=1):
            if index == line:
                return offset
            offset += len(raw.encode("utf-8"))
    raise AssertionError("line not found")


class TestScanGcode(unittest.TestCase):
    def test_locate_line(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, SIMPLE_GCODE)
            expected_pos = _offset_of_line(path, 12)
            state = scan_gcode(path, line=12)

        self.assertEqual(12, state.line)
        self.assertEqual(expected_pos, state.pos)
        self.assertEqual(10.0, state.x)
        self.assertEqual(20.0, state.y)
        self.assertEqual(0.2, state.z)
        self.assertTrue(state.absolute_extrusion)
        self.assertEqual("absolute", state.extrusion_mode)
        self.assertEqual(60, state.temperatures["bed"])
        self.assertEqual(200, state.temperatures["tool0"])

    def test_locate_offset_roundtrip(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, SIMPLE_GCODE)
            expected = _offset_of_line(path, 12)
            state = scan_gcode(path, offset=expected)

        self.assertEqual(12, state.line)
        self.assertEqual(expected, state.pos)
        self.assertEqual(1.0, state.e)
        self.assertEqual(0, state.layer)

    def test_layer_marker_on_requested_line(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, SIMPLE_GCODE)
            state = scan_gcode(path, line=13)

        self.assertEqual(1, state.layer)

    def test_position_at_resume_line_is_state_before_it(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, SIMPLE_GCODE)
            # line 12 moves to X20, resuming at line 12 means we are still at X10
            state = scan_gcode(path, line=12)

        self.assertEqual(10.0, state.x)
        self.assertEqual(20.0, state.y)
        self.assertEqual(1.0, state.e)

    def test_relative_extrusion(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "G90",
                    "M83",
                    "G1 X1 Y1 E1",
                    "G1 X2 Y2 E2",
                    "G1 X3 Y3",
                ],
            )
            state = scan_gcode(path, line=5)

        self.assertEqual(3.0, state.e)
        self.assertEqual("relative", state.extrusion_mode)

    def test_g92_resets_e(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "M82",
                    "G1 E10",
                    "G92 E0",
                    "G1 E2",
                    "G1 E3",
                ],
            )
            state = scan_gcode(path, line=5)

        self.assertEqual(2.0, state.e)

    def test_relative_axes(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "G90",
                    "G1 X10 Y10",
                    "G91",
                    "G1 X5 Y-2",
                    "G1 X0 Y0",
                ],
            )
            state = scan_gcode(path, line=5)

        self.assertFalse(state.absolute_axes)
        self.assertEqual(15.0, state.x)
        self.assertEqual(8.0, state.y)

    def test_simplify3d_layer_marker(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, ["; layer 3, Z = 0.6", "G1 X1 Y1"])
            state = scan_gcode(path, line=2)

        self.assertEqual(3, state.layer)
        self.assertEqual(0.6, state.layer_z)

    def test_prusa_layer_change(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    ";LAYER_CHANGE",
                    ";Z:0.2",
                    ";LAYER_CHANGE",
                    ";Z:0.4",
                ],
            )
            state = scan_gcode(path, line=3)

        self.assertEqual(1, state.layer)
        self.assertEqual(0.2, state.layer_z)

    def test_fan_and_rates(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "M106 S128",
                    "M220 S80",
                    "M221 S95",
                    "G1 X1 Y1",
                ],
            )
            state = scan_gcode(path, line=4)

        self.assertEqual(128, state.fan_speed)
        self.assertEqual(80, state.feedrate_factor)
        self.assertEqual(95, state.flowrate_factor)

    def test_bom_is_accounted_for(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, ["G1 X1", "G1 X2"], encoding="utf-8-sig")
            state = scan_gcode(path, line=1)

        self.assertEqual(3, state.pos)

    def test_line_beyond_eof_refused(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, ["G1 X1"])

        with pytest.raises(ResumeUnsafeError):
            scan_gcode(path, line=2)

    def test_mid_line_offset_refused(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, ["G1 X1 Y2", "G1 X2 Y3"])

        with pytest.raises(ResumeUnsafeError):
            scan_gcode(path, offset=4)

    def test_g92_axis_shift(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "G90",
                    "G28",
                    "G92 X10 Y20 Z5",
                    "G1 X15 Y25",
                    "G1 X20 Y30 E1",
                ],
            )
            state = scan_gcode(path, line=5)

        # logical position shifted by 10/20, physical position is 5/5
        self.assertEqual(15.0, state.x)
        self.assertEqual(25.0, state.y)
        self.assertEqual(5.0, state.physical_x)
        self.assertEqual(5.0, state.physical_y)

    def test_missing_file_refused(self):
        with pytest.raises(ResumeUnsafeError):
            scan_gcode(os.path.join("does", "not", "exist.gcode"), line=1)

    def test_line_and_offset_are_mutually_exclusive(self):
        with pytest.raises(ResumeValidationError):
            scan_gcode("some.gcode", line=1, offset=0)

    def test_invalid_line(self):
        with pytest.raises(ResumeValidationError):
            scan_gcode("some.gcode", line=0)
        with pytest.raises(ResumeValidationError):
            scan_gcode("some.gcode", line=True)


class TestPreamble(unittest.TestCase):
    def _state(self, **kwargs):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = _write(
                tmp,
                [
                    "G90",
                    "M82",
                    "M140 S60",
                    "M104 S210",
                    "M106 S128",
                    "M220 S90",
                    "M221 S95",
                    "G28",
                    "G1 Z1.2",
                    "G1 X10 Y20 E5",
                    ";LAYER:3",
                    "G1 X11 Y21 E6",
                ],
            )
            state = scan_gcode(path, line=12)
        for key, value in kwargs.items():
            setattr(state, key, value)
            if key in ("x", "y", "z"):
                setattr(state, f"physical_{key}", value)
        return state

    def test_generate(self):
        state = self._state()
        lines = generate_preamble(state, homed_axes={"x", "y", "z"})

        self.assertIn("G28", lines)
        self.assertIn("M140 S60", lines)
        self.assertIn("M190 S60", lines)
        self.assertIn("M104 T0 S210", lines)
        self.assertIn("M109 S210", lines)
        self.assertIn("G1 Z3.2 F600", lines)
        self.assertIn("G1 X10 Y20 F6000", lines)
        self.assertIn("G1 Z1.2 F600", lines)
        self.assertIn("M82", lines)
        self.assertIn("G92 E5", lines)
        self.assertIn("M106 S128", lines)
        self.assertIn("M220 S90", lines)
        self.assertIn("M221 S95", lines)
        self.assertIn("G90", lines)

    def test_relative_extrusion(self):
        state = self._state()
        state.absolute_extrusion = False
        lines = generate_preamble(state, homed_axes={"x", "y", "z"})

        self.assertIn("M83", lines)
        self.assertIn("G92 E0", lines)
        self.assertNotIn("G92 E5", lines)

    def test_unhomed_refused(self):
        state = self._state()
        with pytest.raises(ResumeUnsafeError, match="not homed"):
            generate_preamble(state, homed_axes={"x", "y"})

    def test_unknown_position_refused(self):
        state = self._state(x=None)
        with pytest.raises(ResumeUnsafeError, match="position is unknown"):
            generate_preamble(state, homed_axes={"x", "y", "z"})

    def test_unknown_absolute_e_refused(self):
        state = self._state(e=None)
        with pytest.raises(ResumeUnsafeError, match="extruder position is unknown"):
            generate_preamble(state, homed_axes={"x", "y", "z"})

    def test_relative_axes_restored(self):
        state = self._state()
        state.absolute_axes = False
        lines = generate_preamble(state, homed_axes={"x", "y", "z"})

        self.assertIn("G91", lines)

    def test_fan_off(self):
        state = self._state()
        lines = generate_preamble(state, homed_axes={"x", "y", "z"}, fan_speed=0)

        self.assertIn("M107", lines)
        self.assertNotIn("M106 S128", lines)

    def test_rates_default_not_sent(self):
        state = self._state()
        lines = generate_preamble(
            state, homed_axes={"x", "y", "z"}, feedrate_factor=100, flowrate_factor=100
        )

        self.assertNotIn("M220 S100", lines)
        self.assertNotIn("M221 S100", lines)

    def test_max_z_limits_lift(self):
        state = self._state()
        state.z = state.physical_z = 198.0
        lines = generate_preamble(state, homed_axes={"x", "y", "z"}, max_z=200.0)

        self.assertIn("G1 Z200 F600", lines)

    def test_temperature_offsets_applied(self):
        temperatures = effective_temperatures(
            {"tool0": 200, "bed": 50}, {"tool0": 5, "bed": -2}
        )

        self.assertEqual(205, temperatures["tool0"])
        self.assertEqual(48, temperatures["bed"])


class TestPreambleValidation(unittest.TestCase):
    def test_sanitize_removes_comments_and_blanks(self):
        result = sanitize_preamble(["G28", "; comment", "", "  G1 Z5  "])
        self.assertEqual(["G28", "G1 Z5"], result)

    def test_sanitize_rejects_newlines(self):
        with pytest.raises(ResumeValidationError):
            sanitize_preamble(["G28\nG1 Z5"])

    def test_sanitize_rejects_empty(self):
        with pytest.raises(ResumeValidationError):
            sanitize_preamble(["; only a comment", ""])

    def test_sanitize_rejects_non_string(self):
        with pytest.raises(ResumeValidationError):
            sanitize_preamble([1, 2])

    def test_sanitize_rejects_long_line(self):
        with pytest.raises(ResumeValidationError):
            sanitize_preamble(["G1 X" + "1" * 300])


class TestRequestValidation(unittest.TestCase):
    def test_valid_minimal(self):
        result = validate_request({"command": "start", "confirm": True})
        self.assertEqual("start", result["command"])
        self.assertIsNone(result["line"])
        self.assertIsNone(result["preamble"])

    def test_valid_full(self):
        result = validate_request(
            {
                "command": "start",
                "confirm": True,
                "line": 42,
                "preamble": ["G28", "; comment"],
            }
        )
        self.assertEqual(42, result["line"])
        self.assertEqual(["G28"], result["preamble"])

    def test_rejects_unknown_command(self):
        with pytest.raises(ResumeValidationError):
            validate_request({"command": "resume", "confirm": True})

    def test_requires_confirmation(self):
        with pytest.raises(ResumeValidationError):
            validate_request({"command": "start"})
        with pytest.raises(ResumeValidationError):
            validate_request({"command": "start", "confirm": False})
        with pytest.raises(ResumeValidationError):
            validate_request({"command": "start", "confirm": "true"})

    def test_rejects_invalid_line(self):
        for line in (0, -1, "42", True, 1.5):
            with pytest.raises(ResumeValidationError):
                validate_request({"command": "start", "confirm": True, "line": line})

    def test_rejects_non_object(self):
        with pytest.raises(ResumeValidationError):
            validate_request(None)
        with pytest.raises(ResumeValidationError):
            validate_request(["start"])

    def test_rejects_invalid_preamble(self):
        with pytest.raises(ResumeValidationError):
            validate_request({"command": "start", "confirm": True, "preamble": "G28"})
        with pytest.raises(ResumeValidationError):
            validate_request(
                {"command": "start", "confirm": True, "preamble": ["G28\nG1"]}
            )

    def test_is_safe_line(self):
        self.assertTrue(is_safe_line(1))
        self.assertTrue(is_safe_line(1000))
        for value in (0, -1, True, False, "1", 1.0, None):
            self.assertFalse(is_safe_line(value))
