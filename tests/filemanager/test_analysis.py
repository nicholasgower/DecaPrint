__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import copy
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import sarge
from _fakes.events import RecordingEventManager

from octoprint.filemanager import analysis as analysis_module
from octoprint.filemanager.analysis import (
    EMPTY_RESULT,
    AbstractAnalysisQueue,
    AnalysisAborted,
    AnalysisQueue,
    GcodeAnalysisQueue,
    QueueEntry,
)
from octoprint.util import yaml
from octoprint.util.gcodeInterpreter import GcodeInterpreter

FIXTURES = Path(__file__).parents[1] / "_fixtures" / "gcode"

PRINTER_PROFILE = {
    "axes": {
        "x": {"speed": 6000},
        "y": {"speed": 3000},
        "z": {"speed": 200},
    },
    "extruder": {"offsets": [(0, 0), (10, 0), (20, 0)]},
}


class FakeSettings:
    def __init__(self, run_at="whenidle", g90_extruder=False):
        self.run_at = run_at
        self.g90_extruder = g90_extruder
        self.floats = {
            ("gcodeAnalysis", "throttle_highprio"): 0.5,
            ("gcodeAnalysis", "throttle_normalprio"): 1.0,
            ("gcodeAnalysis", "bedZ"): -2.0,
        }
        self.ints = {
            ("gcodeAnalysis", "throttle_lines"): 100,
            ("gcodeAnalysis", "maxExtruders"): 5,
        }

    def get(self, path, *args, **kwargs):
        if list(path) == ["gcodeAnalysis", "runAt"]:
            return self.run_at
        return None

    def getFloat(self, path):
        return self.floats[tuple(path)]

    def getInt(self, path):
        return self.ints[tuple(path)]

    def getBoolean(self, path):
        if tuple(path) == ("feature", "g90InfluencesExtruder"):
            return self.g90_extruder
        return False


@pytest.fixture
def fake_settings(monkeypatch):
    fake = FakeSettings()
    monkeypatch.setattr(analysis_module, "settings", lambda: fake)
    return fake


@pytest.fixture
def fake_time(monkeypatch):
    """Removes the one second pause between two analyses in the worker."""

    class FakeTime:
        sleep = staticmethod(lambda seconds: None)
        monotonic = staticmethod(time.monotonic)

    monkeypatch.setattr(analysis_module, "time", FakeTime())


@pytest.fixture
def events(monkeypatch):
    manager = RecordingEventManager()
    monkeypatch.setattr(analysis_module, "eventManager", lambda: manager)
    return manager


class FakeCommand:
    def __init__(self, release=None):
        self.process = object()
        self.process_ready = threading.Event()
        self.process_ready.set()
        self.terminated = False
        self.waiting = threading.Event()
        self._release = release

    def wait(self):
        self.waiting.set()
        if self._release is not None:
            self._release.wait(10)

    def terminate(self):
        self.terminated = True
        if self._release is not None:
            self._release.set()


class FakePipeline:
    def __init__(self, output, release=None):
        self.commands = [FakeCommand(release=release)]
        self.stdout = SimpleNamespace(text=output)
        self.closed = False

    def close(self):
        self.closed = True


class FakeSarge:
    def __init__(self, output="", release=None):
        self.output = output
        self.release = release
        self.calls = []
        self.commands = []
        self.called = threading.Event()

    def run(self, command, **kwargs):
        self.calls.append((command, kwargs))
        pipeline = FakePipeline(self.output, release=self.release)
        self.commands.extend(pipeline.commands)
        self.called.set()
        return pipeline


@pytest.fixture
def fake_sarge(monkeypatch):
    def install(output="", release=None):
        fake = FakeSarge(output=output, release=release)
        monkeypatch.setattr(sarge, "run", fake.run)
        return fake

    return install


def make_entry(tmp_path, name="test.gcode", analysis=None, absolute_path=True):
    file_path = tmp_path / name
    file_path.write_text("G1 X1 Y1 E1\n", encoding="utf-8")
    return QueueEntry(
        name=name,
        path=name,
        type="gcode",
        location="local",
        absolute_path=str(file_path) if absolute_path else None,
        printer_profile=PRINTER_PROFILE,
        analysis=analysis,
    )


