__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import os
import re
import threading
from types import SimpleNamespace
from unittest import mock

import pytest
from _fakes.events import RecordingEventManager

import octoprint.plugin
import octoprint.timelapse as tl
import octoprint.webcams
from octoprint.events import Events
from octoprint.schema.config.webcam import RenderAfterPrintEnum


class TimelapseEvents(RecordingEventManager):
    """Event manager double with the subscribe/unsubscribe names timelapse uses."""

    def subscribe(self, event, callback):
        self.registrations.append((event, callback))

    def unsubscribe(self, event, callback):
        self.registrations = [
            entry for entry in self.registrations if entry != (event, callback)
        ]


class FakeWebcamConfig:
    def __init__(self, can_snapshot=True, **kwargs):
        self.name = "classic"
        self.displayName = "Classic Webcam"
        self.snapshotDisplay = "http://example.invalid/snapshot"
        self.canSnapshot = can_snapshot
        self.flipH = False
        self.flipV = False
        self.rotate90 = False
        self.compat = None
        for key, value in kwargs.items():
            setattr(self, key, value)


class FakeProvider:
    def __init__(self):
        self.chunks = [b"frame"]
        self.error = None
        self.calls = []

    def take_webcam_snapshot(self, name):
        self.calls.append(name)
        if self.error is not None:
            raise self.error
        return iter(self.chunks)


class FakeWebcam:
    def __init__(self, can_snapshot=True, **config_kwargs):
        self.config = FakeWebcamConfig(can_snapshot=can_snapshot, **config_kwargs)
        self.providerIdentifier = "classicwebcam"
        self.providerPlugin = FakeProvider()


class FakeSettings:
    def __init__(self, capture_dir, movie_dir, values=None):
        self.capture_dir = capture_dir
        self.movie_dir = movie_dir
        self.values = values or {}
        self.set_calls = []
        self.saved = 0

    def getBaseFolder(self, folder, check_writable=True):
        if folder == "timelapse_tmp":
            return str(self.capture_dir)
        return str(self.movie_dir)

    def get(self, path, merged=False):
        return self.values.get(tuple(path))

    def getBoolean(self, path):
        return bool(self.values.get(tuple(path), False))

    def getInt(self, path):
        return int(self.values.get(tuple(path), 0))

    def set(self, path, value):
        self.set_calls.append((tuple(path), value))

    def save(self):
        self.saved += 1


class Harness:
    def __init__(self, capture_dir, movie_dir, webcam, events, monkeypatch):
        self.capture_dir = capture_dir
        self.movie_dir = movie_dir
        self.webcam = webcam
        self.provider = webcam.providerPlugin
        self.events = events
        self.settings = FakeSettings(capture_dir, movie_dir)
        self._monkeypatch = monkeypatch
        self._timelapses = []
        self._render_calls = []
        self._render_event = threading.Event()

    def make(self, **kwargs):
        timelapse = tl.Timelapse(**kwargs)
        self._timelapses.append(timelapse)
        return timelapse

    def fake_render(self, name, gcode=None, postfix=None, fps=None):
        self._render_calls.append(
            SimpleNamespace(name=name, gcode=gcode, postfix=postfix, fps=fps)
        )
        self._render_event.set()

    def wait_for_render(self):
        return self._render_event.wait(10)

    def drain(self, timelapse):
        done = threading.Event()
        timelapse._capture_queue.put(
            {
                "type": timelapse.QUEUE_ENTRY_TYPE_CALLBACK,
                "callback": done.set,
            }
        )
        assert done.wait(10), "the capture queue worker did not drain"

    def stop(self):
        for timelapse in self._timelapses:
            timelapse._capture_queue_active = False
            timelapse._capture_queue.put({"type": "shutdown"})


@pytest.fixture
def harness(tmp_path, monkeypatch):
    capture_dir = tmp_path / "capture"
    capture_dir.mkdir()
    movie_dir = tmp_path / "movies"
    movie_dir.mkdir()

    webcam = FakeWebcam()
    events = TimelapseEvents()

    plugin_manager = SimpleNamespace(get_hooks=lambda hook: {})

    monkeypatch.setattr(tl, "settings", lambda: None)
    monkeypatch.setattr(tl, "get_snapshot_webcam", lambda *args, **kwargs: webcam)
    monkeypatch.setattr(tl, "plugin_manager", lambda: plugin_manager)
    monkeypatch.setattr(octoprint.plugin, "plugin_manager", lambda: plugin_manager)
    monkeypatch.setattr(tl, "eventManager", lambda: events)
    monkeypatch.setattr(tl, "current", None)
    monkeypatch.setattr(tl, "current_render_job", None)

    fixture = Harness(capture_dir, movie_dir, webcam, events, monkeypatch)
    monkeypatch.setattr(tl, "settings", lambda: fixture.settings)
    monkeypatch.setattr(tl, "render_unrendered_timelapse", fixture.fake_render)
    yield fixture
    fixture.stop()


