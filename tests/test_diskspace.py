import errno
import logging
import os
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from _fakes.events import RecordingEventManager

import octoprint.diskspace as diskspace
import octoprint.events
from octoprint.events import Events


@pytest.fixture(autouse=True)
def _reset_monitor():
    diskspace.reset_monitor()
    yield
    diskspace.reset_monitor()


class FakeSettings:
    def __init__(
        self,
        uploads,
        configfile,
        *,
        warning=2000,
        critical=1000,
        hysteresis=500,
    ):
        self.uploads = str(uploads)
        self._configfile = str(configfile)
        self.values = {
            ("server", "diskspace", "warning"): warning,
            ("server", "diskspace", "critical"): critical,
            ("server", "diskspace", "hysteresis"): hysteresis,
        }

    def getInt(self, path):
        return self.values[tuple(path)]

    def getBaseFolder(self, folder, create=True, check_writable=True):
        if folder == "uploads":
            return self.uploads
        if folder == "base":
            return os.path.dirname(self._configfile)
        raise KeyError(folder)


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def events(monkeypatch):
    manager = RecordingEventManager()
    monkeypatch.setattr(octoprint.events, "_instance", manager)
    return manager


@pytest.fixture
def paths(tmp_path):
    uploads = tmp_path / "uploads"
    config_dir = tmp_path / "config"
    uploads.mkdir()
    config_dir.mkdir()
    configfile = config_dir / "config.yaml"
    return uploads, configfile


def set_devices(monkeypatch, uploads, configfile, mapping):
    def key(path):
        return os.path.normcase(os.path.abspath(str(path)))

    config_dir = os.path.dirname(key(configfile))
    by_path = {
        key(uploads): mapping["uploads"],
        config_dir: mapping["configuration"],
    }

    def fake_device(path):
        return ("dev", by_path[key(path)])

    monkeypatch.setattr(diskspace, "_device_key", fake_device)


def install_disk_usage(monkeypatch, values, calls=None):
    def fake_disk_usage(path):
        if calls is not None:
            calls.append(path)
        value = values[path]
        if isinstance(value, BaseException):
            raise value
        return SimpleNamespace(total=10000, used=10000 - value, free=value)

    monkeypatch.setattr(diskspace.shutil, "disk_usage", fake_disk_usage)


def test_warning_crossing_fires_once_and_critical_escalates(
    tmp_path, paths, monkeypatch, caplog, events
):
    uploads, configfile = paths
    settings = FakeSettings(uploads, configfile)
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    state = {"free": 1500}
    calls = []
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: (
            calls.append(path) or SimpleNamespace(total=10000, used=0, free=state["free"])
        ),
    )
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    result = monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS]
    assert result.level == diskspace.LEVEL_WARNING
    assert result.free == 1500
    assert calls == [str(uploads)]

    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    payload = events.payloads(Events.DISK_SPACE_LOW)[0]
    assert payload["level"] == "warning"
    assert payload["areas"] == ["configuration", "uploads"]
    assert payload["free"] == 1500
    assert payload["threshold"] == 2000
    assert payload["warning"] == 2000
    assert payload["critical"] == 1000
    assert str(tmp_path) not in repr(payload)
    assert caplog.text.count("Low disk space on") == 1

    # Same level again: no duplicate event or log, and cached stat reused.
    monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert caplog.text.count("Low disk space on") == 1

    state["free"] = 900
    result = monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS]
    assert result.level == diskspace.LEVEL_CRITICAL
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 2
    assert events.payloads(Events.DISK_SPACE_LOW)[-1]["level"] == "critical"
    assert caplog.text.count("critically low") == 1

    monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 2
    assert caplog.text.count("critically low") == 1


def test_warning_clears_and_rearms_with_hysteresis(paths, monkeypatch, caplog, events):
    caplog.set_level(logging.INFO)
    uploads, configfile = paths
    settings = FakeSettings(
        uploads, configfile, warning=2000, critical=1000, hysteresis=500
    )
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    state = {"free": 1500}
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=state["free"]),
    )
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert events.payloads(Events.DISK_SPACE_RECOVERED) == []

    # Above the warning threshold but inside the hysteresis margin: stays warned.
    state["free"] = 2200
    result = monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS]
    assert result.level == diskspace.LEVEL_WARNING
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert events.payloads(Events.DISK_SPACE_RECOVERED) == []

    # Reaching warning + hysteresis clears the warning and fires recovered.
    state["free"] = 2500
    result = monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS]
    assert result.level == diskspace.LEVEL_NORMAL
    assert len(events.payloads(Events.DISK_SPACE_RECOVERED)) == 1
    recovered = events.payloads(Events.DISK_SPACE_RECOVERED)[0]
    assert recovered["level"] == "normal"
    assert recovered["threshold"] == 0
    assert caplog.text.count("Disk space recovered") == 1

    # Back below the threshold: the warning re-arms and fires again.
    state["free"] = 1500
    monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 2


