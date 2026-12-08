"""Fixtures for the printer core tests.

Only tests under ``tests/printer`` use these; the doubles themselves live in
``tests/_fakes/printer.py``.
"""

from unittest.mock import MagicMock

import pytest
from _fakes.plugins import RecordingPluginManager
from _fakes.printer import (
    FakeSettings,
    PrinterEventManager,
    RecordingPrinterCallback,
    make_file_manager,
)
from _fakes.printer import (
    build_printer as create_printer,
)


@pytest.fixture
def printer_settings():
    return FakeSettings()


@pytest.fixture
def events():
    return PrinterEventManager()


@pytest.fixture
def plugin_manager():
    return RecordingPluginManager()


@pytest.fixture
def file_manager():
    return make_file_manager()


@pytest.fixture
def analysis_queue():
    return MagicMock()


@pytest.fixture
def profile_manager():
    manager = MagicMock()
    manager.get_current_or_default.return_value = {"id": "_default"}
    return manager


@pytest.fixture
def fake_threads():
    return []


@pytest.fixture
def build_printer(
    monkeypatch,
    printer_settings,
    events,
    plugin_manager,
    file_manager,
    analysis_queue,
    profile_manager,
    fake_threads,
):
    """Factory returning a printer, optionally configured per test."""

    def factory(**overrides):
        overrides.setdefault("settings", printer_settings)
        overrides.setdefault("events", events)
        overrides.setdefault("plugin_manager", plugin_manager)
        overrides.setdefault("file_manager", file_manager)
        overrides.setdefault("analysis_queue", analysis_queue)
        overrides.setdefault("profile_manager", profile_manager)
        overrides.setdefault("threads", fake_threads)
        return create_printer(monkeypatch, **overrides)

    return factory


@pytest.fixture
def printer(build_printer):
    """A printer connected to a fake connection in the operational state."""

    return build_printer()


@pytest.fixture
def connection(printer):
    return printer.current_connection


@pytest.fixture
def printer_callback():
    return RecordingPrinterCallback()