# -- start / stop / capture -------------------------------------------------


def test_start_timelapse_builds_the_file_prefix(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("/some/dir/benchy_v2.gcode")

    assert timelapse.prefix is not None
    assert re.fullmatch(r"benchy_v2_\d{14}", timelapse.prefix)
    assert timelapse._in_timelapse is True


def test_capture_image_names_frames_sequentially(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    first = timelapse.capture_image()
    second = timelapse.capture_image()

    assert os.path.basename(first) == f"{timelapse.prefix}-0.jpg"
    assert os.path.basename(second) == f"{timelapse.prefix}-1.jpg"
    assert os.path.dirname(first) == str(harness.capture_dir)


def test_capture_image_without_start_only_warns(harness, caplog):
    timelapse = harness.make()

    assert timelapse.capture_image() is None
    assert "image number is unset" in caplog.text


def test_perform_capture_writes_all_chunks(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    harness.provider.chunks = [b"a", b"b", b"c"]
    filename = os.path.join(str(harness.capture_dir), "benchy-0.jpg")

    assert timelapse._perform_capture(filename) is True
    assert (harness.capture_dir / "benchy-0.jpg").read_bytes() == b"abc"
    assert timelapse._capture_success == 1
    assert timelapse._capture_errors == 0


def test_perform_capture_fires_capture_events(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    filename = os.path.join(str(harness.capture_dir), "benchy-0.jpg")

    timelapse._perform_capture(filename)

    assert harness.events.names() == [
        Events.CAPTURE_START,
        Events.CAPTURE_DONE,
    ]
    assert harness.events.payloads(Events.CAPTURE_START)[0] == {"file": filename}


def test_perform_capture_failure_fires_event_and_onerror(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    harness.provider.error = OSError("camera offline")
    onerror = []

    result = timelapse._perform_capture(
        os.path.join(str(harness.capture_dir), "benchy-0.jpg"),
        onerror=lambda: onerror.append(True),
    )

    assert result is False
    assert onerror == [True]
    assert timelapse._capture_errors == 1
    payload = harness.events.payloads(Events.CAPTURE_FAILED)[0]
    assert payload["error"] == "camera offline"
    assert payload["webcamDisplay"] == "Classic Webcam"
    assert payload["snapshotDisplay"] == "http://example.invalid/snapshot"
    assert payload["webcamProvider"] == "classicwebcam"


def test_perform_capture_reports_a_write_error(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    # The directory does not exist, so opening the frame fails.
    missing = os.path.join(str(harness.capture_dir), "nope", "benchy-0.jpg")

    assert timelapse._perform_capture(missing) is False
    assert timelapse._capture_errors == 1
    assert timelapse._capture_success == 0
    assert harness.events.names() == [
        Events.CAPTURE_START,
        Events.CAPTURE_FAILED,
    ]


def test_capture_hooks_run_and_errors_are_swallowed(harness, caplog):
    seen = []

    def pre_hook(filename):
        seen.append(("pre", os.path.basename(filename)))

    def failing_pre_hook(filename):
        raise RuntimeError("pre hook broken")

    def post_hook(filename, success):
        seen.append(("post", os.path.basename(filename), success))

    hooks = {
        "octoprint.timelapse.capture.pre": {
            "ok": pre_hook,
            "broken": failing_pre_hook,
        },
        "octoprint.timelapse.capture.post": {"ok": post_hook},
    }
    harness._monkeypatch.setattr(
        octoprint.plugin,
        "plugin_manager",
        lambda: SimpleNamespace(get_hooks=lambda hook: hooks.get(hook, {})),
    )

    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    filename = os.path.join(str(harness.capture_dir), "benchy-0.jpg")

    assert timelapse._perform_capture(filename) is True
    assert ("pre", "benchy-0.jpg") in seen
    assert ("post", "benchy-0.jpg", True) in seen
    assert "pre hook broken" in caplog.text


def test_capture_queue_worker_writes_frames(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    harness.provider.chunks = [b"frame"]

    timelapse.capture_image()
    timelapse.capture_image()
    harness.drain(timelapse)

    assert sorted(p.name for p in harness.capture_dir.iterdir()) == [
        f"{timelapse.prefix}-0.jpg",
        f"{timelapse.prefix}-1.jpg",
    ]


def test_on_capture_error_decrements_the_image_number(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    timelapse._image_number = 3

    timelapse._on_capture_error()
    timelapse._on_capture_error()
    timelapse._on_capture_error()
    timelapse._on_capture_error()

    assert timelapse._image_number == 0


def test_stop_timelapse_without_frames_does_not_render(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    timelapse.stop_timelapse()
    harness.drain(timelapse)

    assert harness._render_calls == []
    assert Events.MOVIE_FAILED not in harness.events.names()
    assert timelapse._in_timelapse is False


def test_stop_timelapse_with_only_errors_reports_no_frames(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    prefix = timelapse.prefix
    timelapse._capture_errors = 2

    timelapse.stop_timelapse()
    harness.drain(timelapse)

    assert harness._render_calls == []
    payload = harness.events.payloads(Events.MOVIE_FAILED)[0]
    assert payload["reason"] == "no_frames"
    assert payload["movie_prefix"] == prefix


def test_stop_timelapse_renders_on_success(harness):
    timelapse = harness.make(fps=30)
    timelapse.start_timelapse("benchy.gcode")
    prefix = timelapse.prefix
    timelapse._capture_success = 1

    timelapse.stop_timelapse(success=True)

    assert harness.wait_for_render()
    call = harness._render_calls[0]
    assert call.name == prefix
    assert call.gcode == "benchy.gcode"
    assert call.postfix is None
    assert call.fps == 30
    assert timelapse.prefix is None


def test_stop_timelapse_marks_failed_prints(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    timelapse._capture_success = 1

    timelapse.stop_timelapse(success=False)

    assert harness.wait_for_render()
    assert harness._render_calls[0].postfix == "-fail"


def test_stop_timelapse_without_movie_keeps_rendering_out(harness):
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    timelapse._capture_success = 1

    timelapse.stop_timelapse(do_create_movie=False)
    harness.drain(timelapse)

    assert harness._render_calls == []
    assert timelapse.prefix is None


@pytest.mark.parametrize(
    ["event", "render_after_print", "expected"],
    [
        (Events.PRINT_DONE, RenderAfterPrintEnum.always, True),
        (Events.PRINT_DONE, RenderAfterPrintEnum.success, True),
        (Events.PRINT_DONE, RenderAfterPrintEnum.failure, False),
        (Events.PRINT_FAILED, RenderAfterPrintEnum.always, True),
        (Events.PRINT_FAILED, RenderAfterPrintEnum.success, False),
        (Events.PRINT_FAILED, RenderAfterPrintEnum.failure, True),
        (Events.PRINT_DONE, RenderAfterPrintEnum.off, False),
    ],
)
def test_render_after_print_selection(harness, event, render_after_print, expected):
    timelapse = harness.make(render_after_print=render_after_print)
    timelapse.start_timelapse("benchy.gcode")
    timelapse._capture_success = 1

    timelapse.on_print_done(event, {})

    if expected:
        assert harness.wait_for_render()
    else:
        # Wait for the stop sequence to settle, then make sure nothing rendered.
        harness.drain(timelapse)
        harness.stop()
    assert bool(harness._render_calls) is expected


def test_copying_post_roll_duplicates_the_last_frame(harness):
    timelapse = harness.make(post_roll=1, fps=3)
    timelapse.start_timelapse("benchy.gcode")

    timelapse._copying_postroll()

    files = sorted(harness.capture_dir.iterdir())
    assert [p.name for p in files] == [
        f"{timelapse.prefix}-0.jpg",
        f"{timelapse.prefix}-1.jpg",
        f"{timelapse.prefix}-2.jpg",
        f"{timelapse.prefix}-3.jpg",
    ]
    assert all(p.read_bytes() == b"frame" for p in files)


def test_post_roll_fires_events_and_continues(harness):
    timelapse = harness.make(post_roll=1, fps=2)
    timelapse.start_timelapse("benchy.gcode")
    timelapse._capture_success = 1

    timelapse.stop_timelapse()

    assert harness.wait_for_render()
    names = harness.events.names()
    assert Events.POSTROLL_START in names
    assert Events.POSTROLL_END in names
    assert harness._render_calls


def test_unload_unsubscribes_all_events(harness):
    timelapse = harness.make()

    timelapse.unload()

    assert harness.events.registrations == []


# -- Z based timelapse ------------------------------------------------------


def test_z_timelapse_captures_on_z_change(harness, monkeypatch):
    monkeypatch.setattr(tl.time, "monotonic", lambda: 100.0)
    timelapse = tl.ZTimelapse(min_delay=0)
    harness._timelapses.append(timelapse)
    timelapse.start_timelapse("benchy.gcode")

    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.2, "new": 0.4})

    assert timelapse._image_number == 1


def test_z_timelapse_ignores_the_retraction_zhop(harness, monkeypatch):
    monkeypatch.setattr(tl.time, "monotonic", lambda: 100.0)
    timelapse = tl.ZTimelapse(retraction_zhop=0.4, min_delay=0)
    harness._timelapses.append(timelapse)
    timelapse.start_timelapse("benchy.gcode")

    # exactly the z-hop height, ignored
    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.2, "new": 0.6})
    # a real layer change, captured
    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.6, "new": 1.2})

    assert timelapse._image_number == 1


def test_z_timelapse_rate_limits_by_min_delay(harness, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(tl.time, "monotonic", lambda: now[0])
    timelapse = tl.ZTimelapse(min_delay=5)
    harness._timelapses.append(timelapse)
    timelapse.start_timelapse("benchy.gcode")

    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.2, "new": 0.4})
    now[0] = 102.0
    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.4, "new": 0.6})
    now[0] = 106.0
    timelapse._on_z_change(Events.Z_CHANGE, {"old": 0.6, "new": 0.8})

    assert timelapse._image_number == 2


def test_z_timelapse_config_data(harness):
    timelapse = tl.ZTimelapse(retraction_zhop=0.4)
    harness._timelapses.append(timelapse)

    assert timelapse.config_data() == {
        "type": "zchange",
        "options": {"retractionZHop": 0.4},
    }


def test_z_timelapse_clamps_a_negative_min_delay(harness):
    timelapse = tl.ZTimelapse(min_delay=-5)
    harness._timelapses.append(timelapse)

    assert timelapse.min_delay == 0


# -- timed timelapse --------------------------------------------------------


def test_timed_timelapse_clamps_the_interval(harness):
    timelapse = tl.TimedTimelapse(interval=0)
    harness._timelapses.append(timelapse)

    assert timelapse.interval == 1


def test_timed_timelapse_config_data(harness):
    timelapse = tl.TimedTimelapse(interval=7)
    harness._timelapses.append(timelapse)

    assert timelapse.config_data() == {"type": "timed", "options": {"interval": 7}}


def test_timed_timelapse_timer_task_captures(harness):
    timelapse = tl.TimedTimelapse(interval=10)
    harness._timelapses.append(timelapse)
    timelapse.start_timelapse("benchy.gcode")

    timelapse._timer_task()

    assert timelapse._image_number == 1
    assert timelapse._timer_active() is True


# -- low disk space ---------------------------------------------------------


def mock_disk_usage(monkeypatch, free, calls=None):
    def fake_disk_usage(path):
        if calls is not None:
            calls.append(path)
        if isinstance(free, BaseException):
            raise free
        return SimpleNamespace(total=10000, used=10000 - free, free=free)

    monkeypatch.setattr(tl.shutil, "disk_usage", fake_disk_usage)


def set_disk_thresholds(harness, warning=2000, critical=1000):
    harness.settings.values[("server", "diskspace", "warning")] = warning
    harness.settings.values[("server", "diskspace", "critical")] = critical


def expire_disk_cache(timelapse):
    timelapse._cached_free_disk_space_at = None


def test_capture_stops_at_critical_threshold_and_fires_once(harness, monkeypatch):
    set_disk_thresholds(harness)
    free = {"value": 5000}
    monkeypatch.setattr(
        tl.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=free["value"]),
    )
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    timelapse.capture_image()
    timelapse.capture_image()
    harness.drain(timelapse)

    free["value"] = 999
    expire_disk_cache(timelapse)

    assert timelapse.capture_image() is None
    assert timelapse.disk_full_stopped is True
    assert timelapse._image_number == 2

    payloads = harness.events.payloads(Events.CAPTURE_DISK_FULL)
    assert len(payloads) == 1
    assert payloads[0]["gcode"] == "benchy.gcode"
    assert payloads[0]["free"] == 999
    assert payloads[0]["critical"] == 1000
    assert payloads[0]["frames"] == 2
    assert "/" not in payloads[0]["gcode"] and "\\" not in payloads[0]["gcode"]

    # further ticks (including a pause/resume cycle) neither capture nor refire
    assert timelapse._check_disk_space() is False
    assert timelapse.capture_image() is None
    timelapse.on_print_resumed(Events.PRINT_RESUMED, {"name": "benchy.gcode"})
    assert timelapse.capture_image() is None
    harness.drain(timelapse)

    assert len(harness.events.payloads(Events.CAPTURE_DISK_FULL)) == 1
    assert timelapse._image_number == 2
    assert sorted(p.name for p in harness.capture_dir.iterdir()) == [
        f"{timelapse.prefix}-0.jpg",
        f"{timelapse.prefix}-1.jpg",
    ]


def test_disk_full_stop_skips_post_roll_and_renders_partial_frames(harness, monkeypatch):
    set_disk_thresholds(harness)
    mock_disk_usage(monkeypatch, 5000)
    timelapse = harness.make(post_roll=1, fps=3)
    timelapse.start_timelapse("benchy.gcode")
    prefix = timelapse.prefix
    timelapse.capture_image()
    timelapse.capture_image()
    harness.drain(timelapse)

    mock_disk_usage(monkeypatch, 1)
    expire_disk_cache(timelapse)
    assert timelapse.capture_image() is None

    # the copying post roll is a no-op once stopped for low disk space
    timelapse._copying_postroll()
    assert len(list(harness.capture_dir.iterdir())) == 2

    timelapse.stop_timelapse(success=True)

    assert harness.wait_for_render()
    call = harness._render_calls[0]
    assert call.name == prefix
    assert call.gcode == "benchy.gcode"
    assert call.postfix is None
    assert Events.POSTROLL_START not in harness.events.names()
    assert Events.CAPTURE_DISK_FULL in harness.events.names()

    # only the two frames captured before the stop exist: a valid,
    # gapless series for the render job, and no post roll frames
    assert sorted(p.name for p in harness.capture_dir.iterdir()) == [
        f"{prefix}-0.jpg",
        f"{prefix}-1.jpg",
    ]


def test_warning_threshold_warns_once_and_keeps_capturing(harness, monkeypatch, caplog):
    set_disk_thresholds(harness, warning=2000, critical=1000)
    mock_disk_usage(monkeypatch, 1500)
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    assert timelapse.capture_image() is not None
    expire_disk_cache(timelapse)
    assert timelapse.capture_image() is not None
    harness.drain(timelapse)

    assert caplog.text.count("reached the warning threshold") == 1
    assert timelapse.disk_full_stopped is False
    assert harness.events.payloads(Events.CAPTURE_DISK_FULL) == []
    assert len(list(harness.capture_dir.iterdir())) == 2


def test_capture_continues_at_critical_when_stop_on_low_disk_disabled(
    harness, monkeypatch
):
    set_disk_thresholds(harness)
    mock_disk_usage(monkeypatch, 0)
    timelapse = harness.make(stop_on_low_disk=False)
    timelapse.start_timelapse("benchy.gcode")

    assert timelapse.capture_image() is not None
    harness.drain(timelapse)

    assert timelapse.disk_full_stopped is False
    assert harness.events.payloads(Events.CAPTURE_DISK_FULL) == []
    assert len(list(harness.capture_dir.iterdir())) == 1


def test_disk_space_check_is_cached(harness, monkeypatch):
    set_disk_thresholds(harness)
    calls = []
    mock_disk_usage(monkeypatch, 5000, calls=calls)
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    timelapse.capture_image()
    timelapse.capture_image()
    timelapse.capture_image()

    assert len(calls) == 1

    expire_disk_cache(timelapse)
    timelapse.capture_image()

    assert len(calls) == 2


def test_disk_usage_failure_does_not_stop_capture(harness, monkeypatch):
    set_disk_thresholds(harness)
    mock_disk_usage(monkeypatch, OSError("cannot stat"))
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")

    assert timelapse.capture_image() is not None
    harness.drain(timelapse)

    assert timelapse.disk_full_stopped is False
    assert harness.events.payloads(Events.CAPTURE_DISK_FULL) == []
    assert len(list(harness.capture_dir.iterdir())) == 1


def test_timed_timer_task_stops_capturing_on_low_disk(harness, monkeypatch):
    set_disk_thresholds(harness)
    mock_disk_usage(monkeypatch, 1)
    timelapse = tl.TimedTimelapse(interval=10)
    harness._timelapses.append(timelapse)
    timelapse.start_timelapse("benchy.gcode")

    timelapse._timer_task()

    assert timelapse._image_number == 0
    assert timelapse.disk_full_stopped is True
    assert len(harness.events.payloads(Events.CAPTURE_DISK_FULL)) == 1


def test_disk_full_stop_resets_on_the_next_print(harness, monkeypatch):
    set_disk_thresholds(harness)
    free = {"value": 1}
    monkeypatch.setattr(
        tl.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=0, free=free["value"]),
    )
    timelapse = harness.make()
    timelapse.start_timelapse("benchy.gcode")
    assert timelapse.capture_image() is None
    assert timelapse.disk_full_stopped is True

    timelapse._capture_success = 1
    timelapse.stop_timelapse(success=True)
    assert harness.wait_for_render()

    free["value"] = 5000
    timelapse.start_timelapse("benchy.gcode")

    assert timelapse.disk_full_stopped is False
    assert timelapse.capture_image() is not None


