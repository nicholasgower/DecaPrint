"""Edge cases of local storage used by the files API and downloads."""

from __future__ import annotations

from unittest import mock

import pytest

from octoprint.filemanager.storage import StorageError
from octoprint.filemanager.storage.local import LocalFileStorage


class Wrapper:
    def __init__(self, payload=b"G28\n"):
        self.payload = payload

    def save(self, destination):
        with open(destination, "wb") as handle:
            handle.write(self.payload)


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


def test_file_in_path_handles_children_and_prefix_neighbours(storage):
    assert storage.file_in_path("prints", "prints/cube.gcode") is True
    assert storage.file_in_path("prints", "prints/deeper/cube.gcode") is True
    assert storage.file_in_path("prints", "prints2/cube.gcode") is False
    assert storage.file_in_path("prints/cube.gcode", "prints") is False


def test_remove_non_recursive_folder_ignoring_metadata_sidecar(storage, tmp_path):
    storage.add_folder("prints")
    sidecar = tmp_path / "prints" / ".metadata.json"
    sidecar.write_text("{}")

    storage.remove_folder("prints", recursive=False)

    assert not (tmp_path / "prints").exists()


def test_add_file_onto_folder_name_conflicts_even_with_overwrite(storage, tmp_path):
    storage.add_folder("cube.gcode")

    with pytest.raises(StorageError) as exc:
        storage.add_file("cube.gcode", Wrapper(), allow_overwrite=True)

    assert exc.value.code == StorageError.ALREADY_EXISTS
    assert (tmp_path / "cube.gcode").is_dir()


def test_listing_ignores_hidden_entries_and_keeps_unicode_names(storage, tmp_path):
    (tmp_path / ".secret.gcode").write_bytes(b"G28\n")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "naïve.gcode").write_bytes(b"G28\n")

    entries = storage.list_storage_entries()

    assert set(entries) == {"naïve.gcode"}
