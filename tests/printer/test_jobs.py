"""Job lifecycle guards and delegation in :class:`octoprint.printer.standard.Printer`.

The printer only selects a job when the connection is ready, only starts a job
when it is operational and not printing, and forwards everything else with a
``trigger:printer.*`` tag. These tests drive the public methods and check both
the guard and the forwarded call.
"""

import io
import sys
import types
import uuid
from unittest.mock import MagicMock

import pytest
from _fakes.printer import make_job
from pydantic import ValidationError

from octoprint.events import Events
from octoprint.filemanager import FileDestinations
from octoprint.printer import IncompleteGcodeFileError
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.settings import ScriptRenderError


def last(connection, name):
    calls = connection.calls_named(name)
    assert len(calls) == 1, f"expected exactly one {name} call, got {calls}"
    return calls[0]


def select_job(printer, **kwargs):
    job = make_job(**kwargs)
    printer.set_job(job)
    return job


def test_set_job_requires_a_connection(printer, connection, file_manager):
    printer._connection = None

    printer.set_job(make_job())

    assert connection.calls == []
    file_manager.path_in_storage.assert_not_called()


@pytest.mark.parametrize(
    "state",
    [
        "CLOSED",
        "DETECTING",
        "CONNECTING",
        "PRINTING",
        "PAUSED",
        "ERROR",
        "CLOSED_WITH_ERROR",
    ],
)
def test_set_job_requires_a_ready_connection(printer, connection, file_manager, state):
    connection.force_state(ConnectedPrinterState[state])

    printer.set_job(make_job())

    assert connection.calls_named("set_job") == []
    file_manager.path_in_storage.assert_not_called()


def test_set_job_canonicalizes_the_path(printer, connection, file_manager):
    job = make_job(path="/folder/benchy.gcode")

    printer.set_job(job)

    file_manager.path_in_storage.assert_called_once_with(
        FileDestinations.LOCAL, "/folder/benchy.gcode"
    )
    assert job.path == "folder/benchy.gcode"
    call = last(connection, "set_job")
    assert call.args == (job,)
    assert call.kwargs == {
        "print_after_select": False,
        "pos": None,
        "tags": {"trigger:printer.set_job"},
        "user": None,
    }
    assert printer.current_job is job
    file_manager.path_on_disk.assert_not_called()


def test_set_job_resolves_the_path_on_disk_when_supported(
    printer, connection, file_manager
):
    file_manager.capabilities.return_value = MagicMock(path_on_disk=True)
    job = make_job(path="folder/benchy.gcode")

    printer.set_job(job)

    file_manager.path_on_disk.assert_called_once_with(
        FileDestinations.LOCAL, "folder/benchy.gcode"
    )
    assert job.path_on_disk == "/basedir/local/folder/benchy.gcode"
    assert last(connection, "set_job").args == (job,)


def test_set_job_rejects_jobs_the_connection_does_not_support(printer, connection):
    connection._supports_job = False

    printer.set_job(make_job())

    assert connection.calls_named("set_job") == []
    assert printer.current_job is None


@pytest.mark.parametrize(
    "recovery",
    [
        pytest.param(
            {"origin": FileDestinations.LOCAL, "path": "other.gcode"},
            id="different-file",
        ),
        pytest.param(
            {"origin": None, "path": "folder/benchy.gcode"}, id="missing-origin"
        ),
        pytest.param({"origin": FileDestinations.LOCAL, "path": None}, id="missing-path"),
    ],
)
def test_set_job_deletes_stale_recovery_data(printer, connection, file_manager, recovery):
    file_manager.get_recovery_data.return_value = recovery

    printer.set_job(make_job())

    file_manager.delete_recovery_data.assert_called_once()
    assert last(connection, "set_job").args[0].path == "folder/benchy.gcode"


def test_set_job_keeps_recovery_data_for_the_same_job(printer, file_manager):
    file_manager.get_recovery_data.return_value = {
        "origin": FileDestinations.LOCAL,
        "path": "folder/benchy.gcode",
    }

    printer.set_job(make_job())

    file_manager.delete_recovery_data.assert_not_called()