def test_configure_timelapse_passes_stop_on_low_disk(harness):
    configure(
        harness,
        {"type": "timed", "options": {"interval": 2}, "stopOnLowDisk": False},
    )
    assert tl.current.stop_on_low_disk is False

    configure(harness, {"type": "timed", "options": {"interval": 2}})
    assert tl.current.stop_on_low_disk is True


# -- configure_timelapse ----------------------------------------------------


def configure(harness, config, *, can_snapshot=True, ffmpeg="ffmpeg", enabled=True):
    harness.webcam.config.canSnapshot = can_snapshot
    harness.settings.values[("webcam", "ffmpeg")] = ffmpeg
    harness.settings.values[("webcam", "timelapseEnabled")] = enabled
    tl.configure_timelapse(config)


def test_configure_timelapse_selects_zchange(harness):
    configure(
        harness,
        {
            "type": "zchange",
            "fps": 30,
            "postRoll": 2,
            "renderAfterPrint": "success",
            "options": {"retractionZHop": 0.6, "minDelay": 9},
        },
    )

    assert isinstance(tl.current, tl.ZTimelapse)
    assert tl.current.retraction_zhop == 0.6
    assert tl.current.min_delay == 9
    assert tl.current.fps == 30
    assert tl.current.post_roll == 2
    assert tl.current.render_after_print == "success"


