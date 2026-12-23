__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2015 The OctoPrint Project - Released under terms of the AGPLv3 License"

import io
import logging
import os
import re

from octoprint import UMASK
from octoprint.util import atomic_write


class AbstractFileWrapper:
    """
    Wrapper for file representations to save to storages.

    Arguments:
        filename (str): The file's name
    """

    DEFAULT_PERMISSIONS = 0o664

    def __init__(self, filename):
        self.filename = filename

    def save(self, path, permissions=None):
        """
        Saves the file's content to the given absolute path.

        Arguments:
            path (str): The absolute path to where to save the file
            permissions (int): The permissions to set on the file
        """
        raise NotImplementedError()

    def stream(self):
        """
        Returns a Python stream object (subclass of io.IOBase) representing the file's contents.

        Returns:
            io.IOBase: The file's contents as a stream.
        """
        raise NotImplementedError()


class DiskFileWrapper(AbstractFileWrapper):
    """
    An implementation of :class:`.AbstractFileWrapper` that wraps an actual file on disk. The `save` implementations
    will either copy the file to the new path (preserving file attributes) or -- if `move` is `True` (the default) --
    move the file.

    Arguments:
        filename (str): The file's name
        path (str): The file's absolute path
        move (boolean): Whether to move the file upon saving (True, default) or copying.
    """

    def __init__(self, filename, path, move=True):
        AbstractFileWrapper.__init__(self, filename)
        self.path = path
        self.move = move

    def save(self, path, permissions=None):
        import shutil

        if self.move:
            shutil.move(self.path, path)
        else:
            shutil.copy2(self.path, path)

        if permissions is None:
            permissions = self.DEFAULT_PERMISSIONS & ~UMASK
        os.chmod(path, permissions)

    def stream(self):
        return open(self.path, "rb")


class StreamWrapper(AbstractFileWrapper):
    """
    A wrapper allowing processing of one or more consecutive streams.

    Arguments:
        *streams: One or more :py:class:`io.IOBase` streams to process one after another to save to storage.
    """

    def __init__(self, filename, *streams, autoclose=True):
        if not len(streams) > 0:
            raise ValueError("Need at least one stream to wrap")

        AbstractFileWrapper.__init__(self, filename)
        self.streams: tuple[io.IOBase] = streams
        self.autoclose = autoclose

    def save(self, path, permissions=None):
        """
        Will dump the contents of all streams provided during construction into the target file, in the order they were
        provided.
        """
        import shutil

        with atomic_write(path, mode="wb") as dest:
            for source in self.streams:
                shutil.copyfileobj(source, dest)
            if self.autoclose:
                try:
                    source.close()
                except Exception:
                    logging.getLogger(__name__).exception(
                        f"Error while trying to close stream {source}"
                    )

        if permissions is None:
            permissions = self.DEFAULT_PERMISSIONS & ~UMASK
        os.chmod(path, permissions)

    def stream(self):
        """
        If more than one stream was provided to the constructor, will return a :class:`.MultiStream` wrapping all
        provided streams in the order they were provided, else the first and only stream is returned directly.
        """
        if len(self.streams) > 1:
            return MultiStream(*self.streams)
        else:
            return self.streams[0]


class MultiStream(io.RawIOBase):
    """
    A stream implementation which when read reads from multiple streams, one after the other, basically concatenating
    their contents in the order they are provided to the constructor.

    Arguments:
        *streams: One or more :py:class:`io.IOBase` streams to concatenate.
    """

    def __init__(self, *streams):
        super().__init__()
        self.streams = streams
        self.current_stream = 0

    def read(self, n=-1):
        if n == 0:
            return b""

        if len(self.streams) == 0:
            return b""

        while self.current_stream < len(self.streams):
            stream = self.streams[self.current_stream]

            result = stream.read(n)
            if result is None or len(result) != 0:
                return result
            else:
                self.current_stream += 1

        return b""

    def readinto(self, b):
        n = len(b)
        read = self.read(n)
        b[: len(read)] = read
        return len(read)

    def close(self):
        for stream in self.streams:
            try:
                stream.close()
            except Exception:
                pass

    def readable(self, *args, **kwargs):
        return True

    def seekable(self, *args, **kwargs):
        return False

    def writable(self, *args, **kwargs):
        return False


