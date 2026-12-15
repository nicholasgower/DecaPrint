"""Deprecated SD card handling on the printer interface.

These paths are kept for plugins written against the old printer storage API.
The printer validates the storage state and then delegates to a connection that
implements :class:`~octoprint.printer.PrinterFilesMixin`.
"""

import datetime
import uuid

import pytest
from _fakes.printer import FakeConnection, FakeFilesConnection

from octoprint.events import Events
from octoprint.filemanager import FileDestinations
from octoprint.printer import PrinterFile
from octoprint.printer.job import PrintJob


def assert_uuid4(value):
    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


def files_printer(build_printer, printer_settings, **kwargs):
    printer_settings.set(["feature", "sdSupport"], True)
    return build_printer(connection_class=FakeFilesConnection, **kwargs)


def test_mount_storage_requires_sd_support_and_the_files_interface(printer, connection):
    printer.mount_storage()

    assert connection.calls_named("mount_printer_files") == []


def test_mount_storage_is_forwarded_when_not_mounted(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._files_mounted = False

    printer.mount_storage(tags={"source:test"})

    call = connection.last_call("mount_printer_files")
    assert call.kwargs["tags"] == {
        "source:test",
        "trigger:printer.mount_storage",
    }


def test_mount_storage_is_a_noop_when_already_mounted(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection

    printer.mount_storage()

    assert connection.calls_named("mount_printer_files") == []


def test_unmount_storage_requires_a_mounted_storage(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._files_mounted = False

    printer.unmount_storage()

    assert connection.calls_named("unmount_printer_files") == []


def test_unmount_storage_is_forwarded_when_mounted(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection

    printer.unmount_storage(tags={"source:test"})

    call = connection.last_call("unmount_printer_files")
    assert call.kwargs["tags"] == {
        "source:test",
        "trigger:printer.unmount_storage",
    }


@pytest.mark.parametrize(
    "mounted, sd_support, files, expected",
    [
        pytest.param(True, True, True, True, id="mounted"),
        pytest.param(False, True, True, False, id="unmounted"),
        pytest.param(True, False, True, False, id="sd-support-off"),
        pytest.param(True, True, False, False, id="no-files-interface"),
    ],
)
def test_is_storage_mounted_requires_all_preconditions(
    build_printer, printer_settings, mounted, sd_support, files, expected
):
    if files:
        printer_settings.set(["feature", "sdSupport"], sd_support)
        printer = build_printer(connection_class=FakeFilesConnection)
        printer.current_connection._files_mounted = mounted
    else:
        printer_settings.set(["feature", "sdSupport"], sd_support)
        printer = build_printer(connection_class=FakeConnection)

    assert printer.is_storage_mounted() is expected


def test_get_sd_files_returns_nothing_without_a_mounted_storage(
    build_printer, printer_settings
):
    printer = files_printer(build_printer, printer_settings)
    printer.current_connection._files_mounted = False

    with pytest.warns(DeprecationWarning):
        assert printer.get_sd_files() == []


def test_create_job_for_printer_storage_gets_a_uuid4_id(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection.printer_files = [
        PrinterFile(path="benchy.gcode", display="Benchy", size=42, date=None)
    ]

    first = connection.create_job("benchy.gcode", owner="alice")
    second = connection.create_job("benchy.gcode", owner="alice")

    assert isinstance(first, PrintJob)
    assert first.storage == FileDestinations.PRINTER
    assert first.path == "benchy.gcode"
    assert first.display == "Benchy"
    assert first.owner == "alice"
    assert_uuid4(first.id)
    assert_uuid4(second.id)
    assert first.id != second.id
    assert connection.create_job("ghost.gcode") is None


def test_get_sd_files_maps_printer_files(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    date = datetime.datetime(2026, 12, 7, 12, 0, tzinfo=datetime.UTC)
    connection.printer_files = [
        PrinterFile(path="benchy.gcode", display="Benchy", size=42, date=date)
    ]

    with pytest.warns(DeprecationWarning):
        files = printer.get_sd_files(refresh=True)

    assert files == [
        {"name": "benchy.gcode", "size": 42, "display": "Benchy", "date": date}
    ]
    assert connection.last_call("get_printer_files").kwargs == {
        "refresh": True,
        "recursive": False,
    }


def test_add_sd_file_requires_mounted_and_ready_storage(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._files_mounted = False

    with pytest.warns(DeprecationWarning):
        assert printer.add_sd_file("benchy.gcode", "/") is None

    assert connection.calls_named("upload_printer_file") == []


def test_add_sd_file_requires_a_writable_storage(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._storage_capabilities = connection._storage_capabilities.model_copy(
        update={"write_file": False}
    )

    with pytest.warns(DeprecationWarning):
        assert printer.add_sd_file("benchy.gcode", "/") is None

    assert connection.calls_named("upload_printer_file") == []


def test_add_sd_file_uploads_through_the_default_implementation(
    build_printer, printer_settings, file_manager
):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection

    with pytest.warns(DeprecationWarning):
        result = printer.add_sd_file("folder/benchy.gcode", "/remote")

    assert result == "/remote"
    call = connection.last_call("upload_printer_file")
    assert call.args == ("/basedir/local/folder/benchy.gcode", "/remote")
    file_manager.path_on_disk.assert_called_with(
        FileDestinations.LOCAL, "folder/benchy.gcode"
    )


def test_add_sd_file_prefers_a_responsible_plugin(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    printer.sd_card_upload_hooks["test"] = lambda *args, **kwargs: "handled"

    with pytest.warns(DeprecationWarning):
        result = printer.add_sd_file("benchy.gcode", "/")

    assert result == "handled"
    assert connection.calls_named("upload_printer_file") == []


def test_add_sd_file_skips_a_failing_plugin(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)

    def failing(*args, **kwargs):
        raise RuntimeError("plugin broke")

    printer.sd_card_upload_hooks["test"] = failing

    with pytest.warns(DeprecationWarning):
        result = printer.add_sd_file("benchy.gcode", "/")

    assert result == "/"


def test_add_sd_file_callbacks_receive_transfer_progress(
    build_printer, printer_settings, events
):
    printer = files_printer(build_printer, printer_settings)
    on_success = []
    on_failure = []

    def hook(_printer, filename, path, started, succeeded, failed):
        started("local.gcode", "remote.gcode")
        succeeded("local.gcode", "remote.gcode", 1.5)
        return True

    printer.sd_card_upload_hooks["test"] = hook

    with pytest.warns(DeprecationWarning):
        printer.add_sd_file(
            "local.gcode",
            "/",
            on_success=lambda *args: on_success.append(args),
            on_failure=lambda *args: on_failure.append(args),
        )

    assert events.payloads(Events.TRANSFER_STARTED) == [
        {"local": "local.gcode", "remote": "remote.gcode"}
    ]
    assert events.payloads(Events.TRANSFER_DONE) == [
        {"local": "local.gcode", "remote": "remote.gcode", "time": 1.5}
    ]
    assert on_success == [("remote.gcode", "remote.gcode", FileDestinations.PRINTER)]
    assert on_failure == []


def test_add_sd_file_failure_callback(build_printer, printer_settings, events):
    printer = files_printer(build_printer, printer_settings)
    on_failure = []

    def hook(_printer, filename, path, started, succeeded, failed):
        failed("local.gcode", "remote.gcode", 2.5)
        return True

    printer.sd_card_upload_hooks["test"] = hook

    with pytest.warns(DeprecationWarning):
        printer.add_sd_file(
            "local.gcode",
            "/",
            on_failure=lambda *args: on_failure.append(args),
        )

    assert events.payloads(Events.TRANSFER_FAILED) == [
        {"local": "local.gcode", "remote": "remote.gcode", "time": 2.5}
    ]
    assert on_failure == [("remote.gcode", "remote.gcode", FileDestinations.PRINTER)]


def test_delete_sd_file_requires_a_mounted_storage(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._files_mounted = False

    with pytest.warns(DeprecationWarning):
        printer.delete_sd_file("benchy.gcode")

    assert connection.calls_named("delete_printer_file") == []


def test_delete_sd_file_is_forwarded_with_a_rooted_path(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection

    with pytest.warns(DeprecationWarning):
        printer.delete_sd_file("folder/benchy.gcode")

    assert connection.last_call("delete_printer_file").args == ("/folder/benchy.gcode",)


def test_refresh_sd_files_is_forwarded_with_the_timeout(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection

    with pytest.warns(DeprecationWarning):
        printer.refresh_sd_files(blocking=True, timeout=5)

    call = connection.last_call("refresh_printer_files")
    assert call.kwargs == {"blocking": True, "timeout": 5}


def test_refresh_sd_files_requires_a_mounted_storage(build_printer, printer_settings):
    printer = files_printer(build_printer, printer_settings)
    connection = printer.current_connection
    connection._files_mounted = False

    with pytest.warns(DeprecationWarning):
        printer.refresh_sd_files()

    assert connection.calls_named("refresh_printer_files") == []