def test_configure_timelapse_selects_timed(harness):
    configure(
        harness,
        {
            "type": "timed",
            "fps": 10,
            "options": {"interval": 3},
        },
    )

    assert isinstance(tl.current, tl.TimedTimelapse)
    assert tl.current.interval == 3
    assert tl.current.fps == 10


@pytest.mark.parametrize(
    ["config", "can_snapshot", "ffmpeg", "enabled"],
    [
        ({"type": "off"}, True, "ffmpeg", True),
        ({"type": None}, True, "ffmpeg", True),
        ({"type": "zchange"}, True, "ffmpeg", False),
        ({"type": "zchange"}, False, "ffmpeg", True),
        ({"type": "zchange"}, True, None, True),
        ({"type": "zchange"}, True, "  ", True),
    ],
)
def test_configure_timelapse_disables_itself(
    harness, config, can_snapshot, ffmpeg, enabled
):
    configure(
        harness,
        config,
        can_snapshot=can_snapshot,
        ffmpeg=ffmpeg,
        enabled=enabled,
    )

    assert tl.current is None


def test_configure_timelapse_warns_about_missing_prerequisites(harness, caplog):
    configure(harness, {"type": "zchange"}, ffmpeg=None)

    assert "Essential timelapse settings unconfigured" in caplog.text


