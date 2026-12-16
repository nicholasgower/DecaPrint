"""Metadata, history, thumbnail and disk-usage behaviour of local storage.

The existing storage tests use a mocked ``octoprint.filemanager`` module; these
use the real storage with only the file type registry stubbed, so the metadata
sidecar, the history statistics and the thumbnail files are the real ones.
"""

from __future__ import annotations

import io
import shutil
import time
from pathlib import Path
from unittest import mock

import pytest

from octoprint.filemanager.storage import StorageError
from octoprint.filemanager.storage.local import LocalFileStorage

FILES = Path(__file__).parent / "_files"


class Wrapper:
    def __init__(self, path):
        self.path = path

    def save(self, destination):
        shutil.copy(self.path, destination)


@pytest.fixture
def storage(tmp_path):
    def valid_file_type(name, type=None):
        return name.lower().endswith((".gcode", ".gco", ".stl"))

    def get_file_type(name):
        if name.lower().endswith(".stl"):
            return ["model", "stl"]
        if name.lower().endswith((".gcode", ".gco")):
            return ["machinecode", "gcode"]
        return None

    with (
        mock.patch("octoprint.filemanager.valid_file_type", side_effect=valid_file_type),
        mock.patch("octoprint.filemanager.get_file_type", side_effect=get_file_type),
    ):
        yield LocalFileStorage(str(tmp_path))


def _add(storage, name, source="bp_case.gcode", **kwargs):
    kwargs.setdefault("user", "admin")
    return storage.add_file(name, Wrapper(FILES / source), **kwargs)


def _gcode_with_thumbnail(tmp_path, sizehint="1x1"):
    import base64

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (1, 1), "red").save(buffer, format="PNG")
    payload = base64.b64encode(buffer.getvalue()).decode("ascii")
    lines = ["; thumbnail begin 1x1 %d" % len(payload)]
    lines += [f"; {payload[i : i + 76]}" for i in range(0, len(payload), 76)]
    lines += ["; thumbnail end", "G28", ""]
    path = tmp_path / "with-thumbnail.gcode"
    path.write_text("\n".join(lines))
    return path


def test_additional_metadata_round_trip(storage):
    path = _add(storage, "cube.gcode")

    assert storage.get_additional_metadata(path, "missing") is None

    storage.set_additional_metadata(path, "note", {"text": "hello"})
    assert storage.get_additional_metadata(path, "note") == {"text": "hello"}

    storage.set_additional_metadata(path, "note", {"other": 1})
    assert storage.get_additional_metadata(path, "note") == {"text": "hello"}

    storage.remove_additional_metadata(path, "note")
    assert storage.get_additional_metadata(path, "note") is None
    storage.remove_additional_metadata(path, "note")

    with pytest.raises(StorageError):
        storage.set_additional_metadata(path, "bad", {"value": float("inf")})


def test_peak_feedrate_analysis_is_kept(storage):
    path = _add(storage, "cube.gcode")
    peak = {
        "x": 12000.0,
        "y": 3000.0,
        "z": 600.0,
        "e": 1800.0,
        "reference": {"x": 6000.0, "y": 6000.0, "z": 200.0},
        "movesAboveReference": 1,
    }

    storage.set_additional_metadata(
        path,
        "analysis",
        {"estimatedPrintTime": 60.0, "peakFeedrate": peak},
        overwrite=True,
    )

    analysis = storage.get_storage_entry(path).metadata.analysis
    assert analysis.estimatedPrintTime == 60.0
    assert analysis.additional == {"peakFeedrate": peak}


def test_metadata_validation_rejects_non_json(storage):
    assert storage.validate_additional_metadata({"a": 1}) is True
    assert storage.validate_additional_metadata({"a": float("nan")}) is False


