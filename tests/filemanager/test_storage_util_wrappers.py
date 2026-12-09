"""Tests for the file manager's stream and disk wrappers.

``DiskFileWrapper``, ``StreamWrapper`` and the stream classes concatenate or
rewrite the streams a storage writes. They are small but every path that touches
an upload goes through them.
"""

from __future__ import annotations

import io

import pytest

from octoprint.filemanager.util import (
    AbstractFileWrapper,
    DiskFileWrapper,
    LineProcessorStream,
    MultiStream,
    StreamWrapper,
)


def test_abstract_wrapper_is_abstract():
    wrapper = AbstractFileWrapper("test.gcode")

    with pytest.raises(NotImplementedError):
        wrapper.save("/tmp/x")
    with pytest.raises(NotImplementedError):
        wrapper.stream()


def test_disk_wrapper_moves_by_default(tmp_path):
    source = tmp_path / "source.gcode"
    source.write_bytes(b"G28\n")
    destination = tmp_path / "destination.gcode"

    DiskFileWrapper("source.gcode", str(source)).save(str(destination))

    assert destination.read_bytes() == b"G28\n"
    assert not source.exists()


def test_disk_wrapper_copies_when_asked(tmp_path):
    source = tmp_path / "source.gcode"
    source.write_bytes(b"G28\n")
    destination = tmp_path / "destination.gcode"

    DiskFileWrapper("source.gcode", str(source), move=False).save(str(destination))

    assert source.exists()
    assert destination.read_bytes() == b"G28\n"


def test_disk_wrapper_stream(tmp_path):
    source = tmp_path / "source.gcode"
    source.write_bytes(b"G28\n")

    with DiskFileWrapper("source.gcode", str(source)).stream() as stream:
        assert stream.read() == b"G28\n"


def test_stream_wrapper_requires_a_stream():
    with pytest.raises(ValueError):
        StreamWrapper("empty.gcode")


def test_stream_wrapper_concatenates_and_closes(tmp_path):
    first = io.BytesIO(b"G28\n")
    second = io.BytesIO(b"M104 S200\n")
    destination = tmp_path / "out.gcode"

    StreamWrapper("out.gcode", first, second).save(str(destination))

    assert destination.read_bytes() == b"G28\nM104 S200\n"
    # only the last stream of the iteration is closed
    assert not first.closed
    assert second.closed


def test_stream_wrapper_keeps_streams_open_without_autoclose(tmp_path):
    source = io.BytesIO(b"G28\n")
    destination = tmp_path / "out.gcode"

    StreamWrapper("out.gcode", source, autoclose=False).save(str(destination))

    assert destination.read_bytes() == b"G28\n"
    assert not source.closed


def test_stream_wrapper_returns_the_only_stream():
    source = io.BytesIO(b"G28\n")

    assert StreamWrapper("out.gcode", source).stream() is source


def test_stream_wrapper_returns_a_multistream_for_several():
    stream = StreamWrapper("out.gcode", io.BytesIO(b"a"), io.BytesIO(b"b")).stream()

    assert isinstance(stream, MultiStream)
    # a read that is satisfied by the current stream does not advance
    assert stream.read() == b"a"
    assert stream.read() == b"b"
    assert stream.read() == b""


def test_multistream_reads_across_streams():
    stream = MultiStream(io.BytesIO(b"abc"), io.BytesIO(b"def"))

    assert stream.read(2) == b"ab"
    # the read ends at the current stream's EOF, it does not fill up
    assert stream.read(3) == b"c"
    assert stream.read() == b"def"
    assert stream.read() == b""


def test_multistream_empty_and_zero_length():
    assert MultiStream().read() == b""
    assert MultiStream(io.BytesIO(b"abc")).read(0) == b""

    buffer = bytearray(2)
    assert MultiStream(io.BytesIO(b"abc")).readinto(buffer) == 2
    assert bytes(buffer) == b"ab"


def test_multistream_properties_and_close():
    class Broken:
        def read(self, n=-1):
            return b""

        def close(self):
            raise OSError("nope")

    stream = MultiStream(io.BytesIO(b"abc"), Broken())

    assert stream.readable()
    assert not stream.seekable()
    assert not stream.writable()
    stream.close()


class UpperCasingLines(LineProcessorStream):
    def process_line(self, line):
        if line.strip() == b"skip":
            return None
        return line.upper()


def test_line_processor_stream_transforms_lines():
    stream = UpperCasingLines(io.BytesIO(b"g28\nskip\nm104\n"))

    assert stream.read() == b"G28\nM104\n"


def test_line_processor_stream_respects_lengths():
    stream = UpperCasingLines(io.BytesIO(b"g28\nm104\n"))

    assert stream.read(0) == b""
    assert stream.read(2) == b"G2"
    assert stream.read(100) == b"8\nM104\n"
    assert stream.readable()
    assert not stream.seekable()
    assert not stream.writable()

    buffer = bytearray(2)
    stream = UpperCasingLines(io.BytesIO(b"g28\n"))
    assert stream.readinto(buffer) == 2
    assert bytes(buffer) == b"G2"


def test_line_processor_stream_closes_the_input():
    source = io.BytesIO(b"g28\n")
    stream = UpperCasingLines(source)
    stream.read()

    stream.close()

    assert source.closed
