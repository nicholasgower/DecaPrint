"""Shared fixtures for the test suite.

Reusable doubles live in ``tests/_fakes``. Fixtures here only wire them to
temporary state, so tests do not have to build the same scaffolding twice.
"""

import pytest
from _fakes.events import RecordingEventManager
from _fakes.plugins import RecordingPluginManager

import octoprint.settings


@pytest.fixture
def basedir(tmp_path):
    """An isolated basedir for settings, storage and plugins."""
    path = tmp_path / "basedir"
    path.mkdir()
    return path


@pytest.fixture
def settings_manager(basedir, monkeypatch):
    """A fresh :class:`Settings` singleton bound to ``basedir``.

    The module level ``settings()`` helper caches its instance, so the cache is
    reset before and after the test to keep tests independent.
    """
    monkeypatch.setattr(octoprint.settings, "_instance", None)
    manager = octoprint.settings.Settings(basedir=str(basedir))
    yield manager
    monkeypatch.setattr(octoprint.settings, "_instance", None)


@pytest.fixture
def recording_events():
    """An event manager double that records ``(event, payload)`` tuples."""
    return RecordingEventManager()


@pytest.fixture
def recording_plugin_manager():
    """A plugin manager double with configurable hooks."""
    return RecordingPluginManager()