def test_configure_timelapse_persists(harness):
    config = {"type": "timed", "options": {"interval": 2}}

    configure(harness, config)
    tl.configure_timelapse(config, persist=True)

    assert (("webcam", "timelapse"), config) in harness.settings.set_calls
    assert harness.settings.saved == 1


def test_configure_timelapse_notifies_callbacks(harness):
    callback = mock.MagicMock()
    tl.register_callback(callback)
    try:
        configure(harness, {"type": "timed", "options": {"interval": 2}})
    finally:
        tl.unregister_callback(callback)

    callback.sendTimelapseConfig.assert_called_once()
    assert callback.sendTimelapseConfig.call_args[0][0]["type"] == "timed"


def test_notify_callback_swallows_errors(caplog):
    class Broken:
        def sendTimelapseConfig(self, config):
            raise RuntimeError("callback broken")

    tl.notify_callback(Broken(), config={"type": "off"})

    assert "callback broken" in caplog.text


def test_configure_timelapse_without_webcam_is_disabled(harness):
    harness._monkeypatch.setattr(tl, "get_snapshot_webcam", lambda: None)
    harness.settings.values[("webcam", "ffmpeg")] = "ffmpeg"
    harness.settings.values[("webcam", "timelapseEnabled")] = True

    tl.configure_timelapse({"type": "zchange"})

    assert tl.current is None


