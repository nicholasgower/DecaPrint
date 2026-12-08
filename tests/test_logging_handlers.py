"""Tests for the logging handlers and filters."""

import logging

import pytest

from octoprint.logging.filters import TornadoAccessFilter
from octoprint.logging.handlers import (
    CombinedLogHandler,
    RecordingLogHandler,
    TriggeredRolloverLogHandler,
    WrappingHandler,
)


def record(msg="hello", level=logging.INFO, args=None):
    return logging.LogRecord("test", level, __file__, 1, msg, args or (), None)


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, rec):
        self.records.append(rec)


def test_tornado_access_filter_downgrades_printer_status():
    filter_ = TornadoAccessFilter()
    rec = record(args=(409, "GET /api/printer HTTP/1.1", 0.01))

    assert filter_.filter(rec)
    assert rec.levelno == logging.INFO
    assert rec.levelname == "INFO"


@pytest.mark.parametrize(
    "status,line",
    [
        (409, "GET /api/files HTTP/1.1"),
        (200, "GET /api/printer HTTP/1.1"),
    ],
)
def test_tornado_access_filter_leaves_other_records(status, line):
    filter_ = TornadoAccessFilter()
    rec = record(level=logging.WARNING, args=(status, line, 0.01))

    assert filter_.filter(rec)
    assert rec.levelno == logging.WARNING


def test_tornado_access_filter_survives_bad_args():
    filter_ = TornadoAccessFilter()
    rec = record(args=("not", "enough"))

    assert filter_.filter(rec)
    assert rec.levelno == logging.INFO


def test_recording_log_handler_buffers_and_flushes():
    target = ListHandler()
    handler = RecordingLogHandler(target)

    handler.emit(record("one"))
    handler.emit(record("two"))

    assert len(handler) == 2
    handler.flush()
    assert [r.getMessage() for r in target.records] == ["one", "two"]
    assert len(handler) == 0


def test_recording_log_handler_without_target():
    handler = RecordingLogHandler()
    handler.emit(record())

    assert len(handler) == 1
    handler.flush()
    assert len(handler) == 1


def test_recording_log_handler_close_flushes():
    target = ListHandler()
    handler = RecordingLogHandler(target)
    handler.emit(record())

    handler.close()

    assert len(target.records) == 1
    assert len(handler) == 0


def test_combined_log_handler_forwards_to_all():
    first = ListHandler()
    second = ListHandler()
    handler = CombinedLogHandler(first, second)

    handler.handle(record("one"))

    assert [r.getMessage() for r in first.records] == ["one"]
    assert [r.getMessage() for r in second.records] == ["one"]


def test_combined_log_handler_set_handlers():
    first = ListHandler()
    second = ListHandler()
    handler = CombinedLogHandler(first)

    handler.setHandlers(second)
    handler.handle(record())

    assert first.records == []
    assert len(second.records) == 1


def test_wrapping_handler_forwards_to_instance():
    target = ListHandler()
    handler = WrappingHandler(target)

    handler.handle(record())

    assert len(target.records) == 1


def test_wrapping_handler_resolves_name():
    target = ListHandler()
    target.set_name("test-target")
    root = logging.getLogger()
    root.addHandler(target)
    try:
        handler = WrappingHandler("test-target")
        handler.handle(record())
        assert len(target.records) == 1
        assert handler.handler is target
    finally:
        root.removeHandler(target)


def test_wrapping_handler_ignores_missing_name():
    handler = WrappingHandler("does-not-exist")

    handler.handle(record())

    assert handler.handler is None


def test_wrapping_handler_respects_level():
    target = ListHandler()
    handler = WrappingHandler(target)
    handler.setLevel(logging.ERROR)

    handler.handle(record(level=logging.INFO))
    handler.handle(record(level=logging.ERROR))

    assert [r.levelno for r in target.records] == [logging.ERROR]


@pytest.fixture
def rollover_handler(tmp_path):
    TriggeredRolloverLogHandler.do_rollover = False
    path = tmp_path / "serial.log"
    handler = TriggeredRolloverLogHandler(str(path), maxBytes=0, backupCount=2)
    yield handler, path
    handler.close()
    TriggeredRolloverLogHandler.do_rollover = False


def test_triggered_rollover_only_rolls_when_armed(rollover_handler, tmp_path):
    handler, path = rollover_handler

    handler.emit(record("first"))
    handler.close()

    assert path.exists()
    assert not list(tmp_path.glob("serial.log.*"))


def test_triggered_rollover_renames_and_disarms(rollover_handler, tmp_path):
    handler, path = rollover_handler
    handler.emit(record("first"))
    handler.close()

    # AsyncLogHandlerMixin stops accepting records after close, so arm and emit
    # through a fresh handler on the same file
    TriggeredRolloverLogHandler.arm_rollover()
    assert TriggeredRolloverLogHandler.do_rollover

    rotated_handler = TriggeredRolloverLogHandler(str(path), maxBytes=0, backupCount=2)
    rotated_handler.emit(record("second"))
    rotated_handler.close()

    assert TriggeredRolloverLogHandler.do_rollover is False
    rotated = list(tmp_path.glob("serial.log.*"))
    assert len(rotated) == 1
    assert path.exists()


def test_cleanup_files_keeps_backup_count(tmp_path):
    TriggeredRolloverLogHandler.do_rollover = False
    base = tmp_path / "serial.log"
    base.write_text("current", encoding="utf-8")
    old = [
        tmp_path / "serial.log.2024-01-01_00-00-00",
        tmp_path / "serial.log.2024-01-02_00-00-00",
        tmp_path / "serial.log.2024-01-03_00-00-00",
    ]
    for path in old:
        path.write_text("old", encoding="utf-8")
    unrelated = tmp_path / "serial.log.not-a-date"
    unrelated.write_text("keep", encoding="utf-8")

    handler = TriggeredRolloverLogHandler(str(base), maxBytes=0, backupCount=2)
    handler.close()

    assert unrelated.exists()
    assert sorted(p.name for p in tmp_path.glob("serial.log.2024*")) == [
        "serial.log.2024-01-02_00-00-00",
        "serial.log.2024-01-03_00-00-00",
    ]


def test_triggered_rollover_suffix_pattern():
    assert TriggeredRolloverLogHandler.file_pattern.match("2024-01-01_12-00-00")
    assert not TriggeredRolloverLogHandler.file_pattern.match("not-a-date")


def test_multiline_prefix():
    from octoprint.logging import prefix_multilines

    assert prefix_multilines("a\nb\nc") == "a\n: b\n: c"
    assert prefix_multilines("a\nb", prefix="! ") == "a\n! b"
    assert prefix_multilines("") == ""