def test_set_job_survives_broken_recovery_data(printer, connection, file_manager):
    file_manager.get_recovery_data.side_effect = RuntimeError("boom")

    printer.set_job(make_job())

    assert len(connection.calls_named("set_job")) == 1


def test_set_job_none_clears_the_selection(printer, connection, events):
    select_job(printer)
    connection.clear_calls()
    events.clear()

    printer.set_job(None, user="alice", tags={"source:test"})

    call = last(connection, "set_job")
    assert call.args == (None,)
    assert call.kwargs == {
        "tags": {"source:test", "trigger:printer.set_job"},
        "user": "alice",
    }
    assert printer.current_job is None
    assert Events.FILE_DESELECTED in events.names()
    assert printer.get_current_data()["progress"] == {
        "completion": None,
        "filepos": None,
        "printTime": None,
        "printTimeLeft": None,
        "printTimeLeftOrigin": None,
        "source": None,
    }


def test_set_job_can_start_printing_after_selection(printer, connection):
    pos = {"x": 1, "y": 2, "z": 3}
    job = make_job()

    printer.set_job(job, print_after_select=True, pos=pos, user="alice")

    call = last(connection, "set_job")
    assert call.args == (job,)
    assert call.kwargs["print_after_select"] is True
    assert call.kwargs["pos"] == pos
    assert call.kwargs["user"] == "alice"

    start = last(connection, "start_print")
    assert start.kwargs == {
        "pos": pos,
        "user": "alice",
        "tags": {"trigger:printer.start_print"},
        "params": None,
    }


@pytest.mark.parametrize(
    "state",
    ["CLOSED", "DETECTING", "CONNECTING", "ERROR", "CLOSED_WITH_ERROR"],
)
def test_start_print_requires_an_operational_connection(printer, connection, state):
    select_job(printer)
    connection.clear_calls()
    connection.force_state(ConnectedPrinterState[state])

    printer.start_print()

    assert connection.calls_named("start_print") == []


@pytest.mark.parametrize(
    "state",
    ["STARTING", "PRINTING", "PAUSING", "RESUMING", "CANCELLING", "FINISHING"],
)
def test_start_print_does_nothing_while_printing(printer, connection, state):
    select_job(printer)
    connection.clear_calls()
    connection.force_state(ConnectedPrinterState[state])

    printer.start_print()

    assert connection.calls_named("start_print") == []


def test_start_print_requires_a_selected_job(printer, connection, file_manager):
    assert printer.current_job is None
    file_manager.delete_recovery_data.reset_mock()

    printer.start_print()

    assert connection.calls_named("start_print") == []
    file_manager.delete_recovery_data.assert_not_called()


def test_start_print_clears_recovery_data_and_delegates(
    printer, connection, file_manager
):
    select_job(printer)
    connection.clear_calls()
    file_manager.delete_recovery_data.reset_mock()
    pos = {"x": 1, "y": 2, "z": 3}

    printer.start_print(pos=pos, user="alice", params={"a": 1}, tags={"source:test"})

    file_manager.delete_recovery_data.assert_called_once()
    call = last(connection, "start_print")
    assert call.kwargs == {
        "pos": pos,
        "user": "alice",
        "tags": {"source:test", "trigger:printer.start_print"},
        "params": {"a": 1},
    }


def test_start_print_refuses_a_broken_before_print_started_script(
    printer, connection, printer_settings
):
    select_job(printer)
    printer_settings.values[("scripts", "failOnBrokenBeforePrintStarted")] = True
    printer_settings.validateScript = MagicMock(
        return_value={
            "valid": False,
            "error": "'gone' is undefined",
            "line": 3,
            "script_type": "gcode",
            "name": "beforePrintStarted",
        }
    )

    with pytest.raises(ScriptRenderError) as exc_info:
        printer.start_print()

    assert exc_info.value.name == "beforePrintStarted"
    assert exc_info.value.line == 3
    assert connection.calls_named("start_print") == []


def test_start_print_ignores_a_broken_script_when_the_setting_is_off(
    printer, connection, printer_settings
):
    select_job(printer)
    printer_settings.validateScript = MagicMock(
        return_value={
            "valid": False,
            "error": "boom",
            "line": 1,
            "script_type": "gcode",
            "name": "beforePrintStarted",
        }
    )

    printer.start_print()

    printer_settings.validateScript.assert_not_called()
    assert len(connection.calls_named("start_print")) == 1


