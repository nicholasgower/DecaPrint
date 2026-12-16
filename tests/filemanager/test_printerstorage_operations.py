"""Tests for :class:`PrinterFileStorage`.

The storage translates the printer connection's file API into the file manager's
storage interface. A mocked ``PrinterFilesMixin`` connection lets the tests pin
both the translation and the refusal paths (unsupported capability, existing
path, a raising connection).
"""

from __future__ import annotations

import datetime
import io
import uuid
from unittest import mock

import pytest

from octoprint.filemanager.storage import (
    MetadataEntry,
    StorageCapabilities,
    StorageError,
    StorageFile,
    StorageFolder,
)
from octoprint.filemanager.storage.printer import PrinterFileStorage
from octoprint.printer import PrinterFile, PrinterFilesError, PrinterFilesMixin
from octoprint.printer.job import PrintJob


def assert_uuid4(value):
    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


FILES = [
    PrinterFile(path="foo.gcode", display="foo.gcode", size=10, date=None),
    PrinterFile(path="test/foo.gcode", display="Foo", size=20, date=None),
    PrinterFile(path="test/sub/bar.gcode", display="bar.gcode", size=30, date=None),
]


def _connection(**capabilities):
    connection = mock.MagicMock(PrinterFilesMixin)
    connection.current_storage_capabilities = StorageCapabilities(**capabilities)
    connection.get_printer_files.return_value = list(FILES)
    return connection


@pytest.fixture(autouse=True)
def file_type():
    def get_file_type(path):
        return ["machinecode", "gcode"] if path.endswith(".gcode") else None

    with mock.patch("octoprint.filemanager.get_file_type", side_effect=get_file_type):
        yield


def test_constructor_requires_a_files_mixin():
    with pytest.raises(ValueError):
        PrinterFileStorage(object())


def test_get_size_and_lastmodified():
    connection = _connection()
    date = datetime.datetime(2026, 1, 2, 3, 4, 5)
    connection.get_printer_files.return_value = [
        PrinterFile(path="a.gcode", display="a.gcode", size=5, date=date),
        PrinterFile(path="b.gcode", display="b.gcode", size=7, date=None),
    ]
    storage = PrinterFileStorage(connection)

    assert storage.get_size() == 12
    assert storage.get_lastmodified() == int(date.timestamp())

    connection.get_printer_files.return_value = [
        PrinterFile(path="a.gcode", display="a.gcode", size=None, date=None)
    ]
    assert storage.get_size() is None
    assert storage.get_lastmodified() is None


def test_get_hash_changes_with_the_files():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    first = storage.get_hash()

    connection.get_printer_files.return_value = FILES[:1]
    second = storage.get_hash()

    assert first != second


def test_file_and_folder_lookup():
    storage = PrinterFileStorage(_connection())

    assert storage.file_in_path("test", "test/foo.gcode")
    assert not storage.file_in_path("test/sub", "test/foo.gcode")
    assert storage.file_exists("foo.gcode")
    assert not storage.file_exists("ghost.gcode")
    assert storage.folder_exists("test")
    assert not storage.folder_exists("ghost")


def test_list_storage_entries_builds_folders_and_sizes():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    entries = storage.list_storage_entries()

    assert set(entries) == {"foo.gcode", "test"}
    folder = entries["test"]
    assert isinstance(folder, StorageFolder)
    assert folder.size == 50
    assert set(folder.children) == {"foo.gcode", "sub"}
    assert isinstance(entries["foo.gcode"], StorageFile)
    assert entries["foo.gcode"].size == 10


def test_list_storage_entries_filters_and_limits_depth():
    storage = PrinterFileStorage(_connection())

    shallow = storage.list_storage_entries(recursive=False, level=0)
    assert set(shallow) == {"foo.gcode"}

    one_level = storage.list_storage_entries(recursive=False, level=1)
    assert set(one_level) == {"foo.gcode", "test"}
    assert set(one_level["test"].children) == {"foo.gcode"}

    filtered = storage.list_storage_entries(filter=lambda node: node.name == "foo.gcode")
    assert set(filtered) == {"foo.gcode"}


def test_get_storage_entry():
    storage = PrinterFileStorage(_connection())

    entry = storage.get_storage_entry("test/foo.gcode")

    assert entry.name == "foo.gcode"
    assert storage.get_storage_entry("ghost.gcode") is None


def test_add_folder_variants():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        storage.add_folder("new")
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(add_folder=True)
    assert storage.add_folder("test") == "test"
    with pytest.raises(StorageError) as exc:
        storage.add_folder("test", ignore_existing=False)
    assert exc.value.code == StorageError.ALREADY_EXISTS

    connection.create_printer_folder.return_value = "fresh"
    assert storage.add_folder("fresh") == "fresh"
    connection.create_printer_folder.assert_called_once_with("fresh")

    connection.create_printer_folder.side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        storage.add_folder("other")