def analysis_output(interpreter_result):
    return "DONE:0.01s\nRESULTS:\n" + yaml.dump(interpreter_result, pretty=True)


# -- AnalysisQueue ----------------------------------------------------------


class RecordingChildQueue:
    def __init__(self, finished_callback):
        self.finished_callback = finished_callback
        self.enqueued = []
        self.dequeued = []
        self.dequeued_folders = []
        self.paused = 0
        self.resumed = 0

    def enqueue(self, entry, high_priority=False):
        self.enqueued.append((entry, high_priority))

    def dequeue(self, location, path):
        self.dequeued.append((location, path))

    def dequeue_folder(self, location, path):
        self.dequeued_folders.append((location, path))

    def pause(self):
        self.paused += 1

    def resume(self):
        self.resumed += 1


def test_analysis_queue_registers_queues_by_type():
    child = RecordingChildQueue

    queue = AnalysisQueue({"gcode": child})

    assert isinstance(queue._queues["gcode"], RecordingChildQueue)


def test_analysis_queue_enqueue_dispatches_by_type(tmp_path):
    queue = AnalysisQueue({"gcode": RecordingChildQueue})
    entry = make_entry(tmp_path)

    assert queue.enqueue(entry) is True
    assert queue.enqueue(entry, high_priority=True) is True
    assert queue.enqueue(None) is False

    child = queue._queues["gcode"]
    assert child.enqueued == [(entry, False), (entry, True)]


def test_analysis_queue_enqueue_rejects_unknown_types(tmp_path):
    queue = AnalysisQueue({"gcode": RecordingChildQueue})
    entry = make_entry(tmp_path)._replace(type="unknown")

    assert queue.enqueue(entry) is False
    assert queue._queues["gcode"].enqueued == []


def test_analysis_queue_dequeue_and_folder_fan_out(tmp_path):
    queue = AnalysisQueue({"gcode": RecordingChildQueue, "other": RecordingChildQueue})
    entry = make_entry(tmp_path)

    queue.dequeue(entry)
    queue.dequeue_folder("local", "some/folder")
    queue.pause()
    queue.resume()

    assert queue._queues["gcode"].dequeued == [("local", "test.gcode")]
    assert queue._queues["other"].dequeued == []
    for child in queue._queues.values():
        assert child.dequeued_folders == [("local", "some/folder")]
        assert child.paused == 1
        assert child.resumed == 1


def test_analysis_queue_dequeue_unknown_type_returns_false(tmp_path):
    queue = AnalysisQueue({"gcode": RecordingChildQueue})
    entry = make_entry(tmp_path)._replace(type="unknown")

    assert queue.dequeue(entry) is False
    assert queue.dequeue(None) is False


def test_analysis_finished_notifies_callbacks_and_fires_event(tmp_path, events):
    queue = AnalysisQueue({"gcode": RecordingChildQueue})
    seen = []

    def failing_callback(entry, result):
        raise RuntimeError("broken callback")

    queue.register_finish_callback(failing_callback)
    queue.register_finish_callback(lambda entry, result: seen.append((entry, result)))

    entry = make_entry(tmp_path)
    queue._analysis_finished(entry, {"result": True})

    assert seen == [(entry, {"result": True})]
    assert events.names() == ["MetadataAnalysisFinished"]
    payload = events.payloads("MetadataAnalysisFinished")[0]
    assert payload == {
        "name": "test.gcode",
        "path": "test.gcode",
        "origin": "local",
        "result": {"result": True},
    }

    queue.unregister_finish_callback(failing_callback)
    assert failing_callback not in queue._callbacks


# -- worker lifecycle -------------------------------------------------------


class OrderedQueue(AbstractAnalysisQueue):
    """Analyzer that records the order in which entries are processed."""

    def __init__(self, finished_callback, expected):
        self.processed = []
        self.done = threading.Event()
        self.expected = expected
        self.gate_started = threading.Event()
        self.gate_release = threading.Event()
        self.finished = []
        super().__init__(finished_callback)

    def _do_analysis(self, high_priority=False):
        name = self._current.name
        self.processed.append(name)
        if name == "gate":
            self.gate_started.set()
            self.gate_release.wait(10)
        if len(self.processed) >= self.expected:
            self.done.set()
        return {"name": name}

    def _do_abort(self, reenqueue=True):
        self._aborted = True
        self._reenqueue = reenqueue
        self.gate_release.set()