def test_pause_print_is_a_noop_when_already_paused(printer, connection):
    connection.force_state(ConnectedPrinterState.PAUSED)

    printer.pause_print()

    assert connection.calls_named("pause_print") == []


def test_pause_print_delegates_while_printing(printer, connection):
    connection.force_state(ConnectedPrinterState.PRINTING)

    printer.pause_print(user="alice", params={"b": 2}, tags={"source:test"})

    call = last(connection, "pause_print")
    assert call.kwargs == {
        "user": "alice",
        "tags": {"source:test", "trigger:printer.pause_print"},
        "params": {"b": 2},
    }


def test_resume_print_requires_a_paused_connection(printer, connection):
    connection.force_state(ConnectedPrinterState.PRINTING)

    printer.resume_print()

    assert connection.calls_named("resume_print") == []


def test_resume_print_delegates_while_paused(printer, connection):
    connection.force_state(ConnectedPrinterState.PAUSED)

    printer.resume_print(user="alice", params={"c": 3}, tags={"source:test"})

    call = last(connection, "resume_print")
    assert call.kwargs == {
        "user": "alice",
        "tags": {"source:test", "trigger:printer.resume_print"},
        "params": {"c": 3},
    }


def test_cancel_print_delegates(printer, connection):
    connection.force_state(ConnectedPrinterState.PRINTING)

    printer.cancel_print(user="alice", params={"d": 4}, tags={"source:test"})

    call = last(connection, "cancel_print")
    assert call.kwargs == {
        "user": "alice",
        "tags": {"source:test", "trigger:printer.cancel_print"},
        "params": {"d": 4},
    }


def test_selected_file_for_a_local_job(printer):
    select_job(printer, owner="alice", size=4321)

    assert printer._selectedFile == {
        "filename": "folder/benchy.gcode",
        "filesize": 4321,
        "sd": False,
        "user": "alice",
        "estimatedPrintTime": None,
    }


def test_selected_file_for_a_printer_job(printer):
    select_job(
        printer,
        storage=FileDestinations.PRINTER,
        path="benchy.gcode",
        owner="alice",
    )

    selected = printer._selectedFile
    assert selected["filename"] == "benchy.gcode"
    assert selected["sd"] is True


def test_selected_file_without_a_job(printer):
    assert printer._selectedFile == {
        "filename": None,
        "filesize": None,
        "sd": None,
        "user": None,
        "estimatedPrintTime": None,
    }


@pytest.mark.parametrize(
    "sd, origin, path",
    [
        pytest.param(False, FileDestinations.LOCAL, "folder/benchy.gcode", id="local"),
        pytest.param(True, FileDestinations.PRINTER, "benchy.gcode", id="printer"),
    ],
)
def test_select_file_creates_and_selects_a_job(
    printer, connection, monkeypatch, sd, origin, path
):
    created = make_job(storage=origin, path=path, owner="alice")
    file_manager = MagicMock()
    file_manager.create_job.return_value = created
    server = types.ModuleType("octoprint.server")
    server.fileManager = file_manager
    monkeypatch.setitem(sys.modules, "octoprint.server", server)

    with pytest.warns(DeprecationWarning, match="select_file"):
        printer.select_file("benchy.gcode", sd, pos={"x": 1}, user="alice")

    file_manager.create_job.assert_called_once_with(origin, "benchy.gcode", owner="alice")
    call = last(connection, "set_job")
    assert call.args == (created,)
    assert call.kwargs["pos"] == {"x": 1}
    assert printer.current_job is created
    assert printer.get_current_job()["id"] == created.id


def test_selecting_a_file_records_a_complete_validation(printer, file_manager):
    job = select_job(printer)

    assert job.validation is not None
    assert job.validation.state == "ok"
    assert job.validation.markers == ["M84"]
    assert printer.get_current_data()["job"]["validation"] == {
        "state": "ok",
        "markers": ["M84"],
    }


