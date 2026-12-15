"""Tests for the bounded tail reader used by the completeness check."""

import io

import pytest

from octoprint.filemanager.util import find_end_of_file_markers, read_file_tail


def stream(content):
    return io.BytesIO(content)


class ShortRead(io.BytesIO):
    """A stream that returns at most ``chunk_size`` bytes per read call."""

    def __init__(self, content, chunk_size=3):
        super().__init__(content)
        self.chunk_size = chunk_size

    def read(self, size=-1):
        if size < 0 or size > self.chunk_size:
            size = self.chunk_size
        return super().read(size)


class Unseekable(io.RawIOBase):
    def seekable(self):
        return False

    def readable(self):
        return True

    def read(self, n=-1):
        return b""

    def seek(self, *args, **kwargs):
        raise io.UnsupportedOperation("not seekable")


def test_reads_a_file_smaller_than_the_window():
    assert read_file_tail(stream(b"G1 X0\nM84\n"), 4096) == b"G1 X0\nM84\n"


def test_an_empty_file_returns_an_empty_tail():
    assert read_file_tail(stream(b""), 4096) == b""


def test_reads_only_the_tail():
    content = b"M84\n" + b"G1 X0\n" * 100 + b"G1 Y0\n"

    tail = read_file_tail(stream(content), 20)

    assert b"M84" not in tail
    assert tail.endswith(b"G1 Y0\n")


def test_completes_the_first_line_of_the_window():
    content = b"G1 X0\n" + b"M84\n" + b"G1 Y0\n" * 20

    tail = read_file_tail(stream(content), len(b"G1 Y0\n") * 3)

    assert tail.startswith(b"G1 Y0\n")


def test_a_marker_split_by_the_window_boundary_is_kept():
    # The window starts inside the M84 line, the prefix completes it.
    content = b"G1 X0\nM84\n" + b"G1 Y0\n" * 20
    window = len(b"G1 Y0\n") * 20 + 3

    tail = read_file_tail(stream(content), window)

    assert tail.startswith(b"M84\n")
    assert find_end_of_file_markers(tail, ["M84"]) == ["M84"]


def test_a_marker_at_the_window_start_is_kept():
    content = b"G1 X0 Y0 Z0 A0\n" * 10 + b"M84\n" + b"G1 Y0\n" * 5

    tail = read_file_tail(stream(content), len(b"M84\n") + len(b"G1 Y0\n") * 5)

    assert tail.startswith(b"M84\n")


def test_short_reads_are_looped_until_the_requested_length():
    content = b"G1 X0\nM84\n" + b"G1 Y0\n" * 20

    tail = read_file_tail(ShortRead(content, chunk_size=2), 4096)

    assert tail == content


def test_short_reads_keep_a_marker_split_by_the_window_boundary():
    content = b"G1 X0\nM84\n" + b"G1 Y0\n" * 20
    window = len(b"G1 Y0\n") * 20 + 3

    tail = read_file_tail(ShortRead(content, chunk_size=2), window)

    assert tail.startswith(b"M84\n")
    assert find_end_of_file_markers(tail, ["M84"]) == ["M84"]


def test_one_line_longer_than_the_window_is_unverifiable():
    content = b"X" * 10000

    assert read_file_tail(stream(content), 10) is None


def test_an_unseekable_stream_is_unverifiable():
    assert read_file_tail(Unseekable(), 4096) is None


@pytest.mark.parametrize("window", [0, -1, None])
def test_a_window_without_room_is_unverifiable(window):
    assert read_file_tail(stream(b"M84\n"), window) is None


@pytest.mark.parametrize(
    "line",
    [
        b"M84\n",
        b"M84 X0 Y0\n",
        b"M84 ; disable steppers\n",
        b"m84\n",
        b"  M84  \n",
    ],
)
def test_a_marker_matches_the_command(line):
    assert find_end_of_file_markers(line, ["M84"]) == ["M84"]


@pytest.mark.parametrize(
    "line",
    [
        b"M840\n",
        b"G1 X0 M84\n",
        b";M84\n",
        b"M84G1\n",
    ],
)
def test_a_marker_does_not_match_inside_a_comment_or_a_longer_command(line):
    assert find_end_of_file_markers(line, ["M84"]) == []


def test_markers_keep_the_configured_order_without_duplicates():
    data = b"M2\nM84\nM2\nM30\n"

    assert find_end_of_file_markers(data, ["M30", "M2", "M84"]) == [
        "M30",
        "M2",
        "M84",
    ]


def test_empty_input_or_markers_finds_nothing():
    assert find_end_of_file_markers(b"", ["M84"]) == []
    assert find_end_of_file_markers(b"M84\n", []) == []


def test_non_string_markers_are_ignored():
    assert find_end_of_file_markers(b"M84\n", ["M84", None, 42]) == ["M84"]


def test_duplicate_and_whitespace_markers_are_normalized_and_deduplicated():
    assert find_end_of_file_markers(
        b"M84\n", [" m84 ", "M84 ; disable steppers", "M84", ""]
    ) == ["M84"]


def test_a_marker_with_extra_whitespace_or_comment_is_normalized():
    assert find_end_of_file_markers(b"M30\n", ["  M30 ; end\n"]) == ["M30"]


@pytest.mark.parametrize(
    "line",
    [
        b"N123 M84*42\n",
        b"N123 M84*42 ; disable steppers\n",
        b"M84*42\n",
    ],
)
def test_marker_with_line_number_and_checksum_matches(line):
    assert find_end_of_file_markers(line, ["M84"]) == ["M84"]


@pytest.mark.parametrize(
    "line",
    [
        b"N123 M840*42\n",
        b"N123\n",
        b"N123 ; M84\n",
        b"N123M84\n",
        b"N123M84*0\n",
    ],
)
def test_line_number_and_checksum_do_not_create_false_matches(line):
    assert find_end_of_file_markers(line, ["M84"]) == []
