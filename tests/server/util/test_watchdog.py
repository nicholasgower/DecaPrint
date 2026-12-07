"""
Tests for ``octoprint.server.util.watchdog.GcodeWatchdogHandler``.

Note: the watchdog ``Observer`` is created, scheduled and stopped in
``octoprint.server``, not in this module, so these tests cover the file
handler itself (upload decisions, scans, event dispatch, stability checks)
with a fake file manager and printer.
"""

import os
from unittest import mock

import pytest
from watchdog.events import FileCreatedEvent, FileMovedEvent

from octoprint.server.util.watchdog import GcodeWatchdogHandler

EXTENSIONS = ["gcode", "gco", "g"]


@pytest.fixture(autouse=True)
def extension_tree():
    with mock.patch("octoprint.filemanager.get_all_extensions", return_value=EXTENSIONS):
        yield


@pytest.fixture
def handler(tmp_path):
    file_manager = mock.MagicMock()
    file_manager.registered_slicers = []
    file_manager.sanitize.return_value = ("", "test.gcode")
    file_manager.join_path.return_value = "test.gcode"
    file_manager.path_in_storage.return_value = "test.gcode"
    file_manager.add_file.return_value = {
        "path": "test.gcode",
        "name": "test.gcode",
    }

    printer = mock.MagicMock()
    printer.active_job = None
    printer.current_job = None

    result = GcodeWatchdogHandler(file_manager, printer)
    result._watched_folder = str(tmp_path)
    return result, file_manager, printer


@pytest.fixture
def sync_threads(monkeypatch):
    """Make threading.Thread run its target synchronously when started."""

    class SyncThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self.target = target
            self.args = args
            self.kwargs = kwargs or {}

        def start(self):
            self.target(*self.args, **self.kwargs)

    monkeypatch.setattr("octoprint.server.util.watchdog.threading.Thread", SyncThread)


##~~ _upload


def test_upload_adds_file_and_removes_source(handler, tmp_path):
    handler, file_manager, _ = handler
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    assert not path.exists()
    assert not (tmp_path / "test.gcode.failed").exists()
    file_manager.sanitize.assert_called_once_with("local", "test.gcode")
    file_manager.add_file.assert_called_once()
    args, kwargs = file_manager.add_file.call_args
    assert args[0] == "local"
    assert args[1] == "test.gcode"
    assert args[2].filename == "test.gcode"
    assert kwargs == {"allow_overwrite": True}


def test_upload_marks_file_failed_without_sanitized_name(handler, tmp_path):
    handler, file_manager, _ = handler
    file_manager.sanitize.return_value = ("", None)
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    assert not path.exists()
    assert (tmp_path / "test.gcode.failed").exists()
    file_manager.add_file.assert_not_called()


def test_upload_marks_invalid_extension_failed(handler, tmp_path):
    handler, file_manager, _ = handler
    file_manager.sanitize.return_value = ("", "test.txt")
    path = tmp_path / "test.txt"
    path.write_text("not gcode")

    handler._upload(str(path))

    assert not path.exists()
    assert (tmp_path / "test.txt.failed").exists()
    file_manager.add_file.assert_not_called()


def test_upload_with_slicer_accepts_unknown_extension(handler, tmp_path):
    handler, file_manager, _ = handler
    file_manager.registered_slicers = ["slic3r"]
    file_manager.sanitize.return_value = ("", "model.stl")
    path = tmp_path / "model.stl"
    path.write_bytes(b"solid")

    handler._upload(str(path))

    file_manager.add_file.assert_called_once()
    assert not path.exists()


def test_upload_skips_file_that_is_currently_printed(handler, tmp_path):
    handler, file_manager, printer = handler
    file_manager.path_in_storage.return_value = "test.gcode"
    printer.active_job = "local:test.gcode"
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    file_manager.add_file.assert_not_called()
    assert (tmp_path / "test.gcode.failed").exists()


def test_upload_reselects_replaced_current_job(handler, tmp_path):
    handler, file_manager, printer = handler
    file_manager.path_in_storage.return_value = "test.gcode"
    printer.current_job = mock.Mock(storage="local", path="test.gcode")
    added = {"path": "test.gcode", "name": "test.gcode"}
    file_manager.add_file.return_value = added
    job = object()
    file_manager.create_job.return_value = job

    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    file_manager.create_job.assert_called_once_with("local", added)
    printer.set_job.assert_called_once_with(job)


def test_upload_does_not_reselect_for_other_storage(handler, tmp_path):
    handler, file_manager, printer = handler
    printer.current_job = mock.Mock(storage="sdcard", path="test.gcode")
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    file_manager.create_job.assert_not_called()
    printer.set_job.assert_not_called()


def test_upload_marks_file_failed_on_error(handler, tmp_path):
    handler, file_manager, _ = handler
    file_manager.add_file.side_effect = RuntimeError("boom")
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    handler._upload(str(path))

    assert not path.exists()
    assert (tmp_path / "test.gcode.failed").exists()


##~~ _valid_path


@pytest.mark.parametrize(
    "name, expected",
    [
        pytest.param("test.gcode", True, id="gcode"),
        pytest.param("test.gco", True, id="gco"),
        pytest.param("test.g", True, id="g"),
        pytest.param("test.txt", False, id="text"),
        pytest.param("test.failed", False, id="failed"),
        pytest.param(".hidden.gcode", False, id="hidden"),
    ],
)
def test_valid_path(handler, tmp_path, name, expected):
    handler, _, _ = handler

    assert handler._valid_path(str(tmp_path / name)) is expected


##~~ initial scan and events


def test_initial_scan_uploads_recursively(handler, tmp_path, sync_threads):
    handler, _, _ = handler
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.gcode").write_text("G28")
    (tmp_path / "sub" / "b.gcode").write_text("G28")
    (tmp_path / "c.txt").write_text("not gcode")
    (tmp_path / ".hidden.gcode").write_text("G28")

    uploaded = []
    handler._upload = uploaded.append

    handler.initial_scan(str(tmp_path))

    assert handler._watched_folder == str(tmp_path)
    assert sorted(os.path.basename(path) for path in uploaded) == [
        "a.gcode",
        "b.gcode",
    ]


def test_on_created_starts_check_for_valid_path(handler, tmp_path, sync_threads):
    handler, _, _ = handler
    checked = []
    handler._repeatedly_check = checked.append

    handler.on_created(FileCreatedEvent(str(tmp_path / "new.gcode")))
    handler.on_created(FileCreatedEvent(str(tmp_path / "ignore.txt")))

    assert checked == [str(tmp_path / "new.gcode")]


def test_on_moved_checks_destination(handler, tmp_path, sync_threads):
    handler, _, _ = handler
    checked = []
    handler._repeatedly_check = checked.append

    handler.on_moved(
        FileMovedEvent(str(tmp_path / "source.txt"), str(tmp_path / "destination.gcode"))
    )

    assert checked == [str(tmp_path / "destination.gcode")]


##~~ _repeatedly_check


def test_repeatedly_check_uploads_stable_file(handler, tmp_path):
    handler, _, _ = handler
    path = tmp_path / "test.gcode"
    path.write_text("G28")

    uploaded = []
    handler._upload = uploaded.append

    handler._repeatedly_check(str(path), interval=0.01, stable=2)

    assert uploaded == [str(path)]


def test_repeatedly_check_ignores_missing_file(handler, tmp_path):
    handler, _, _ = handler
    uploaded = []
    handler._upload = uploaded.append

    handler._repeatedly_check(str(tmp_path / "missing.gcode"), interval=0.01)

    assert uploaded == []