def test_selecting_a_file_without_a_marker_is_incomplete(printer, file_manager):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")

    job = select_job(printer)

    assert job.validation.state == "incomplete"
    assert job.validation.markers == []
    assert printer.get_current_data()["job"]["validation"]["state"] == "incomplete"


@pytest.mark.parametrize(
    "content, state, markers",
    [
        pytest.param(
            b"G1 X0\nM84 ; disable motors\n" + b"; some_setting = value\n" * 1000,
            "ok",
            ["M84"],
            id="marker-before-long-config",
        ),
        pytest.param(
            b"G1 X0\nM104 S0\n\n; prusaslicer_config = begin\n"
            + b"; some_setting = value\n" * 1000
            + b"; prusaslicer_config = end\n",
            "ok",
            ["prusaslicer_config = begin"],
            id="prusaslicer-without-marker",
        ),
        pytest.param(
            b"; CONFIG_BLOCK_START\n; CONFIG_BLOCK_END\n; EXECUTABLE_BLOCK_START\n"
            b"G1 X0\nM73 P100 R0\n; EXECUTABLE_BLOCK_END\n\n",
            "ok",
            ["EXECUTABLE_BLOCK_END"],
            id="orcaslicer-bambu-without-marker",
        ),
        pytest.param(
            b"; CONFIG_BLOCK_START\n; CONFIG_BLOCK_END\n; EXECUTABLE_BLOCK_START\n"
            b"G1 X0\nG1 X1",
            "incomplete",
            [],
            id="orcaslicer-truncated",
        ),
        pytest.param(
            b"G1 X0\n; EXECUTABLE_BLOCK_END\n\n; filament used [mm] = 1\nM106 P3 S180\n",
            "ok",
            ["EXECUTABLE_BLOCK_END"],
            id="bambustudio-fan-command-after-footer",
        ),
        pytest.param(
            b"G1 X0\nM18\nM82 ;absolute extrusion mode\n;End of Gcode\n"
            + b";SETTING_3 {}\n" * 1000,
            "ok",
            ["End of Gcode"],
            id="cura-without-marker",
        ),
        pytest.param(
            b"; filament used [mm] = 1\nG1 X0 E1\n",
            "incomplete",
            [],
            id="footer-text-in-the-header",
        ),
        pytest.param(
            b"G1 X0\n" + b"; some_setting = value\n" * 1000,
            "incomplete",
            [],
            id="comments-without-marker-or-footer",
        ),
        pytest.param(
            b"G1 X0\n" + b"; some_setting = value\n" * 50000,
            "unverifiable",
            [],
            id="too-many-comments",
        ),
    ],
)
def test_validation_looks_past_trailing_comments(
    printer, file_manager, content, state, markers
):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(content)

    job = select_job(printer)

    assert job.validation.state == state
    assert job.validation.markers == markers


def test_validation_reads_through_the_file_manager(printer, file_manager):
    select_job(printer, path="/folder/benchy.gcode")

    file_manager.read_file.assert_called_with(
        FileDestinations.LOCAL, "folder/benchy.gcode"
    )


def test_unreadable_storage_is_unverifiable(printer, file_manager):
    file_manager.capabilities.return_value = MagicMock(
        path_on_disk=False, read_file=False
    )

    job = select_job(printer)

    assert job.validation.state == "unverifiable"


def test_a_read_error_is_unverifiable(printer, file_manager):
    file_manager.read_file.side_effect = OSError("gone")

    job = select_job(printer)

    assert job.validation.state == "unverifiable"


def test_an_unseekable_stream_is_unverifiable(printer, file_manager):
    class Unseekable:
        def seekable(self):
            return False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    file_manager.read_file.side_effect = lambda storage, path: Unseekable()

    job = select_job(printer)

    assert job.validation.state == "unverifiable"


def test_an_empty_marker_list_does_not_flag_the_file(printer, printer_settings):
    printer_settings.values[("files", "endOfFileMarkers")] = []

    job = select_job(printer)

    assert job.validation.state == "unverifiable"


def test_the_check_can_be_disabled(printer, printer_settings, connection):
    printer_settings.values[("files", "completenessCheck")] = False

    job = select_job(printer)

    assert job.validation is None
    connection.clear_calls()
    printer.start_print()
    assert len(connection.calls_named("start_print")) == 1


