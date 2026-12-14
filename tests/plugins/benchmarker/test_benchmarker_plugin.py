"""Unit tests for the Benchmarker plugin's real printer/job factories."""

import logging
import os
from types import SimpleNamespace
from unittest import mock

import pytest
from _fakes.printer import (
    FakeSettings,
    PrinterEventManager,
    RecordingPluginManager,
    make_file_manager,
)

import octoprint.server as server_module
from octoprint.plugins.benchmarker import GENERATED_LINE, BenchmarkerPlugin
from octoprint.plugins.benchmarker.benchmark import BenchmarkError


@pytest.fixture
def patched_server(monkeypatch, tmp_path):
    settings = FakeSettings()
    settings.getBaseFolder = lambda folder: str(tmp_path / folder)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(server_module, "settings", lambda: settings)
    monkeypatch.setattr(server_module, "fileManager", make_file_manager())
    monkeypatch.setattr(server_module, "analysisQueue", mock.MagicMock())
    profile_manager = mock.MagicMock()
    profile_manager.get.return_value = {"id": "_default"}
    monkeypatch.setattr(server_module, "printerProfileManager", profile_manager)

    import octoprint.printer.standard as standard

    monkeypatch.setattr(standard, "settings", lambda: settings)
    monkeypatch.setattr(standard, "plugin_manager", lambda: RecordingPluginManager())
    monkeypatch.setattr(standard, "eventManager", lambda: PrinterEventManager())
    return settings


def make_plugin(virtual_enabled=True):
    plugin = BenchmarkerPlugin()
    plugin._identifier = "benchmarker"
    plugin._logger = logging.getLogger("tests.benchmarker_plugin")
    plugin._settings = SimpleNamespace(global_get=lambda path, *a, **k: virtual_enabled)
    return plugin


def test_make_printer_creates_bench_printer(patched_server):
    plugin = make_plugin()

    printer = plugin._make_printer(1, "bench-1", "VIRTUAL2")

    assert printer.printer_id == "bench-1"
    assert printer.printer_name == "Benchmark 2"
    assert printer.printer_profile_id == "_default"


def test_make_printer_requires_virtual_plugin(patched_server):
    plugin = make_plugin(virtual_enabled=False)

    with pytest.raises(BenchmarkError, match="Virtual Printer plugin is disabled"):
        plugin._make_printer(0, "bench-0", "VIRTUAL")


def test_prepare_job_file_writes_generated_lines(patched_server, tmp_path):
    plugin = make_plugin()
    added_file, path_on_disk, lines, line_length = plugin._prepare_job_file(100)

    with open(path_on_disk, encoding="utf-8") as f:
        content = f.read()

    assert lines == 100
    assert line_length == len(GENERATED_LINE)
    assert content == GENERATED_LINE * 100
    assert added_file.endswith(".gcode")

    # second call with same line count reuses the generated file
    again = plugin._prepare_job_file(100)
    assert again[0] == added_file

    # a different line count replaces it and cleans up the old registration
    replaced, replaced_path, replaced_lines, _ = plugin._prepare_job_file(200)
    assert replaced_lines == 200
    assert replaced_path != path_on_disk
    server_module.fileManager.remove_file.assert_called()


def test_shutdown_removes_generated_file(patched_server, tmp_path):
    plugin = make_plugin()
    added_file, path_on_disk, _lines, _line_length = plugin._prepare_job_file(100)

    plugin.on_shutdown()

    server_module.fileManager.remove_file.assert_called_with("local", added_file)
    assert not os.path.exists(path_on_disk)


def test_failed_registration_removes_generated_file(patched_server, tmp_path):
    from octoprint.plugins.benchmarker import GENERATED_FILENAME

    plugin = make_plugin()
    server_module.fileManager.add_file.side_effect = RuntimeError("cannot add")

    with pytest.raises(RuntimeError):
        plugin._prepare_job_file(100)

    data_folder = tmp_path / "data"
    assert not any(
        name.startswith(GENERATED_FILENAME) for name in os.listdir(data_folder)
    )


def test_make_job_uses_prepared_file(patched_server):
    plugin = make_plugin()
    added_file, _path, _lines, _len = plugin._prepare_job_file(100)

    plugin._make_job("bench-0")

    server_module.fileManager.create_job.assert_called_with(
        "local", added_file, printer_id="bench-0"
    )