def test_critical_clears_with_hysteresis_before_warning_clears(
    paths, monkeypatch, events
):
    uploads, configfile = paths
    settings = FakeSettings(
        uploads, configfile, warning=2000, critical=1000, hysteresis=500
    )
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    state = {"free": 900}
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=state["free"]),
    )
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)
    monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1

    # Inside the critical hysteresis margin: still critical.
    state["free"] = 1200
    assert (
        monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS].level
        == diskspace.LEVEL_CRITICAL
    )
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1

    # Past critical + hysteresis but still below warning + hysteresis: warning.
    state["free"] = 1800
    assert (
        monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS].level
        == diskspace.LEVEL_WARNING
    )
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 2
    assert events.payloads(Events.DISK_SPACE_LOW)[-1]["level"] == "warning"

    state["free"] = 2600
    assert (
        monitor.check_all(force=True)[diskspace.PURPOSE_UPLOADS].level
        == diskspace.LEVEL_NORMAL
    )
    assert len(events.payloads(Events.DISK_SPACE_RECOVERED)) == 1


def test_different_filesystems_are_reported_separately(
    tmp_path, paths, monkeypatch, events
):
    uploads, configfile = paths
    config_dir = os.path.dirname(str(configfile))
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 2})
    state = {"uploads": 1500, "configuration": 6000}
    calls = []

    def fake_disk_usage(path):
        calls.append(path)
        key = (
            "uploads"
            if os.path.abspath(path) == os.path.abspath(str(uploads))
            else "configuration"
        )
        return SimpleNamespace(total=10000, used=0, free=state[key])

    monkeypatch.setattr(diskspace.shutil, "disk_usage", fake_disk_usage)
    settings = FakeSettings(uploads, configfile)
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    results = monitor.check_all(force=True)
    assert results[diskspace.PURPOSE_UPLOADS].level == diskspace.LEVEL_WARNING
    assert results[diskspace.PURPOSE_CONFIGURATION].level == diskspace.LEVEL_NORMAL
    assert sorted(calls) == sorted([str(uploads), config_dir])
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert events.payloads(Events.DISK_SPACE_LOW)[0]["areas"] == ["uploads"]

    # The second filesystem crosses its own threshold independently.
    state["configuration"] = 800
    results = monitor.check_all(force=True)
    assert results[diskspace.PURPOSE_CONFIGURATION].level == diskspace.LEVEL_CRITICAL
    assert results[diskspace.PURPOSE_UPLOADS].level == diskspace.LEVEL_WARNING
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 2
    second = events.payloads(Events.DISK_SPACE_LOW)[1]
    assert second["areas"] == ["configuration"]
    assert second["level"] == "critical"

    # Recovery on one filesystem does not clear the other.
    state["uploads"] = 6000
    results = monitor.check_all(force=True)
    assert len(events.payloads(Events.DISK_SPACE_RECOVERED)) == 1
    assert events.payloads(Events.DISK_SPACE_RECOVERED)[0]["areas"] == ["uploads"]
    assert results[diskspace.PURPOSE_CONFIGURATION].level == diskspace.LEVEL_CRITICAL


def test_shared_filesystem_is_checked_once(paths, monkeypatch, events):
    uploads, configfile = paths
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    calls = []
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: (
            calls.append(path) or SimpleNamespace(total=10000, used=0, free=1500)
        ),
    )
    settings = FakeSettings(uploads, configfile)
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    results = monitor.check_all(force=True)

    assert calls == [str(uploads)]
    assert results[diskspace.PURPOSE_UPLOADS].level == diskspace.LEVEL_WARNING
    assert results[diskspace.PURPOSE_CONFIGURATION].level == diskspace.LEVEL_WARNING
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert events.payloads(Events.DISK_SPACE_LOW)[0]["areas"] == [
        "configuration",
        "uploads",
    ]


def test_checks_are_cached_between_polls(paths, monkeypatch):
    uploads, configfile = paths
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    calls = []
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: (
            calls.append(path) or SimpleNamespace(total=10000, used=0, free=5000)
        ),
    )
    clock = FakeClock()
    settings = FakeSettings(uploads, configfile)
    monitor = diskspace.DiskSpaceMonitor(lambda: settings, clock=clock)

    monitor.check_all()
    monitor.check_all()
    assert len(calls) == 1

    clock.now += 6
    monitor.check_all()
    assert len(calls) == 2

    monitor.check_all(force=True)
    assert len(calls) == 3


