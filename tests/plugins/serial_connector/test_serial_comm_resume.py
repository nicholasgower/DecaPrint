import os
import tempfile
import unittest

import octoprint.filemanager  # noqa: F401  (import order workaround)
from octoprint.plugins.serial_connector.serial_comm import (
    MachineCom,
    PositionRecord,
    PrintingGcodeFileInformation,
    TemperatureRecord,
)


def _write(lines):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".gcode", delete=False, encoding="utf-8", newline=""
    )
    handle.write("\n".join(lines) + "\n")
    handle.close()
    return handle.name


class TestPrintingGcodeFileLineTracking(unittest.TestCase):
    def setUp(self):
        self.path = _write(
            [
                "; test file",
                "G21",
                ";LAYER:0",
                "G1 X1 Y1",
                "G1 X2 Y2",
                ";LAYER:1",
                "G1 X3 Y3",
            ]
        )
        self.file = PrintingGcodeFileInformation(self.path)
        self.file.start()

    def tearDown(self):
        self.file.close()
        os.unlink(self.path)

    def test_line_numbers(self):
        self.assertEqual(1, self.file.getLineNumber())

        line, _pos, lineno = self.file.getNext()
        self.assertEqual("G21", line)
        self.assertEqual(1, lineno)
        # the comment on line 1 was skipped, so line 3 is next
        self.assertEqual(3, self.file.getLineNumber())

        self.file.getNext()
        self.assertEqual(5, self.file.getLineNumber())

    def test_layer_tracking(self):
        self.assertIsNone(self.file.getCurrentLayer())

        while True:
            line, _pos, _lineno = self.file.getNext()
            if line is None:
                break
            if line == "G1 X1 Y1":
                break

        self.assertEqual(0, self.file.getCurrentLayer())

        self.file.getNext()
        self.file.getNext()
        self.assertEqual(1, self.file.getCurrentLayer())

    def test_seek_with_known_line(self):
        self.file.getNext()
        self.file.getNext()

        # byte offset of line 5 (G1 X2 Y2)
        offset = 0
        with open(self.path, encoding="utf-8", newline="") as handle:
            for index, raw in enumerate(handle, start=1):
                if index == 5:
                    break
                offset += len(raw.encode("utf-8"))

        self.file.seek(offset, line=5)

        self.assertEqual(5, self.file.getLineNumber())
        line, _pos, _lineno = self.file.getNext()
        self.assertEqual("G1 X2 Y2", line)
        self.assertEqual(6, self.file.getLineNumber())

    def test_seek_without_known_line(self):
        self.file.seek(0)

        self.assertEqual(1, self.file.getLineNumber())


class TestPositionRecordValidity(unittest.TestCase):
    def test_fresh_record_is_invalid(self):
        record = PositionRecord()

        self.assertFalse(record.valid)
        self.assertNotIn("valid", record.as_dict())

    def test_reset_clears_validity(self):
        record = PositionRecord(x=1, y=2, z=3)
        record.valid = True

        record.reset()

        self.assertFalse(record.valid)
        self.assertIsNone(record.x)

    def test_copy_from_copies_validity(self):
        source = PositionRecord(x=1, y=2, z=3)
        source.valid = True
        target = PositionRecord()

        target.copy_from(source)

        self.assertTrue(target.valid)
        self.assertEqual(1, target.x)
        self.assertNotIn("valid", target.as_dict())

    def test_copy_from_handles_source_without_validity(self):
        from types import SimpleNamespace

        source = SimpleNamespace(x=1, y=2, z=3, e=None, f=None, t=None)

        target = PositionRecord()
        target.valid = True
        target.copy_from(source)

        self.assertFalse(target.valid)


class TestMachineComResumeState(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace

        self.path = _write(["G21", ";LAYER:2", "G1 X1 Y1"])

        position = PositionRecord(x=1.0, y=2.0, z=3.0, e=4.0, f=5.0)
        position.valid = True
        temperature = TemperatureRecord()
        temperature.set_tool(0, actual=200.0, target=205.0)
        temperature.set_bed(actual=60.0, target=60.0)

        self.current_file = PrintingGcodeFileInformation(self.path)
        self.current_file.start()

        self.comm = SimpleNamespace(
            last_position=position,
            last_temperature=temperature,
            last_fanspeed=128,
            _homed_axes={"x", "y", "z"},
            _relativeExtruderRequested=False,
            _relativeAxesRequested=False,
            _currentTool=0,
            _feedrate_factor=90,
            _flowrate_factor=95,
            _currentFile=self.current_file,
            getOffsets=lambda: {"bed": 0},
        )

    def tearDown(self):
        self.current_file.close()
        os.unlink(self.path)

    def test_resume_state(self):
        state = MachineCom.get_resume_state(self.comm)

        self.assertTrue(state["positionValid"])
        self.assertEqual(
            {"x": 1.0, "y": 2.0, "z": 3.0, "e": 4.0, "f": 5.0, "t": None},
            state["position"],
        )
        self.assertEqual(["x", "y", "z"], state["homedAxes"])
        self.assertEqual(1, state["line"])
        self.assertEqual(0, state["pos"])
        self.assertIsNone(state["layer"])
        self.assertTrue(state["absoluteAxes"])
        self.assertEqual("absolute", state["extrusionMode"])
        self.assertEqual(0, state["activeTool"])
        self.assertEqual(128, state["fanSpeed"])
        self.assertEqual(90, state["feedrateFactor"])
        self.assertEqual(95, state["flowrateFactor"])
        self.assertEqual(205.0, state["temperatures"]["tool0"])
        self.assertEqual(60.0, state["temperatures"]["bed"])
        self.assertTrue(state["temperaturesIncludeOffsets"])

    def test_resume_state_without_position_report(self):
        self.comm.last_position = PositionRecord()

        state = MachineCom.get_resume_state(self.comm)

        self.assertFalse(state["positionValid"])
        self.assertEqual(
            {"x": None, "y": None, "z": None, "e": None, "f": None, "t": None},
            state["position"],
        )

    def test_resume_state_after_position_report(self):
        self.comm.last_position = PositionRecord(x=5.0, y=6.0, z=7.0)
        self.comm.last_position.valid = True

        state = MachineCom.get_resume_state(self.comm)

        self.assertTrue(state["positionValid"])
        self.assertEqual(5.0, state["position"]["x"])

    def test_resume_state_without_file(self):
        self.comm._currentFile = None
        state = MachineCom.get_resume_state(self.comm)

        self.assertIsNone(state["line"])
        self.assertIsNone(state["pos"])
