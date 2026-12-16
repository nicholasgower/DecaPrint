"""Tests for the :class:`FileManager` facade.

``FileManager`` mostly delegates to a storage, but it also owns cross-storage
transfers, the analysis queue notifications and the events. The tests use two
real local storages so a cross-storage copy and move touch real files and
metadata, with only the queue and the event manager mocked.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from unittest import mock

import pytest

import octoprint.filemanager
import octoprint.printer.profile
import octoprint.slicing
from octoprint.filemanager import FileManager
from octoprint.filemanager.destinations import FileDestinations
from octoprint.filemanager.storage import (
    StorageCapabilities,
    StorageError,
    StorageMeta,
)
from octoprint.filemanager.storage.local import LocalFileStorage
from octoprint.printer.job import PrintJob

GCODE = b"G28\nM104 S200\n"


def assert_uuid4(value):
    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


class Wrapper:
    def __init__(self, content=GCODE):
        self.content = content

    def save(self, path):
        with open(path, "wb") as handle:
            handle.write(self.content)

    def stream(self):
        return io.BytesIO(self.content)


def _storage(root):
    return LocalFileStorage(str(root), create=True)


@pytest.fixture
def manager(tmp_path):
    local = _storage(tmp_path / "local")
    other = _storage(tmp_path / "other")

    analysis = mock.MagicMock(spec=octoprint.filemanager.AnalysisQueue)
    analysis.enqueue.return_value = True
    slicing = mock.MagicMock(spec=octoprint.slicing.SlicingManager)
    profiles = mock.MagicMock(spec=octoprint.printer.profile.PrinterProfileManager)
    profiles.get_default.return_value = {"id": "_default"}
    profiles.get_current_or_default.return_value = {"id": "_default"}
    profiles.get.return_value = None

    settings = mock.MagicMock()
    settings.getBaseFolder.return_value = str(tmp_path / "data")
    settings.get.return_value = "idle"

    def valid_file_type(name, type=None):
        return name.lower().endswith((".gcode", ".gco", ".stl"))

    def get_file_type(name):
        if name.lower().endswith(".stl"):
            return ["model", "stl"]
        if name.lower().endswith((".gcode", ".gco")):
            return ["machinecode", "gcode"]
        return None

    with (
        mock.patch("octoprint.settings.settings", return_value=settings),
        mock.patch("octoprint.filemanager.eventManager"),
        mock.patch("octoprint.filemanager.valid_file_type", side_effect=valid_file_type),
        mock.patch("octoprint.filemanager.get_file_type", side_effect=get_file_type),
    ):
        manager = FileManager(
            analysis,
            slicing,
            profiles,
            initial_storage_managers={"local": local, "other": other},
        )
        manager._slicing_manager.slicing_enabled = False
        manager._slicing_manager.registered_slicers = []
        manager.analysis = analysis
        manager.profiles = profiles
        yield manager


def _add(manager, storage="local", path="cube.gcode"):
    return manager.add_file(storage, path, Wrapper(), user="admin")


def test_storage_registration(manager):
    assert set(manager.registered_storages) == {"local", "other"}
    assert manager.registered_storage_meta["local"].name

    manager.add_storage("third", _storage(Path(manager._storage("local").basefolder)))
    assert "third" in manager.registered_storages

    manager.remove_storage("third")
    assert "third" not in manager.registered_storages

    manager.remove_storage("third")


def test_sd_card_alias_and_unknown_storage(manager):
    with pytest.raises(octoprint.filemanager.NoSuchStorage):
        manager.file_exists(FileDestinations.SDCARD, "cube.gcode")


def test_delegating_helpers(manager):
    path = _add(manager)
    manager.set_additional_metadata("local", path, "note", {"a": 1})

    assert manager.file_exists("local", path)
    assert not manager.folder_exists("local", path)
    assert manager.file_in_path("local", "", path)
    assert manager.get_size("local", path) == len(GCODE)
    assert manager.get_lastmodified("local", path) > 0
    assert manager.has_analysis("local", path) is False
    assert manager.get_metadata("local", path)["note"] == {"a": 1}
    assert manager.get_additional_metadata("local", path, "note") == {"a": 1}
    assert manager.validate_additional_metadata("local", {"a": 1}) is True
    manager.remove_additional_metadata("local", path, "note")
    assert manager.get_additional_metadata("local", path, "note") is None

    with pytest.deprecated_call():
        manager.add_link("local", path, "rel", {})
    with pytest.deprecated_call():
        manager.remove_link("local", path, "rel", {})

    assert manager.path_on_disk("local", path)
    assert manager.canonicalize("local", path) == ("", "cube.gcode")
    assert manager.sanitize_name("local", "a:b.gcode") == "ab.gcode"
    assert manager.available_name("local", "", "cube.gcode") == "cube_1.gcode"
    assert manager.sanitize_path("local", "/") == manager._storage("local").basefolder
    assert manager.split_path("local", path) == ("", "cube.gcode")
    assert manager.join_path("local", "", "cube.gcode") == "cube.gcode"
    assert manager.path_in_storage("local", path) == "cube.gcode"
    assert manager.last_modified("local", path) > 0
    assert manager.hash("local") == manager.hash("local", path)
    assert manager.capabilities("local").write_file
    assert manager.get_usage("local").total > 0


def test_current_capabilities_is_not_implemented_by_the_storages(manager):
    assert manager.current_capabilities("local").read_file


def test_create_job_for_local_storage_gets_a_uuid4_id(manager):
    path = _add(manager)

    first = manager.create_job("local", path, owner="admin")
    second = manager.create_job("local", path, owner="admin")

    assert isinstance(first, PrintJob)
    assert first.storage == "local"
    assert first.path == path
    assert first.owner == "admin"
    assert_uuid4(first.id)
    assert_uuid4(second.id)
    assert first.id != second.id


def test_get_storage_entry_and_lists(manager):
    _add(manager)

    entry = manager.get_storage_entry("local", "cube.gcode")
    assert entry.name == "cube.gcode"
    assert manager.get_storage_entry("local", "ghost.gcode") is None

    entries = manager.list_storage_entries(["local", "ghost"])
    assert "local" in entries
    assert "ghost" not in entries

    with pytest.deprecated_call():
        files = manager.list_files(locations=["local", "ghost"])
    assert set(files) == {"local", "ghost"}
    assert files["ghost"] == {}

    with pytest.deprecated_call():
        assert manager.get_file("local", "cube.gcode")["name"] == "cube.gcode"
    with pytest.deprecated_call():
        assert manager.get_file("local", "ghost.gcode") is None


def test_size_and_lastmodified_errors_are_swallowed(manager):
    manager._storage_managers["local"] = mock.MagicMock()
    manager._storage("local").get_size.side_effect = OSError("nope")
    manager._storage("local").get_lastmodified.side_effect = OSError("nope")

    assert manager.get_size("local", "x") == -1
    assert manager.get_lastmodified("local", "x") == -1


def test_add_file_with_preprocessor_hooks(manager, monkeypatch):
    replacing = mock.Mock(return_value=Wrapper(b"G1\n"))
    failing = mock.Mock(side_effect=RuntimeError("broken"))
    monkeypatch.setattr(
        manager, "_preprocessor_hooks", {"failing": failing, "replacing": replacing}
    )

    path = manager.add_file("local", "cube.gcode", Wrapper())

    assert failing.called
    assert replacing.called
    with manager._storage("local").read_file(path) as handle:
        assert handle.read() == b"G1\n"


def test_read_file_errors(manager):
    with pytest.raises(StorageError) as exc:
        manager.read_file("local", "ghost.gcode")
    assert exc.value.code == StorageError.DOES_NOT_EXIST

    unsupported = mock.MagicMock()
    unsupported.capabilities = StorageCapabilities()
    manager._storage_managers["unsupported"] = unsupported
    with pytest.raises(StorageError) as exc:
        manager.read_file("unsupported", "cube.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED


def test_add_file_to_unwritable_storage(manager):
    unsupported = mock.MagicMock()
    unsupported.capabilities = StorageCapabilities()
    manager._storage_managers["readonly"] = unsupported

    with pytest.raises(StorageError) as exc:
        manager.add_file("readonly", "cube.gcode", Wrapper())
    assert exc.value.code == StorageError.UNSUPPORTED


def test_file_events_and_analysis(manager):
    events = octoprint.filemanager.eventManager.return_value.fire
    manager.profiles.get_default.return_value = {"id": "_default"}
    manager._analysis_queue.enqueue.return_value = True

    path = _add(manager)
    manager.copy_file("local", path, "copy.gcode")
    manager.move_file("local", "copy.gcode", "moved.gcode")
    manager.remove_file("local", "moved.gcode")

    names = [call.args[0] for call in events.call_args_list]
    assert octoprint.filemanager.Events.FILE_ADDED in names
    assert octoprint.filemanager.Events.FILE_MOVED in names
    assert octoprint.filemanager.Events.FILE_REMOVED in names
    assert octoprint.filemanager.Events.UPDATED_FILES in names


def test_folder_events(manager):
    events = octoprint.filemanager.eventManager.return_value.fire

    path = manager.add_folder("local", "prints")
    manager.copy_folder("local", path, "copies")
    manager.move_folder("local", "copies", "moved")
    manager.remove_folder("local", "moved")

    names = [call.args[0] for call in events.call_args_list]
    assert octoprint.filemanager.Events.FOLDER_ADDED in names
    assert octoprint.filemanager.Events.FOLDER_MOVED in names
    assert octoprint.filemanager.Events.FOLDER_REMOVED in names
    assert manager._analysis_queue.resume.called


def test_copy_file_across_storage(manager):
    _add(manager, "local", "cube.gcode")

    manager.copy_file_across_storage("local", "cube.gcode", "other", "copied.gcode")

    assert manager.file_exists("other", "copied.gcode")
    assert manager.file_exists("local", "cube.gcode")
    assert manager.get_metadata("other", "copied.gcode")["user"] == "admin"


def test_move_file_across_storage(manager):
    _add(manager, "local", "cube.gcode")

    manager.move_file_across_storage("local", "cube.gcode", "other", "moved.gcode")

    assert not manager.file_exists("local", "cube.gcode")
    assert manager.file_exists("other", "moved.gcode")


def test_cross_storage_requires_capabilities(manager):
    unsupported = mock.MagicMock()
    unsupported.capabilities = StorageCapabilities()
    manager._storage_managers["readonly"] = unsupported
    _add(manager)

    with pytest.raises(StorageError) as exc:
        manager.copy_file_across_storage("local", "cube.gcode", "readonly", "x.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED

    with pytest.raises(StorageError) as exc:
        manager.move_file_across_storage("readonly", "x.gcode", "local", "x.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED


def test_cross_storage_failure_reports_to_the_callback(manager, monkeypatch):
    _add(manager)
    progress = mock.Mock()

    def failing_add_file(*args, **kwargs):
        raise OSError("disk full")

    # the transfer opens the source file and never closes it when the write
    # fails; keep a reference so the test can close it and the leak stays a
    # reported defect rather than a ResourceWarning
    handles = []
    read_file = manager._storage("local").read_file

    def tracking_read_file(path):
        handle = read_file(path)
        handles.append(handle)
        return handle

    monkeypatch.setattr(manager._storage("local"), "read_file", tracking_read_file)
    manager._storage("other").add_file = failing_add_file

    try:
        with pytest.raises(StorageError):
            manager.copy_file_across_storage(
                "local",
                "cube.gcode",
                "other",
                "copied.gcode",
                progress_callback=progress,
            )
    finally:
        for handle in handles:
            handle.close()

    progress.assert_called_with(failed=True)


def test_log_print(manager):
    _add(manager)

    manager.log_print("local", "cube.gcode", 1, 10, True, "_default")
    metadata = manager.get_metadata("local", "cube.gcode")
    assert metadata["history"]

    manager.log_print("ghost", "cube.gcode", 1, 10, True, "_default")


def test_clear_history(manager):
    _add(manager)
    manager.log_print("local", "cube.gcode", 1, 10, True, "_default")
    assert manager.get_metadata("local", "cube.gcode")["history"]

    events = octoprint.filemanager.eventManager.return_value.fire
    events.reset_mock()

    manager.clear_history("local", "cube.gcode")

    metadata = manager.get_metadata("local", "cube.gcode")
    assert "history" not in metadata
    assert "statistics" not in metadata
    events.assert_called_once_with(
        octoprint.filemanager.Events.METADATA_STATISTICS_UPDATED,
        {"storage": "local", "path": "cube.gcode"},
    )

    # a storage without a print history reports the operation as unavailable
    from octoprint.filemanager.storage import StorageInterface

    manager._storage_managers["nohistory"] = StorageInterface()
    events.reset_mock()

    with pytest.raises(StorageError) as exc:
        manager.clear_history("nohistory", "cube.gcode")

    assert exc.value.code == StorageError.UNSUPPORTED
    assert not events.called


def test_set_favourite(manager):
    _add(manager)
    events = octoprint.filemanager.eventManager.return_value.fire
    events.reset_mock()

    manager.set_favourite("local", "cube.gcode", True)

    assert manager.get_metadata("local", "cube.gcode")["favourite"] is True
    events.assert_called_once_with(
        octoprint.filemanager.Events.UPDATED_FILES,
        {"type": "printables", "storage": "local"},
    )

    manager.set_favourite("local", "cube.gcode", False)
    assert "favourite" not in (manager.get_metadata("local", "cube.gcode") or {})


def test_slicing_progress_callbacks(manager):
    callback = mock.Mock()

    manager.register_slicingprogress_callback(callback)
    assert callback in manager._slicing_progress_callbacks
    manager.unregister_slicingprogress_callback(callback)
    assert callback not in manager._slicing_progress_callbacks
    manager.unregister_slicingprogress_callback(callback)

    assert manager.slicing_enabled is False
    assert manager.registered_slicers == []
    assert manager.get_busy_files() is not None


def test_thumbnail_delegation(manager):
    _add(manager)

    assert manager.has_thumbnail("local", "cube.gcode") is False
    with pytest.raises(StorageError):
        manager.get_thumbnail("local", "cube.gcode")
    with pytest.raises(StorageError):
        manager.read_thumbnail("local", "cube.gcode")
    manager.refresh_thumbnails("local", "cube.gcode", force=True)


def test_registered_storage_meta(manager):
    meta = manager.registered_storage_meta
    assert isinstance(meta["local"], StorageMeta)