def test_worker_processes_high_priority_entries_first(tmp_path, fake_settings, fake_time):
    finished = []
    queue = OrderedQueue(
        lambda entry, result: finished.append((entry.name, result)), expected=3
    )
    gate = make_entry(tmp_path, name="gate")
    low = make_entry(tmp_path, name="low")
    high = make_entry(tmp_path, name="high")

    queue.enqueue(gate)
    assert queue.gate_started.wait(10), "the worker never started the gate entry"
    queue.enqueue(low)
    queue.enqueue(high, high_priority=True)
    queue.gate_release.set()

    assert queue.done.wait(10), f"only processed {queue.processed}"
    assert queue.processed == ["gate", "high", "low"]
    assert [name for name, _ in finished] == ["gate", "high", "low"]


def test_enqueue_is_ignored_when_analysis_is_disabled(tmp_path, fake_settings, fake_time):
    fake_settings.run_at = "never"
    queue = OrderedQueue(lambda entry, result: None, expected=1)

    queue.enqueue(make_entry(tmp_path))

    assert queue._queue.empty()


class BlockingQueue(AbstractAnalysisQueue):
    def __init__(self, finished_callback):
        self.started = threading.Event()
        self.release = threading.Event()
        self.started_count = threading.Event()
        self.runs = []
        super().__init__(finished_callback)

    def _do_analysis(self, high_priority=False):
        self.runs.append(self._current.name)
        self._aborted = False
        if len(self.runs) >= 2:
            self.started_count.set()
        self.started.set()
        self.release.wait(10)
        if self._aborted:
            raise AnalysisAborted(reenqueue=self._reenqueue)
        return {}

    def _do_abort(self, reenqueue=True):
        self._aborted = True
        self._reenqueue = reenqueue
        self.release.set()


def test_dequeue_aborts_the_running_analysis(tmp_path, fake_settings, fake_time):
    queue = BlockingQueue(lambda entry, result: None)
    entry = make_entry(tmp_path)

    queue.enqueue(entry)
    assert queue.started.wait(10)

    finished = threading.Event()

    def dequeue():
        queue.dequeue(entry.location, entry.path)
        finished.set()

    thread = threading.Thread(target=dequeue)
    thread.start()
    thread.join(10)

    assert not thread.is_alive(), "dequeue blocked on the aborted analysis"
    assert queue.runs == ["test.gcode"]


def test_pause_aborts_and_resume_restarts_the_analysis(
    tmp_path, fake_settings, fake_time
):
    finished = []
    finished_event = threading.Event()

    def on_finished(entry, result):
        finished.append(entry)
        finished_event.set()

    queue = BlockingQueue(on_finished)

    queue.enqueue(make_entry(tmp_path))
    assert queue.started.wait(10)

    queue.pause()
    # The aborted analysis is re-enqueued and only restarted after resume().
    queue.resume()

    assert queue.started_count.wait(10), f"only ran {queue.runs}"
    assert finished_event.wait(10), "the restarted analysis never finished"
    assert queue.runs == ["test.gcode", "test.gcode"]
    assert finished[0].name == "test.gcode"


def test_analysis_aborted_without_reenqueue_is_not_restarted(
    tmp_path, fake_settings, fake_time
):
    queue = BlockingQueue(lambda entry, result: None)
    entry = make_entry(tmp_path)

    queue.enqueue(entry)
    assert queue.started.wait(10)
    queue._do_abort(reenqueue=False)
    assert queue._done.wait(10)

    assert queue.runs == ["test.gcode"]


def test_analyze_propagates_unexpected_errors(tmp_path, fake_settings, fake_time):
    class ExplodingQueue(AbstractAnalysisQueue):
        def _do_analysis(self, high_priority=False):
            raise ValueError("boom")

    # _work only catches AnalysisAborted, a ValueError from _do_analysis kills
    # the worker thread. The base class does not guard against it.
    queue = ExplodingQueue(lambda entry, result: None)

    with pytest.raises(ValueError, match="boom"):
        queue._analyze(make_entry(tmp_path))


