"""Recovery data recorded by the printer while a job is running.

The printer only writes the recovery position; reading it back and resuming
belongs to the file manager and the connector. These tests pin the write side
and the failure modes.
"""

from _fakes.printer import make_job

from octoprint.filemanager import FileDestinations, NoSuchStorage


def test_recovery_position_is_recorded_for_a_local_job(printer, file_manager):
    job = make_job()

    printer.on_printer_record_recovery_position(job, 1234)

    file_manager.save_recovery_data.assert_called_once_with(
        FileDestinations.LOCAL, "folder/benchy.gcode", 1234
    )


def test_recovery_position_is_recorded_for_a_printer_job(printer, file_manager):
    job = make_job(storage=FileDestinations.PRINTER, path="folder/benchy.gcode")

    printer.on_printer_record_recovery_position(job, 42)

    file_manager.save_recovery_data.assert_called_once_with(
        FileDestinations.PRINTER, "folder/benchy.gcode", 42
    )


def test_missing_storage_during_recovery_is_ignored(printer, file_manager):
    file_manager.save_recovery_data.side_effect = NoSuchStorage("gone")

    printer.on_printer_record_recovery_position(make_job(), 1)

    file_manager.save_recovery_data.assert_called_once()


def test_unexpected_recovery_errors_are_logged(printer, file_manager, caplog):
    file_manager.save_recovery_data.side_effect = RuntimeError("disk full")

    printer.on_printer_record_recovery_position(make_job(), 1)

    assert "Error while trying to persist print recovery data" in caplog.text


def test_metadata_events_refresh_the_selected_job_data(printer, connection, events):
    job = make_job()
    printer.set_job(job)
    job.size = 999
    events.clear()

    printer._on_event_MetadataAnalysisFinished(None, {})
    printer._on_event_MetadataStatisticsUpdated(None, {})

    assert printer.get_current_job()["file"]["size"] == 999
    assert events.fired == []


def test_job_display_falls_back_to_the_file_name(printer):
    job = make_job()
    job.display = None

    printer.set_job(job)

    assert printer.get_current_job()["file"]["display"] == "benchy.gcode"