def test_select_with_print_refuses_an_incomplete_job(printer, file_manager, connection):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    job = make_job()
    connection.clear_calls()

    with pytest.raises(IncompleteGcodeFileError):
        printer.set_job(job, print_after_select=True)

    assert connection.calls_named("set_job") == []
    assert connection.calls_named("start_print") == []
    assert printer.current_job is None
    assert job.validation.state == "incomplete"


def test_select_with_print_can_force_an_incomplete_job(printer, file_manager, connection):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    job = make_job()
    connection.clear_calls()

    printer.set_job(job, print_after_select=True, force=True)

    assert printer.current_job is job
    assert job.validation.state == "incomplete"
    assert len(connection.calls_named("start_print")) == 1


def test_start_print_refuses_an_incomplete_job(printer, file_manager, connection):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    select_job(printer)
    connection.clear_calls()
    file_manager.delete_recovery_data.reset_mock()

    with pytest.raises(IncompleteGcodeFileError):
        printer.start_print()

    assert connection.calls_named("start_print") == []
    file_manager.delete_recovery_data.assert_not_called()


def test_start_print_can_force_an_incomplete_job(printer, file_manager, connection):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    select_job(printer)
    connection.clear_calls()

    printer.start_print(force=True)

    assert len(connection.calls_named("start_print")) == 1


def test_unverifiable_never_blocks_a_start(printer, file_manager, connection):
    file_manager.read_file.side_effect = OSError("gone")
    job = select_job(printer)
    assert job.validation.state == "unverifiable"
    connection.clear_calls()

    printer.start_print()

    assert len(connection.calls_named("start_print")) == 1


def test_a_restart_from_pause_is_not_gated(printer, file_manager, connection):
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    select_job(printer)
    connection.force_state(ConnectedPrinterState.PAUSED)
    connection.clear_calls()

    printer.start_print()

    assert len(connection.calls_named("start_print")) == 1


def test_a_resume_from_line_is_not_gated(printer, file_manager, connection):
    # resuming continues a job that was already accepted, and the resume
    # endpoint has no force flag, so the check must not strand it
    file_manager.read_file.side_effect = lambda storage, path: io.BytesIO(b"G1 X0 Y0\n")
    connection.supports_resume_from_line = True
    job = select_job(printer)
    assert job.validation.state == "incomplete"
    connection.clear_calls()

    printer.start_print(resume_line=2, preamble=["G28"])

    assert len(connection.calls_named("start_print")) == 1


# -- job identity ---------------------------------------------------------


def assert_uuid4(value):
    """Assert that ``value`` is the canonical text form of a UUID4."""

    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


def lifecycle_ids(events, names):
    return [payload["id"] for name in names for payload in events.payloads(name)]


def test_every_job_object_gets_its_own_uuid4():
    first = make_job()
    second = make_job(path="folder/other.gcode")

    assert_uuid4(first.id)
    assert_uuid4(second.id)
    assert first.id != second.id


def test_two_job_objects_for_the_same_file_get_different_ids():
    first = make_job()
    second = make_job()

    assert_uuid4(first.id)
    assert_uuid4(second.id)
    assert first.id != second.id


def test_job_id_cannot_be_reassigned():
    job = make_job()
    original = job.id

    with pytest.raises(ValidationError):
        job.id = str(uuid.uuid4())

    assert job.id == original


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("not-a-uuid", id="arbitrary-string"),
        pytest.param("6F1C3A1E-6A2E-4F7F-9D1E-2B8F9C0A4D61", id="uppercase"),
        pytest.param(
            "6f1c3a1e6a2e4f7f9d1e2b8f9c0a4d61",
            id="missing-hyphens",
        ),
        pytest.param(
            "urn:uuid:6f1c3a1e-6a2e-4f7f-9d1e-2b8f9c0a4d61",
            id="urn-prefix",
        ),
        pytest.param("00000000-0000-0000-0000-000000000000", id="nil"),
        pytest.param("6f1c3a1e-6a2e-1f7f-9d1e-2b8f9c0a4d61", id="version-1"),
        pytest.param("6f1c3a1e-6a2e-4f7f-0d1e-2b8f9c0a4d61", id="non-rfc-variant"),
        pytest.param("6f1c3a1e-6a2e-4f7f-9d1e-2b8f9c0a4d61\n", id="trailing-newline"),
    ],
)
def test_constructed_job_rejects_invalid_ids(value):
    with pytest.raises(ValidationError):
        make_job(id=value)