def test_history_statistics(storage):
    path = _add(storage, "cube.gcode")

    storage.add_history(
        path,
        {"timestamp": 1, "success": True, "printTime": 10, "printerProfile": "p"},
    )
    storage.add_history(
        path,
        {"timestamp": 2, "success": True, "printTime": 20, "printerProfile": "p"},
    )
    metadata = storage.get_metadata(path)
    assert metadata["statistics"]["averagePrintTime"]["p"] == 15
    assert metadata["statistics"]["lastPrintTime"]["p"] == 20
    assert len(metadata["history"]) == 2

    # invalid print times are ignored for the statistics
    storage.add_history(
        path,
        {"success": True, "printTime": "soon", "printerProfile": "p"},
    )
    storage.add_history(path, {"success": True, "printTime": 5})

    storage.update_history(path, 0, {"printTime": 30})
    assert storage.get_metadata(path)["statistics"]["averagePrintTime"]["p"] == 25

    storage.remove_history(path, 0)
    assert len(storage.get_metadata(path)["history"]) == 3

    storage.update_history(path, 99, {"printTime": 1})
    storage.remove_history(path, 99)
    storage.add_history("ghost.gcode", {"success": True, "printerProfile": "p"})


def test_clear_history_keeps_the_file_and_analysis(storage):
    path = _add(storage, "cube.gcode")
    storage.set_additional_metadata(
        path, "analysis", {"estimatedPrintTime": 60}, overwrite=True
    )
    storage.add_history(
        path,
        {"timestamp": 1, "success": True, "printTime": 10, "printerProfile": "p"},
    )
    storage.add_history(
        path,
        {"timestamp": 2, "success": False, "printerProfile": "p"},
    )
    assert storage.get_metadata(path)["history"]
    assert storage.get_metadata(path)["statistics"]

    storage.clear_history(path)

    metadata = storage.get_metadata(path)
    assert "history" not in metadata
    assert "statistics" not in metadata
    assert metadata["analysis"]["estimatedPrintTime"] == 60
    assert storage.file_exists(path)

    # clearing again, or a file that never had a history, is a no-op
    storage.clear_history(path)
    storage.clear_history("ghost.gcode")
    assert storage.get_metadata(path)["analysis"]["estimatedPrintTime"] == 60


def test_thumbnails_of_a_sliced_file(storage, tmp_path):
    path = storage.add_file(
        "thumb.gcode", Wrapper(_gcode_with_thumbnail(tmp_path)), user="admin"
    )

    assert storage.has_thumbnail(path)

    thumbnail = storage.get_thumbnail(path)
    assert thumbnail is not None
    assert thumbnail.mime.startswith("image/")
    assert thumbnail.size > 0
    assert thumbnail.last_modified

    sized = storage.get_thumbnail(path, sizehint=thumbnail.sizehint)
    assert sized.sizehint == thumbnail.sizehint

    info, handle = storage.read_thumbnail(path)
    try:
        assert handle.read(1)
    finally:
        handle.close()

    storage.refresh_thumbnails(path, force=True)
    assert storage.has_thumbnail(path)

    with pytest.raises(StorageError):
        storage.get_thumbnail("ghost.gcode")


def test_thumbnail_size_hint_falls_back_to_the_first(storage, tmp_path):
    path = storage.add_file(
        "thumb.gcode", Wrapper(_gcode_with_thumbnail(tmp_path)), user="admin"
    )

    info = storage.get_thumbnail(path, sizehint="999x999")

    assert info is not None


def test_refresh_thumbnails_of_a_folder(storage, tmp_path):
    source = _gcode_with_thumbnail(tmp_path)
    folder = storage.add_folder("prints")
    storage.add_file("prints/nested.gcode", Wrapper(source), user="admin")

    storage.refresh_thumbnails(folder, recursive=True)

    assert storage.has_thumbnail("prints/nested.gcode")


def test_get_usage_and_hashes(storage):
    path = _add(storage, "cube.gcode")

    usage = storage.get_usage()
    assert usage.total > 0
    assert usage.used > 0

    first = storage.get_hash()
    time.sleep(0.01)
    _add(storage, "other.gcode", source="bp_case.stl")
    second = storage.get_hash()
    assert first != second

    assert storage.get_lastmodified(path) > 0
    assert storage.get_size(path) > 0


def test_favourite_persists_across_rescans_and_reloads(storage):
    path = _add(storage, "cube.gcode")

    entry = storage.get_storage_entry(path)
    assert entry.metadata.favourite is False

    storage.set_favourite(path, True)
    entry = storage.get_storage_entry(path)
    assert entry.metadata.favourite is True
    assert "favourite" not in entry.metadata.additional

    # a forced rescan and a brand new storage over the same folder keep it
    storage._filelist_cache.clear()
    storage._metadata_cache.clear()
    entry = storage.list_storage_entries(force_refresh=True)[path]
    assert entry.metadata.favourite is True

    reopened = LocalFileStorage(storage.basefolder)
    assert reopened.get_storage_entry(path).metadata.favourite is True

    storage.set_favourite(path, False)
    assert storage.get_storage_entry(path).metadata.favourite is False
    assert "favourite" not in storage.get_metadata(path)

    with pytest.raises(StorageError) as exc:
        storage.set_favourite("ghost.gcode", True)
    assert exc.value.code == StorageError.DOES_NOT_EXIST