def test_remove_folder_variants():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        storage.remove_folder("test")
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(remove_folder=True)
    with pytest.raises(StorageError) as exc:
        storage.remove_folder("test", recursive=False)
    assert exc.value.code == StorageError.NOT_EMPTY

    storage.remove_folder("test")
    connection.delete_printer_folder.assert_called_once_with("test", recursive=True)

    connection.delete_printer_folder.side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        storage.remove_folder("test")


@pytest.mark.parametrize("operation", ["copy_folder", "move_folder"])
def test_folder_transfer_variants(operation):
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        getattr(storage, operation)("test", "other")
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(**{operation: True})
    with pytest.raises(StorageError) as exc:
        getattr(storage, operation)("test", "test/sub")
    assert exc.value.code == StorageError.ALREADY_EXISTS

    result = getattr(storage, operation)("test", "other")
    assert result is not None

    getattr(
        connection, f"{operation.split('_')[0]}_printer_folder"
    ).side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        getattr(storage, operation)("test", "other")


def test_add_file_variants(tmp_path):
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        storage.add_file("new.gcode", object())
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(write_file=True)
    wrapper = mock.Mock()
    with pytest.raises(StorageError) as exc:
        storage.add_file("foo.gcode", wrapper)
    assert exc.value.code == StorageError.ALREADY_EXISTS

    saved = {}

    def save(path):
        saved["path"] = path
        with open(path, "wb") as handle:
            handle.write(b"G28\n")

    wrapper.save.side_effect = save
    connection.upload_printer_file.return_value = "test/new.gcode"
    progress = mock.Mock()

    assert storage.add_file("test/new.gcode", wrapper, progress_callback=progress) == (
        "test/new.gcode"
    )
    assert saved["path"]
    callback = connection.upload_printer_file.call_args.kwargs["progress_callback"]
    callback(done=True)
    assert connection.upload_printer_file.call_args.args[1] == "test/new.gcode"
    progress.assert_called_with(done=True)

    connection.upload_printer_file.side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        storage.add_file("other.gcode", wrapper)


