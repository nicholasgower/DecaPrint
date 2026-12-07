"""Fixtures for the software update plugin tests."""

import threading

import pytest
from _doubles import FakeSettings, RecordedThread, make_plugin


@pytest.fixture
def plugin_settings(tmp_path):
    return FakeSettings(basefolder=tmp_path)


@pytest.fixture
def make_update_plugin(tmp_path):
    def factory(**kwargs):
        return make_plugin(tmp_path, **kwargs)

    return factory


@pytest.fixture
def fake_threads(monkeypatch):
    RecordedThread.instances = []
    monkeypatch.setattr(threading, "Thread", RecordedThread)
    return RecordedThread