# -- GcodeAnalysisQueue -----------------------------------------------------


def make_gcode_queue(finished_callback=None):
    if finished_callback is None:
        finished_callback = mock.MagicMock()
    return GcodeAnalysisQueue(finished_callback)


def test_gcode_analysis_maps_the_interpreter_result(tmp_path, fake_settings, fake_sarge):
    interpreter = GcodeInterpreter()
    interpreter.load(str(FIXTURES / "simple_cube.gcode"))
    interpreter_result = interpreter.get_result()

    fake = fake_sarge(output=analysis_output(interpreter_result))
    queue = make_gcode_queue()
    entry = make_entry(tmp_path)
    queue._current = entry

    result = queue._do_analysis()

    assert result["printingArea"] == interpreter_result["printing_area"]
    assert result["dimensions"] == interpreter_result["dimensions"]
    assert result["travelArea"] == interpreter_result["travel_area"]
    assert result["travelDimensions"] == interpreter_result["travel_dimensions"]
    assert result["peakFeedrate"] == interpreter_result["peak_feedrate"]
    assert result["estimatedPrintTime"] == pytest.approx(
        interpreter_result["total_time"] * 60
    )
    assert result["filament"]["tool0"]["length"] == 12.0
    assert result["filament"]["tool0"]["volume"] == pytest.approx(
        interpreter_result["extrusion_volume"][0]
    )
    assert fake.calls


def test_gcode_analysis_builds_the_expected_command(tmp_path, fake_settings, fake_sarge):
    fake = fake_sarge(output="EMPTY: nothing")
    queue = make_gcode_queue()
    entry = make_entry(tmp_path, name="cube.gcode")
    queue._current = entry

    queue._do_analysis()

    command, kwargs = fake.calls[0]
    assert command[:5] == [
        sys.executable,
        "-m",
        "octoprint",
        "analysis",
        "gcode",
    ]
    assert "--speed-x=6000" in command
    assert "--speed-y=3000" in command
    assert "--speed-z=200" in command
    assert "--max-t=5" in command
    assert "--throttle=1.0" in command
    assert "--throttle-lines=100" in command
    assert "--bed-z=-2.0" in command
    assert command[-7:] == [
        "--offset",
        "10",
        "0",
        "--offset",
        "20",
        "0",
        str(tmp_path / "cube.gcode"),
    ]
    assert kwargs["async_"] is True
    assert kwargs["stdout"] is not None


def test_gcode_analysis_uses_the_high_priority_throttle(
    tmp_path, fake_settings, fake_sarge
):
    fake = fake_sarge(output="EMPTY: nothing")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    queue._do_analysis(high_priority=True)

    assert "--throttle=0.5" in fake.calls[0][0]


def test_gcode_analysis_passes_the_g90_extruder_flag(tmp_path, fake_settings, fake_sarge):
    fake_settings.g90_extruder = True
    fake = fake_sarge(output="EMPTY: nothing")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    queue._do_analysis()

    assert "--g90-extruder" in fake.calls[0][0]


def test_gcode_analysis_empty_result_is_a_deep_copy(tmp_path, fake_settings, fake_sarge):
    fake_sarge(output="DONE:0.1s\nEMPTY: no extrusions")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    result = queue._do_analysis()

    assert result == EMPTY_RESULT
    assert result is not EMPTY_RESULT
    result["dimensions"]["width"] = 99
    assert EMPTY_RESULT["dimensions"]["width"] == 0


def test_gcode_analysis_error_output_raises_runtime_error(
    tmp_path, fake_settings, fake_sarge
):
    fake_sarge(output="ERROR: missing something")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    with pytest.raises(RuntimeError, match="missing something"):
        queue._do_analysis()


def test_gcode_analysis_output_without_results_raises(
    tmp_path, fake_settings, fake_sarge
):
    fake_sarge(output="DONE:0.1s\n")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    with pytest.raises(RuntimeError, match="No analysis result found"):
        queue._do_analysis()