class LineProcessorStream(io.RawIOBase):
    """
    While reading from this stream the provided `input_stream` is read line by line, calling the (overridable) method
    :meth:`.process_line` for each read line.

    Sub classes can thus modify the contents of the `input_stream` in line, while it is being read. Keep in mind that
    ``process_line`` will receive the line as a byte stream - if underlying code needs to operate on unicode you'll need
    to do the decoding yourself.

    Arguments:
        input_stream (io.RawIOBase): The stream to process on the fly.
    """

    def __init__(self, input_stream):
        super().__init__()
        self.input_stream = io.BufferedReader(input_stream)
        self.leftover = bytearray()

    def read(self, n=-1):
        if n == 0:
            return b""

        result = bytearray()
        while len(result) < n or n == -1:
            # add left over from previous loop
            bytes_left = (n - len(result)) if n != -1 else -1
            if bytes_left != -1 and bytes_left < len(self.leftover):
                # only s
                result += self.leftover[:bytes_left]
                self.leftover = self.leftover[bytes_left:]
                break
            else:
                result += self.leftover
                self.leftover = bytearray()

            # read one line from the underlying stream
            processed_line = None
            while processed_line is None:
                line = self.input_stream.readline()
                if not line:
                    break
                processed_line = self.process_line(line)
            if processed_line is None:
                break

            bytes_left = (n - len(result)) if n != -1 else -1
            if bytes_left != -1 and bytes_left < len(processed_line):
                result += processed_line[:bytes_left]
                self.leftover = processed_line[bytes_left:]
                break
            else:
                result += processed_line

        return bytes(result)

    def readinto(self, b):
        n = len(b)
        read = self.read(n)
        b[: len(read)] = read
        return len(read)

    def process_line(self, line):
        """
        Called from the `read` Method of this stream with each line read from `self.input_stream`.

        By returning ``None`` the line will not be returned from the read stream, effectively being stripped from the
        wrapper `input_stream`.

        Arguments:
            line (bytes): The line as read from `self.input_stream` in byte representation

        Returns:
            bytes or None: The processed version of the line (might also be multiple lines), or None if the line is to be
                stripped from the processed stream.
        """
        return line

    def close(self):
        self.input_stream.close()

    def readable(self, *args, **kwargs):
        return True

    def seekable(self, *args, **kwargs):
        return False

    def writable(self, *args, **kwargs):
        return False


def _read_requested_bytes(file_object, length):
    """Reads ``length`` bytes, looping over short reads, or until EOF."""
    chunks = []
    remaining = length
    while remaining > 0:
        chunk = file_object.read(remaining)
        if chunk is None:
            return None
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            return None
        chunk = bytes(chunk)
        if len(chunk) > remaining:
            chunk = chunk[:remaining]
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_trailing_comments(file_object, max_bytes=1048576):
    """
    Reads the block of comment and blank lines at the end of ``file_object``.

    Slicers such as PrusaSlicer and OrcaSlicer append their whole configuration as
    comments after the end script, which can be far longer than the window the
    completeness check looks at. The file is read backwards in growing steps, so a
    file that ends in a command only costs one small read.

    Arguments:
        file_object (io.IOBase): the stream to read, positioned anywhere
        max_bytes (int): how far back to look for the last line with a command

    Returns:
        tuple of (int, bytes) or None: the offset at which the trailing block starts
        (the end of the last line with a command) and its content, or ``None`` when
        it cannot be determined (a non-seekable stream, a read error, or no command
        within ``max_bytes``)
    """
    try:
        if not file_object.seekable():
            return None

        file_object.seek(0, io.SEEK_END)
        size = file_object.tell()

        length = 4096
        while True:
            length = min(length, size, max_bytes)
            start = size - length
            file_object.seek(start)
            data = _read_requested_bytes(file_object, length)
            if data is None or len(data) != length:
                return None

            lines = data.splitlines(keepends=True)
            if start > 0:
                # probably cut off, so it is unknown whether this is a comment
                lines = lines[1:]

            block_length = 0
            for line in reversed(lines):
                stripped = line.strip()
                if stripped and not stripped.startswith(b";"):
                    return size - block_length, data[length - block_length :]
                block_length += len(line)

            if start == 0:
                return 0, data
            if length >= max_bytes:
                return None
            length *= 4
    except (OSError, ValueError, TypeError, AttributeError, io.UnsupportedOperation):
        return None