def test_constructed_job_accepts_a_canonical_uuid4_id():
    supplied = str(uuid.uuid4())

    job = make_job(id=supplied)

    assert job.id == supplied


def test_set_job_exposes_the_id_in_the_state_and_the_selection_event(printer, events):
    job = select_job(printer)

    assert_uuid4(job.id)
    assert printer.get_current_job()["id"] == job.id
    assert events.payloads(Events.FILE_SELECTED)[0]["id"] == job.id


def test_starting_the_job_keeps_the_id_when_the_owner_is_recorded(printer, events):
    job = select_job(printer)
    events.clear()

    printer.on_printer_job_started(user="alice")

    assert printer.current_job.owner == "alice"
    assert printer.get_current_job()["id"] == job.id
    assert events.payloads(Events.PRINT_STARTED)[0]["id"] == job.id


def test_update_job_user_keeps_the_id(printer):
    job = select_job(printer, owner="alice")

    printer._update_job_user("bob")

    assert printer.current_job.owner == "bob"
    assert printer.get_current_job()["id"] == job.id
    assert printer.get_current_data()["job"]["id"] == job.id


def test_pause_resume_and_restart_keep_the_id(printer, events):
    job = select_job(printer)
    events.clear()

    printer.on_printer_job_started()
    printer.on_printer_job_paused()
    printer.on_printer_job_resumed()
    printer.on_printer_job_started()  # a restart starts the same job again

    ids = lifecycle_ids(
        events,
        [Events.PRINT_STARTED, Events.PRINT_PAUSED, Events.PRINT_RESUMED],
    )
    assert ids == [job.id] * 4
    assert printer.get_current_job()["id"] == job.id


def test_a_reconnecting_client_sees_the_same_id(printer, printer_callback):
    job = select_job(printer)
    printer.on_printer_job_started()
    printer.on_printer_job_paused()
    printer.on_printer_job_resumed()

    printer.register_callback(printer_callback)
    printer.send_initial_callback(printer_callback)

    assert printer.get_current_data()["job"]["id"] == job.id
    assert printer_callback.initial_data[-1]["job"]["id"] == job.id


def test_the_connector_re_reporting_the_job_keeps_the_id(printer, events):
    job = select_job(printer)
    printer.on_printer_job_started()
    events.clear()

    # the connector reports the file it still has selected after a reconnect
    printer.on_printer_job_changed(job, user="alice")

    assert printer.get_current_job()["id"] == job.id
    assert events.payloads(Events.FILE_SELECTED)[0]["id"] == job.id


def test_cancelling_and_failing_report_the_same_id(printer, events, fake_threads):
    job = select_job(printer)
    printer.on_printer_job_started()
    events.clear()

    printer.on_printer_job_cancelled()
    fake_threads[-1].run()

    cancelled = events.payloads(Events.PRINT_CANCELLED)[0]
    failed = events.payloads(Events.PRINT_FAILED)[0]
    assert cancelled["id"] == job.id
    assert failed["id"] == job.id


def test_two_jobs_printing_the_same_file_get_different_ids(printer, events):
    first = select_job(printer, owner="alice")
    printer.on_printer_job_done()
    events.clear()

    second = select_job(printer, owner="alice")

    assert second.id != first.id
    assert printer.get_current_job()["id"] == second.id
    assert events.payloads(Events.FILE_SELECTED)[0]["id"] == second.id


def test_a_printer_storage_job_gets_an_id(printer, events):
    job = select_job(printer, storage=FileDestinations.PRINTER, path="benchy.gcode")

    assert_uuid4(job.id)
    assert printer.get_current_job()["id"] == job.id
    assert events.payloads(Events.FILE_SELECTED)[0]["id"] == job.id