def test_gcode_analysis_reuses_a_complete_previous_result(
    tmp_path, fake_settings, fake_sarge
):
    previous = {
        "printingArea": {},
        "dimensions": {},
        "travelArea": {},
        "travelDimensions": {},
        "estimatedPrintTime": 12,
        "filament": {},
    }
    fake = fake_sarge()
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path, analysis=previous)

    assert queue._do_analysis() is previous
    assert fake.calls == []


def test_gcode_analysis_merges_a_partial_previous_result(
    tmp_path, fake_settings, fake_sarge
):
    fake_sarge(output="EMPTY: nothing")
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path, analysis={"estimatedPrintTime": 42})

    result = queue._do_analysis()

    assert result["estimatedPrintTime"] == 42
    assert result["dimensions"] == EMPTY_RESULT["dimensions"]


def test_gcode_analysis_analyze_calls_the_finished_callback(
    tmp_path, fake_settings, fake_sarge, events
):
    interpreter = GcodeInterpreter()
    interpreter.load(str(FIXTURES / "simple_cube.gcode"))
    interpreter_result = interpreter.get_result()
    fake_sarge(output=analysis_output(interpreter_result))

    finished = []
    queue = make_gcode_queue(lambda entry, result: finished.append((entry, result)))
    entry = make_entry(tmp_path)

    queue._analyze(entry)

    assert len(finished) == 1
    finished_entry, result = finished[0]
    assert finished_entry is entry
    assert result["dimensions"] == interpreter_result["dimensions"]
    assert result["dimensions"] == {"width": 10.0, "depth": 10.0, "height": 0.6}
    assert events.names()[0] == "MetadataAnalysisStarted"
    assert events.payloads("MetadataAnalysisStarted")[0] == {
        "name": "test.gcode",
        "path": "test.gcode",
        "origin": "local",
        "type": "gcode",
    }


def test_gcode_analysis_skips_an_entry_without_a_file(tmp_path, fake_settings, events):
    finished = mock.MagicMock()
    queue = make_gcode_queue(finished)

    queue._analyze(make_entry(tmp_path, absolute_path=None))

    finished.assert_not_called()
    assert events.fired == []


def test_gcode_analysis_logs_runtime_errors_without_finishing(
    tmp_path, fake_settings, fake_sarge, caplog
):
    fake_sarge(output="ERROR: cannot analyse")
    finished = mock.MagicMock()
    queue = make_gcode_queue(finished)

    queue._analyze(make_entry(tmp_path))

    finished.assert_not_called()
    assert "cannot analyse" in caplog.text


def test_gcode_analysis_abort_terminates_the_subprocess(
    tmp_path, fake_settings, fake_sarge
):
    release = threading.Event()
    fake = fake_sarge(output="EMPTY: nothing", release=release)
    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    results = {}

    def run():
        try:
            queue._do_analysis()
        except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
            results["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()

    assert fake.called.wait(10), "the analysis command was never started"
    assert fake.commands[0].waiting.wait(10), "the fake command never blocked"

    queue._do_abort(reenqueue=True)
    thread.join(10)

    assert not thread.is_alive()
    assert fake.commands[0].terminated is True
    assert isinstance(results["error"], AnalysisAborted)
    assert results["error"].reenqueue is True


def test_gcode_analysis_missing_process_raises_runtime_error(
    tmp_path, fake_settings, fake_sarge
):
    fake = fake_sarge(output="EMPTY: nothing")
    pipeline = fake.run([])
    pipeline.commands[0].process = None

    queue = make_gcode_queue()
    queue._current = make_entry(tmp_path)

    with mock.patch.object(sarge, "run", return_value=pipeline):
        with pytest.raises(RuntimeError, match="Error while trying to run command"):
            queue._do_analysis()


def test_gcode_analysis_result_is_persisted_through_the_callback(
    tmp_path, fake_settings, fake_sarge
):
    fake_sarge(output="EMPTY: nothing")
    stored = {}
    queue = make_gcode_queue(lambda entry, result: stored.setdefault(entry.path, result))

    queue._analyze(make_entry(tmp_path, name="persisted.gcode"))

    assert stored == {"persisted.gcode": copy.deepcopy(EMPTY_RESULT)}