def test_timelapse_rejects_a_webcam_without_snapshot_support(harness):
    from octoprint.schema.webcam import Webcam, WebcamCompatibility
    from octoprint.webcams import ProvidedWebcam

    class Info:
        implementation = object()

    manager = SimpleNamespace(get_plugin_info=lambda identifier: Info())
    harness._monkeypatch.setattr(octoprint.webcams, "plugin_manager", lambda: manager)
    webcam = ProvidedWebcam(
        config=Webcam(
            name="classic",
            displayName="Classic Webcam",
            canSnapshot=False,
            snapshotDisplay="",
            compat=WebcamCompatibility(
                stream="http://example.invalid/stream", snapshot=""
            ),
        ),
        providerIdentifier="classicwebcam",
    )
    harness._monkeypatch.setattr(tl, "get_snapshot_webcam", lambda *args, **kw: webcam)

    with pytest.raises(tl.WebcamNotAbleToTakeSnapshotException):
        harness.make()


# -- cleanup helpers --------------------------------------------------------


def test_delete_unrendered_timelapse_survives_remove_errors(harness, monkeypatch):
    prefix = "job"
    for number in range(3):
        (harness.capture_dir / f"{prefix}-{number}.jpg").write_bytes(b"x")
    (harness.capture_dir / "other-0.jpg").write_bytes(b"x")

    original_remove = os.remove
    removed = []

    def failing_remove(path):
        removed.append(os.path.basename(path))
        if path.endswith("job-1.jpg"):
            raise PermissionError("locked")
        original_remove(path)

    monkeypatch.setattr(tl.os, "remove", failing_remove)

    tl.delete_unrendered_timelapse(prefix)

    assert sorted(removed) == ["job-0.jpg", "job-1.jpg", "job-2.jpg"]
    assert not (harness.capture_dir / "job-0.jpg").exists()
    assert (harness.capture_dir / "job-1.jpg").exists()
    assert (harness.capture_dir / "other-0.jpg").exists()


def test_delete_unrendered_timelapse_escapes_the_prefix(harness, monkeypatch):
    (harness.capture_dir / "pre.fix-0.jpg").write_bytes(b"x")
    (harness.capture_dir / "preXfix-0.jpg").write_bytes(b"x")

    tl.delete_unrendered_timelapse("pre.fix")

    assert not (harness.capture_dir / "pre.fix-0.jpg").exists()
    assert (harness.capture_dir / "preXfix-0.jpg").exists()


def test_valid_timelapse_uses_plugin_extensions(monkeypatch):
    tl._extensions = None
    hooks = {
        "octoprint.timelapse.extensions": {
            "test": lambda: ["gif", "zip"],
        }
    }
    monkeypatch.setattr(
        tl,
        "plugin_manager",
        lambda: SimpleNamespace(get_hooks=lambda hook: hooks.get(hook, {})),
    )

    try:
        assert tl.valid_timelapse("movie.mpg") is True
        assert tl.valid_timelapse("movie.mp4") is True
        assert tl.valid_timelapse("movie.gif") is True
        assert tl.valid_timelapse("movie.zip") is True
        assert tl.valid_timelapse("movie.txt") is False
    finally:
        tl._extensions = None