def test_failed_disk_usage_fails_open(paths, monkeypatch, events, caplog):
    uploads, configfile = paths
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    install_disk_usage(monkeypatch, {str(uploads): OSError("cannot stat")})
    settings = FakeSettings(uploads, configfile)
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    assert monitor.check_all(force=True) == {}
    assert events.fired == []
    assert "Low disk space" not in caplog.text


def test_ensure_free_space_refuses_at_critical_with_actionable_error(
    paths, monkeypatch, events, caplog
):
    uploads, configfile = paths
    settings = FakeSettings(uploads, configfile)
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 1})
    state = {"free": 900}
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=state["free"]),
    )
    monitor = diskspace.DiskSpaceMonitor(lambda: settings, cache_seconds=0)

    with pytest.raises(diskspace.LowDiskSpaceError) as exc:
        diskspace.ensure_free_space(
            diskspace.PURPOSE_UPLOADS,
            str(uploads),
            settings_obj=settings,
            monitor=monitor,
        )

    assert exc.value.purpose == diskspace.PURPOSE_UPLOADS
    assert exc.value.free == 900
    assert exc.value.threshold == 1000
    assert "Not enough free disk space to upload files" in str(exc.value)
    assert "Free up disk space and try again" in str(exc.value)
    assert str(uploads) not in str(exc.value)
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert "critically low" in caplog.text

    # Above critical but still warning: the write is allowed.
    state["free"] = 1500
    result = diskspace.ensure_free_space(
        diskspace.PURPOSE_UPLOADS,
        str(uploads),
        settings_obj=settings,
        monitor=monitor,
    )
    assert result.level == diskspace.LEVEL_WARNING

    state["free"] = 5000
    result = diskspace.ensure_free_space(
        diskspace.PURPOSE_CONFIGURATION,
        os.path.dirname(str(configfile)),
        settings_obj=settings,
        action="save the configuration",
        monitor=monitor,
    )
    assert result.level == diskspace.LEVEL_NORMAL


def test_ensure_free_space_action_for_configuration(paths, monkeypatch):
    uploads, configfile = paths
    settings = FakeSettings(uploads, configfile)
    set_devices(monkeypatch, uploads, configfile, {"uploads": 1, "configuration": 2})
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=1),
    )
    monitor = diskspace.DiskSpaceMonitor(lambda: settings)

    with pytest.raises(diskspace.LowDiskSpaceError) as exc:
        diskspace.ensure_free_space(
            diskspace.PURPOSE_CONFIGURATION,
            os.path.dirname(str(configfile)),
            settings_obj=settings,
            monitor=monitor,
        )
    assert "save the configuration" in str(exc.value)


def test_is_no_space_error_follows_the_cause_chain():
    class StorageError(Exception):
        def __init__(self, message, cause=None):
            super().__init__(message)
            self.cause = cause

    assert diskspace.is_no_space_error(OSError(errno.ENOSPC, "full"))
    assert diskspace.is_no_space_error(
        StorageError("save failed", OSError(errno.ENOSPC, "full"))
    )
    assert isinstance(diskspace.LowDiskSpaceError("full disk"), OSError)
    assert diskspace.is_no_space_error(diskspace.LowDiskSpaceError("full disk"))
    assert not diskspace.is_no_space_error(OSError(errno.EACCES, "denied"))
    assert not diskspace.is_no_space_error(ValueError("other"))


def test_settings_save_refuses_to_write_when_disk_is_critical(
    settings_manager, monkeypatch, events, caplog
):
    settings_manager.set(["api", "allowCrossOrigin"], True)
    config_path = settings_manager._configfile
    before = open(config_path, "rb").read() if os.path.exists(config_path) else None
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=900),
    )

    with pytest.raises(diskspace.LowDiskSpaceError) as exc:
        settings_manager.save()

    assert "save the configuration" in str(exc.value)
    after = open(config_path, "rb").read() if os.path.exists(config_path) else None
    assert after == before
    assert len(events.payloads(Events.DISK_SPACE_LOW)) == 1
    assert "critically low" in caplog.text


def test_settings_save_converts_no_space_write_error(settings_manager, monkeypatch):
    @contextmanager
    def failing_atomic_write(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")
        yield  # pragma: no cover

    monkeypatch.setattr("octoprint.settings.atomic_write", failing_atomic_write)

    with pytest.raises(diskspace.LowDiskSpaceError) as exc:
        settings_manager.save(force=True)

    assert "save the configuration" in str(exc.value)
    assert "Free up disk space" in str(exc.value)