def read_file_tail(file_object, max_bytes, max_prefix_bytes=4096, end=None):
    """
    Reads at most ``max_bytes`` from the end of ``file_object``.

    Only the tail is read, never the whole file, so a large G-code file costs the
    same as a small one. When the window starts in the middle of a line, up to
    ``max_prefix_bytes`` before it are read as well and the result starts at the
    beginning of that line, so a marker split across the boundary is still seen.
    Reads are looped until the requested length or EOF, so wrappers and streams
    that return short reads are handled like ordinary files.

    Arguments:
        file_object (io.IOBase): the stream to read, positioned anywhere
        max_bytes (int): size of the tail window in bytes
        max_prefix_bytes (int): how far back to look for the start of the first
            line in the window
        end (int or None): offset to treat as the end of the file, defaults to its
            actual end

    Returns:
        bytes or None: the tail, ``b""`` for an empty file, or ``None`` when the
        tail cannot be determined (a non-seekable stream, a read error, or a
        single line longer than the window plus the prefix)
    """
    if max_bytes is None or max_bytes <= 0:
        return None

    try:
        if not file_object.seekable():
            return None

        file_object.seek(0, io.SEEK_END)
        size = file_object.tell()
        if end is not None:
            size = min(size, end)
        if size <= 0:
            return b""

        start = max(0, size - max_bytes)
        length = min(max_bytes, size - start)
        file_object.seek(start)
        data = _read_requested_bytes(file_object, length)
        if data is None or len(data) != length:
            return None

        if start == 0:
            return data

        prefix_length = min(start, max(0, max_prefix_bytes))
        if prefix_length <= 0:
            return None

        file_object.seek(start - prefix_length)
        prefix = _read_requested_bytes(file_object, prefix_length)
        if prefix is None or len(prefix) != prefix_length:
            return None

        combined = prefix + data
        # The window starts in the middle of combined. Drop the line that the
        # window starts in by cutting at the last newline before it, so a
        # marker split across the boundary is still a complete line.
        cut = prefix.rfind(b"\n")
        if cut >= 0:
            return combined[cut + 1 :]

        # No line break in the prefix: the line that the window starts in is
        # longer than we were allowed to look back. Drop it up to its own end.
        cut = data.find(b"\n")
        if cut < 0:
            return None
        return data[cut + 1 :]
    except (OSError, ValueError, TypeError, AttributeError, io.UnsupportedOperation):
        return None


def _gcode_command(line):
    """Returns the command word of a G-code line, or ``None``."""
    if not isinstance(line, str):
        return None
    line = line.split(";", 1)[0].strip()
    if not line:
        return None
    tokens = line.split()
    if (
        len(tokens) >= 2
        and len(tokens[0]) > 1
        and tokens[0][0] in ("N", "n")
        and tokens[0][1:].isdigit()
    ):
        tokens = tokens[1:]
    if not tokens:
        return None
    command = tokens[0].split("*", 1)[0].strip().upper()
    return command or None


def find_end_of_file_markers(data, markers):
    """
    Returns the configured G-code markers found as commands in ``data``.

    A marker only matches a line that starts with it as a complete command, so
    ``M84`` matches ``M84``, ``M84 X0`` and ``M84 ; disable steppers`` but not
    ``M840``. A line number (``N123``) and checksum (``*42``) are ignored, as
    are comments, and comparisons are case-insensitive. Marker entries are
    reduced to their leading command word too, so extra whitespace, a trailing
    comment or a different case does not stop them from matching. Non-string
    and empty entries are ignored.

    The result keeps the first-occurrence order of ``markers``, contains no
    duplicates, and consists of the normalized uppercase command words.

    Arguments:
        data (bytes): the file tail to search
        markers (list of str): the commands to look for

    Returns:
        list of str: the normalized markers that were found
    """
    if not data or not markers:
        return []

    wanted = []
    wanted_set = set()
    for marker in markers:
        command = _gcode_command(marker)
        if command and command not in wanted_set:
            wanted_set.add(command)
            wanted.append(command)

    if not wanted_set:
        return []

    found = set()
    for raw_line in data.splitlines():
        command = _gcode_command(raw_line.decode("ascii", "ignore"))
        if command in wanted_set:
            found.add(command)

    return [command for command in wanted if command in found]


# Comments that slicers only write once all G-code has been written
_SLICER_FOOTER = re.compile(
    rb""";\s*(
        EXECUTABLE_BLOCK_END$         # OrcaSlicer, Bambu Studio and their forks
        | \w+_config\ =\ begin$       # PrusaSlicer, SuperSlicer
        | filament\ used(?=\ (\[mm\]\ )?=)  # Slic3r and older versions of its forks
        | End\ of\ Gcode$             # Cura
        | Build\ Summary$             # Simplify3D
        | Print\ Time(?=:\ \d)        # ideaMaker
        | Estimated\ Build\ Time(?=:) # KISSlicer
        | ---\ filament\ used(?=:)    # Kiri:Moto
    )""",
    re.VERBOSE,
)


def find_slicer_footers(comments, tail=b""):
    """
    Returns the slicer footers found at the end of a file.

    Many slicers write a fixed comment once all G-code has been written, which
    proves that the file is complete whatever commands the end script uses.

    Arguments:
        comments (bytes): the trailing comment lines of the file, see
            :func:`read_trailing_comments`
        tail (bytes): the G-code before them. Only ``EXECUTABLE_BLOCK_END`` counts
            here, as Bambu Studio may write a fan command after it.

    Returns:
        list of str: the footers that were found, without the leading ``;``
    """
    found = []
    for data, wanted in ((tail, b"EXECUTABLE_BLOCK_END"), (comments, None)):
        for line in data.splitlines():
            match = _SLICER_FOOTER.match(line.strip())
            if match and wanted in (None, match.group(1)):
                footer = match.group(1).decode("ascii", "ignore")
                if footer not in found:
                    found.append(footer)
    return found
