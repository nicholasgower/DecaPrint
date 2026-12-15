import os
import tempfile
import unittest
import uuid
from unittest import mock

import octoprint.filemanager  # noqa: F401  (import order workaround)
from octoprint.printer.job import PrintJob
from octoprint.printer.resume import ResumeUnsafeError
from octoprint.printer.standard import Printer


def assert_uuid4(value):
    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


SIMPLE_GCODE = [
    "G90",
    "M82",
    "M140 S60",
    "M104 S200",
    "G28",
    "G92 E0",
    "G1 Z0.2",
    "G1 X10 Y20 E1",
    "G1 X11 Y21 E2",
]


def _offset_of_line(path, line):
    offset = 0
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        for index, raw in enumerate(handle, start=1):
            if index == line:
                return offset
            offset += len(raw.encode("utf-8"))
    raise AssertionError("line not found")


class TestResumeInfo(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tempdir.name, "resume-test.gcode")
        with open(self.path, "w", encoding="utf-8", newline="") as handle:
            handle.write("\n".join(SIMPLE_GCODE) + "\n")

        self.pos = _offset_of_line(self.path, 9)
        stat = os.stat(self.path)

        self.job = PrintJob(
            storage="local",
            path="resume-test.gcode",
            display="resume-test.gcode",
            size=stat.st_size,
        )

        self.file_manager = mock.MagicMock()
        self.file_manager.get_recovery_data.return_value = {
            "origin": "local",
            "path": "resume-test.gcode",
            "pos": self.pos,
            "date": 123456789,
            "resume": {
                "line": 9,
                "pos": self.pos,
                "fileSize": stat.st_size,
                "fileMtime": stat.st_mtime,
                "reason": "cancelled",
                "temperatures": {"tool0": 205, "bed": 60},
                "fanSpeed": 0,
                "feedrateFactor": 100,
                "flowrateFactor": 100,
                "temperatureOffsets": {"bed": 0},
            },
        }
        self.file_manager.create_job.return_value = self.job
        self.file_manager.capabilities.return_value = mock.MagicMock(path_on_disk=True)
        self.file_manager.path_on_disk.return_value = self.path

        self.connection = mock.MagicMock()
        self.connection.is_operational.return_value = True
        self.connection.is_printing.return_value = False
        self.connection.is_paused.return_value = False
        self.connection.supports_resume_from_line = True
        self.connection.current_job = None
        self.connection.get_resume_state.return_value = {
            "position": {"x": 10.0, "y": 20.0, "z": 0.2, "e": 1.0, "f": None},
            "positionValid": True,
            "homedAxes": ["x", "y", "z"],
            "temperatureOffsets": {},
        }

        self.settings = mock.MagicMock()
        self.settings.getInt.return_value = 30
        self.settings.getBoolean.return_value = False
        self.settings.get.return_value = "idle"

        self.plugin_manager = mock.MagicMock()
        self.plugin_manager.get_hooks.return_value = {}
        self.plugin_manager.get_implementations.return_value = []

        self.patches = [
            mock.patch("octoprint.printer.standard.settings", return_value=self.settings),
            mock.patch(
                "octoprint.printer.standard.plugin_manager",
                return_value=self.plugin_manager,
            ),
            mock.patch("octoprint.printer.standard.eventManager"),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.profile_manager = mock.MagicMock()
        self.profile_manager.get_current_or_default.return_value = {
            "id": "_default",
            "volume": {"height": 200},
        }

        self.printer = Printer(self.file_manager, mock.MagicMock(), self.profile_manager)
        self.printer._connection = self.connection

    def tearDown(self):
        self.tempdir.cleanup()

    def test_no_resume_data(self):
        self.file_manager.get_recovery_data.return_value = None
        info = self.printer.get_resume_info()

        self.assertFalse(info["available"])
        self.assertTrue(info["blockers"])
        self.assertFalse(info["positionValid"])

    def test_available(self):
        info = self.printer.get_resume_info()

        self.assertTrue(info["available"], info["blockers"])
        self.assertEqual(9, info["line"])
        self.assertTrue(info["positionValid"])
        self.assertEqual(1.0, info["position"]["e"])
        self.assertEqual(10.0, info["position"]["x"])
        self.assertIn("G28", info["preamble"])
        self.assertIn("M104 T0 S205", info["preamble"])
        self.assertIn("G1 X10 Y20 F6000", info["preamble"])
        self.assertIn("G92 E1", info["preamble"])

    def test_not_homed_refused(self):
        self.connection.get_resume_state.return_value["homedAxes"] = ["x", "y"]
        info = self.printer.get_resume_info()

        self.assertFalse(info["available"])
        self.assertTrue(any("not homed" in blocker for blocker in info["blockers"]))

    def test_not_operational_refused(self):
        self.connection.is_operational.return_value = False
        info = self.printer.get_resume_info()

        self.assertFalse(info["available"])

    def test_unsupported_connector_refused(self):
        self.connection.supports_resume_from_line = False
        info = self.printer.get_resume_info()

        self.assertFalse(info["available"])
        self.assertTrue(
            any("does not support" in blocker for blocker in info["blockers"])
        )

    def test_changed_file_refused(self):
        data = self.file_manager.get_recovery_data.return_value
        data["resume"]["fileSize"] = data["resume"]["fileSize"] + 1
        info = self.printer.get_resume_info()

        self.assertFalse(info["available"])
        self.assertTrue(any("changed" in blocker for blocker in info["blockers"]))

    def test_legacy_recovery_data(self):
        self.file_manager.get_recovery_data.return_value = {
            "origin": "local",
            "path": "resume-test.gcode",
            "pos": self.pos,
            "date": 123456789,
        }

        info = self.printer.get_resume_info()

        self.assertTrue(info["available"], info["blockers"])
        self.assertEqual(9, info["line"])
        self.assertEqual(10.0, info["position"]["x"])

    def test_line_override(self):
        info = self.printer.get_resume_info(line=8)

        self.assertTrue(info["available"], info["blockers"])
        self.assertEqual(8, info["line"])
        self.assertEqual(0.0, info["position"]["e"])
        self.assertIn("G92 E0", info["preamble"])

    def test_invalid_line_override(self):
        info = self.printer.get_resume_info(line=999)

        self.assertFalse(info["available"])

    def test_resume_refuses_when_unsafe(self):
        self.connection.get_resume_state.return_value["homedAxes"] = []

        with self.assertRaises(ResumeUnsafeError):
            self.printer.resume_print_from_line()

    def test_resume_starts_from_line(self):
        self.connection.current_job = self.job
        self.printer._selected_job = self.job

        result = self.printer.resume_print_from_line(user="test")

        self.assertEqual(9, result["line"])
        self.assertEqual(self.pos, result["pos"])
        self.connection.start_print.assert_called_once()
        kwargs = self.connection.start_print.call_args.kwargs
        self.assertEqual(self.pos, kwargs["pos"])
        self.assertEqual(9, kwargs["resume_line"])
        self.assertIn("G28", kwargs["preamble"])

    def test_resume_info_job_carries_the_id(self):
        info = self.printer.get_resume_info()

        self.assertEqual(self.job.id, info["job"]["id"])
        assert_uuid4(info["job"]["id"])

    def test_resume_info_fallback_job_gets_an_id(self):
        self.file_manager.create_job.side_effect = ValueError("gone")

        info = self.printer.get_resume_info()

        self.assertIsNotNone(info["job"])
        self.assertEqual("resume-test.gcode", info["job"]["path"])
        assert_uuid4(info["job"]["id"])

    def test_resume_reselect_keeps_the_recovered_job_id(self):
        self.connection.current_job = None
        self.connection.is_ready.return_value = True
        self.connection.supports_job.return_value = True
        self.connection.set_job.side_effect = self._set_job
        self.file_manager.path_in_storage.return_value = "resume-test.gcode"
        self.file_manager.split_path.side_effect = lambda storage, path: ("", path)
        self.printer._estimator_factory = lambda job_type: mock.MagicMock()

        self.printer.resume_print_from_line(user="test")

        self.assertIs(self.printer.current_job, self.job)
        self.assertEqual(self.job.id, self.printer.get_current_job()["id"])

    def _set_job(self, job, *args, **kwargs):
        self.connection.current_job = job
        self.printer.on_printer_job_changed(job, user=kwargs.get("user"))