def test_read_and_remove_file_variants():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        storage.read_file("foo.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED
    with pytest.raises(StorageError) as exc:
        storage.remove_file("foo.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(
        read_file=True, remove_file=True
    )
    connection.download_printer_file.return_value = io.BytesIO(b"x")
    assert storage.read_file("foo.gcode").read() == b"x"
    storage.remove_file("foo.gcode")
    connection.delete_printer_file.assert_called_once_with("foo.gcode")

    connection.download_printer_file.side_effect = PrinterFilesError("nope")
    connection.delete_printer_file.side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        storage.read_file("foo.gcode")
    with pytest.raises(StorageError):
        storage.remove_file("foo.gcode")


@pytest.mark.parametrize("operation", ["copy_file", "move_file"])
def test_file_transfer_variants(operation):
    connection = _connection()
    storage = PrinterFileStorage(connection)

    with pytest.raises(StorageError) as exc:
        getattr(storage, operation)("foo.gcode", "other.gcode")
    assert exc.value.code == StorageError.UNSUPPORTED

    connection.current_storage_capabilities = StorageCapabilities(**{operation: True})
    with pytest.raises(StorageError) as exc:
        getattr(storage, operation)("foo.gcode", "test/foo.gcode")
    assert exc.value.code == StorageError.ALREADY_EXISTS

    getattr(storage, operation)("foo.gcode", "other.gcode")
    getattr(
        connection, f"{operation.split('_')[0]}_printer_file"
    ).side_effect = PrinterFilesError("nope")
    with pytest.raises(StorageError):
        getattr(storage, operation)("foo.gcode", "other.gcode")


def test_metadata_without_capability():
    storage = PrinterFileStorage(_connection())

    assert storage.get_metadata("foo.gcode") is None
    assert storage.get_additional_metadata("foo.gcode", "key") is None
    with pytest.raises(StorageError) as exc:
        storage.set_additional_metadata("foo.gcode", "key", {})
    assert exc.value.code == StorageError.UNSUPPORTED
    with pytest.raises(StorageError) as exc:
        storage.remove_additional_metadata("foo.gcode", "key")
    assert exc.value.code == StorageError.UNSUPPORTED
    with pytest.raises(StorageError) as exc:
        storage.validate_additional_metadata({})
    assert exc.value.code == StorageError.UNSUPPORTED
    assert storage.has_analysis("foo.gcode") is None


def test_metadata_operations():
    connection = _connection(metadata=True)
    connection.validate_printer_file_additional_metadata.return_value = True
    connection.get_printer_file_metadata.return_value = None
    storage = PrinterFileStorage(connection)

    assert storage.get_metadata("foo.gcode", default={}) == {}
    assert storage.get_additional_metadata("foo.gcode", "key") is None

    storage.set_additional_metadata("foo.gcode", "key", {"a": 1})
    saved = connection.set_printer_file_metadata.call_args.args[1]
    assert saved.additional["key"] == {"a": 1}

    connection.get_printer_file_metadata.return_value = saved
    assert storage.get_additional_metadata("foo.gcode", "key") == {"a": 1}
    assert storage.get_metadata("foo.gcode")["additional"] == {"key": {"a": 1}}
    assert storage.has_analysis("foo.gcode")

    storage.set_additional_metadata("foo.gcode", "key", {"b": 2})
    assert storage.get_additional_metadata("foo.gcode", "key") == {"a": 1}
    storage.set_additional_metadata(
        "foo.gcode", "key", {"b": 2}, overwrite=True, merge=True
    )
    assert storage.get_additional_metadata("foo.gcode", "key") == {"a": 1, "b": 2}

    storage.remove_additional_metadata("foo.gcode", "key")
    storage.remove_additional_metadata("foo.gcode", "ghost")

    entry = MetadataEntry()
    connection.get_printer_file_metadata.return_value = entry
    storage.remove_additional_metadata("foo.gcode", "key")
    assert entry.additional == {}


def test_favourite_operations():
    connection = _connection(metadata=True)
    metadata = MetadataEntry()
    connection.get_printer_file_metadata.return_value = metadata
    storage = PrinterFileStorage(connection)

    storage.set_favourite("foo.gcode", True)

    assert metadata.favourite is True
    connection.set_printer_file_metadata.assert_called_with("foo.gcode", metadata)

    connection.get_printer_files.return_value = [
        PrinterFile(
            path="foo.gcode",
            display="foo.gcode",
            size=10,
            date=None,
            metadata=metadata,
        )
    ]
    entries = storage.list_storage_entries()
    assert entries["foo.gcode"].metadata.favourite is True

    storage.set_favourite("foo.gcode", False)
    assert metadata.favourite is False

    unsupported = PrinterFileStorage(_connection())
    with pytest.raises(StorageError) as exc:
        unsupported.set_favourite("foo.gcode", True)
    assert exc.value.code == StorageError.UNSUPPORTED


def test_thumbnails_and_links():
    connection = _connection()
    storage = PrinterFileStorage(connection)

    assert storage.has_thumbnail("foo.gcode")
    assert storage.get_thumbnail("foo.gcode", platehint=1, sizehint="200x200")
    storage.read_thumbnail("foo.gcode")
    storage.refresh_thumbnails("foo.gcode", force=True, recursive=True)
    storage.add_link("foo.gcode", "rel", {})
    storage.remove_link("foo.gcode", "rel", {})

    connection.get_thumbnail.assert_called_once_with(
        "foo.gcode", platehint=1, sizehint="200x200"
    )
    connection.refresh_thumbnails.assert_called_once_with(
        "foo.gcode", force=True, recursive=True
    )


def test_create_job_falls_back_to_the_default_job():
    connection = _connection()
    connection.create_job.return_value = None
    storage = PrinterFileStorage(connection)

    first = storage.create_job("foo.gcode", owner="admin")
    second = storage.create_job("foo.gcode", owner="admin")

    assert isinstance(first, PrintJob)
    assert first.storage == "printer"
    assert first.path == "foo.gcode"
    assert first.display == "foo.gcode"
    assert first.owner == "admin"
    assert_uuid4(first.id)
    assert_uuid4(second.id)
    assert first.id != second.id


def test_create_job_keeps_the_connection_job_id():
    connection = _connection()
    supplied = PrintJob(storage="printer", path="foo.gcode", display="foo.gcode")
    connection.create_job.return_value = supplied
    storage = PrinterFileStorage(connection)

    job = storage.create_job("foo.gcode", owner="admin")

    assert job is supplied
    assert_uuid4(job.id)


def test_path_helpers():
    connection = _connection()
    connection.sanitize_file_name.side_effect = lambda name: name.replace("/", "")
    connection.available_file_name.side_effect = lambda path, name, keep_case: name
    storage = PrinterFileStorage(connection)

    assert storage.sanitize("") == ("/", "")
    assert storage.sanitize("/test/foo.gcode") == ("test", "foo.gcode")
    assert storage.sanitize_path("/test/") == "test/"
    assert storage.sanitize_path("/") == "/"
    assert storage.split_path("/test/foo.gcode") == ("test", "foo.gcode")
    assert storage.join_path("/test", "foo.gcode") == "test/foo.gcode"
    assert storage.path_in_storage("test/foo.gcode") == "test/foo.gcode"
    assert storage.path_in_storage("foo.gcode") == "foo.gcode"
    with pytest.raises(StorageError):
        storage.path_on_disk("foo.gcode")

    storage.sanitize_name("t/e/s/t")
    connection.sanitize_file_name.assert_called_with("test")
    storage.available_name("test", "foo/gcode")
    connection.available_file_name.assert_called_with("test", "foogcode", keep_case=False)


def test_get_usage():
    connection = _connection()
    connection.get_usage_information.return_value = mock.Mock(used=10, total=100)
    storage = PrinterFileStorage(connection)

    usage = storage.get_usage()

    assert usage.used == 10
    assert usage.total == 100

    connection.get_usage_information.return_value = None
    assert storage.get_usage() is None