def test_favourite_is_kept_by_copy_and_clear_history(storage):
    path = _add(storage, "cube.gcode")
    storage.set_favourite(path, True)
    storage.add_history(
        path,
        {"timestamp": 1, "success": True, "printTime": 10, "printerProfile": "p"},
    )

    copied = storage.copy_file("cube.gcode", "copied.gcode")
    assert storage.get_storage_entry(copied).metadata.favourite is True

    storage.clear_history(path)
    entry = storage.get_storage_entry(path)
    assert entry.metadata.favourite is True
    assert not entry.metadata.history


def test_invalid_favourite_metadata_is_cleaned_up(storage):
    path = _add(storage, "cube.gcode")
    metadata_path = Path(storage.basefolder) / ".metadata.json"
    metadata = storage.get_metadata(path)
    metadata["favourite"] = "yes"
    storage._save_metadata(storage.basefolder, {path: metadata})

    entry = storage.get_storage_entry(path)

    assert entry.metadata.favourite is False
    assert "favourite" not in storage.get_metadata(path)
    assert metadata_path.exists()


def test_copy_file_copies_metadata_and_sidecar(storage):
    storage.add_folder("archive")
    _add(storage, "cube.gcode", display="Cube")
    storage.set_additional_metadata("cube.gcode", "note", {"a": 1})

    copied = storage.copy_file("cube.gcode", "archive/cube.gcode")

    assert copied == "archive/cube.gcode"
    metadata = storage.get_metadata(copied)
    assert metadata["display"] == "Cube"
    assert metadata["note"] == {"a": 1}
    assert (Path(storage.basefolder) / "archive" / ".metadata.json").exists()


def test_move_file_moves_the_sidecar(storage):
    folder = storage.add_folder("archive")
    _add(storage, "cube.gcode", display="Cube")

    moved = storage.move_file("cube.gcode", "archive/cube.gcode")

    assert moved == "archive/cube.gcode"
    metadata = storage.get_metadata(moved)
    assert metadata["display"] == "Cube"
    assert not (Path(folder).parent / ".metadata.json").exists()


def test_remove_folder_refuses_a_non_empty_folder(storage):
    folder = storage.add_folder("prints")
    _add(storage, "prints/cube.gcode")

    with pytest.raises(StorageError) as exc:
        storage.remove_folder(folder, recursive=False)
    assert exc.value.code == StorageError.NOT_EMPTY

    storage.remove_folder(folder, recursive=True)
    assert not Path(folder).exists()
    assert not (Path(storage.basefolder) / ".metadata.json").exists()


def test_add_folder_display_name_and_conflict(storage):
    folder = storage.add_folder("prints", display="Prints")

    assert storage.add_folder("prints") == "prints"
    with pytest.raises(StorageError) as exc:
        storage.add_folder("prints", ignore_existing=False)
    assert exc.value.code == StorageError.ALREADY_EXISTS
    assert storage.get_metadata(folder)["display"] == "Prints"


def test_read_file_errors(storage):
    folder = storage.add_folder("prints")

    with pytest.raises(StorageError) as exc:
        storage.read_file("ghost.gcode")
    assert exc.value.code == StorageError.DOES_NOT_EXIST

    with pytest.raises(StorageError) as exc:
        storage.read_file(folder)
    assert exc.value.code == StorageError.INVALID_FILE

    with pytest.raises(StorageError) as exc:
        storage.remove_file(folder)
    assert exc.value.code == StorageError.INVALID_FILE

    # removing a file that is already gone is a no-op
    storage.remove_file("ghost.gcode")


def test_overwrite_drops_old_metadata(storage):
    _add(storage, "cube.gcode", display="Old")
    storage.set_additional_metadata("cube.gcode", "note", {"a": 1})

    _add(storage, "cube.gcode", source="bp_case.stl", allow_overwrite=True)

    metadata = storage.get_metadata("cube.gcode") or {}
    assert "note" not in metadata
