__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2024 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Helpers for post-processing incoming file uploads.

This module implements the server side of decompression of ``.gz``, ``.xz`` and
``.zip`` uploads, so that analysis, the file list and printing always see a plain
gcode file.

The feature is purely additive: a regular single request upload without a compressed
filename behaves exactly like it always did.
"""

import gzip
import lzma
import re
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath

from octoprint.util import silent_remove

COMPRESSED_SUFFIXES = (".gz", ".xz", ".zip")
"""Filename suffixes that are treated as compressed uploads."""

GCODE_SUFFIXES = (".gcode", ".gco", ".g")
"""Filename suffixes that are treated as gcode payloads."""

COPY_BUFFER_SIZE = 64 * 1024
"""Size of the blocks used when streaming uploads and decompressed data."""

UPLOAD_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
"""Accepted format of a chunked upload id."""


class UploadProcessingError(Exception):
    """An upload could not be processed for the client. Carries the HTTP status to report."""

    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class PreparedUpload:
    """A file ready to be handed to the file manager, plus a matching display name."""

    path: str
    name: str

    def cleanup(self):
        """Remove the temporary file, if it still exists."""
        silent_remove(self.path)


def _basename(filename):
    return (filename or "").replace("\\", "/").rsplit("/", 1)[-1]


def compression_suffix(filename):
    """Return the compressed upload suffix of ``filename`` or ``None`` if it isn't one."""
    lowered = _basename(filename).lower()
    for suffix in COMPRESSED_SUFFIXES:
        if lowered.endswith(suffix):
            return suffix
    return None


def is_compressed_upload(filename):
    """Whether ``filename`` designates a compressed upload."""
    return compression_suffix(filename) is not None


def is_gcode_filename(filename):
    """Whether ``filename`` carries one of the supported gcode suffixes."""
    lowered = _basename(filename).lower()
    return any(lowered.endswith(suffix) for suffix in GCODE_SUFFIXES)


def decompressed_upload_name(filename):
    """
    Return the name a compressed upload will be stored under, or ``None`` if it
    cannot be turned into a gcode file.

    ``model.gcode.gz`` becomes ``model.gcode``, ``model.zip`` becomes
    ``model.gcode``. For ``.gz`` and ``.xz`` the name without the compression
    suffix has to be a gcode name already, otherwise ``None`` is returned.
    """
    suffix = compression_suffix(filename)
    if suffix is None:
        return _basename(filename)

    name = _basename(filename)[: -len(suffix)]
    if not name:
        return None
    if is_gcode_filename(name):
        return name
    if suffix == ".zip":
        return name + ".gcode"
    return None


def _validate_archive_member(name):
    """
    Reject zip members that try to escape the extraction location.

    We never write to the member's name, but rejecting such archives outright
    keeps malicious payloads from ever reaching the file manager and protects
    against future changes that might trust the member name.
    """
    if not name or "\x00" in name:
        raise UploadProcessingError(400, "zip upload contains an invalid file name")

    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise UploadProcessingError(400, "zip upload contains an absolute path")

    if any(part == ".." for part in PurePosixPath(normalized).parts):
        raise UploadProcessingError(400, "zip upload contains a path traversal attempt")


def _is_symlink(info):
    return info.external_attr and (info.external_attr >> 16) & 0o170000 == 0o120000


def _copy_capped(source, destination, max_size):
    """
    Stream ``source`` into ``destination``, refusing to write more than
    ``max_size`` bytes. Returns the number of bytes written.
    """
    written = 0
    while True:
        block = source.read(COPY_BUFFER_SIZE)
        if not block:
            break

        written += len(block)
        if max_size is not None and written > max_size:
            raise UploadProcessingError(
                413,
                "decompressed upload exceeds the configured maximum size",
            )
        destination.write(block)

    return written


def _open_zip_payload(source_path):
    """
    Open the single gcode member of a zip archive and validate the archive.

    Returns the member's stream. The archive is kept open by the returned
    context manager, so this has to be used as a context manager:

    .. code-block:: python

        with _open_zip_payload(path) as payload:
            ...
    """
    archive = zipfile.ZipFile(source_path)
    try:
        members = [info for info in archive.infolist() if not info.is_dir()]
        if len(members) != 1:
            raise UploadProcessingError(
                400,
                "zip upload must contain exactly one gcode file",
            )

        info = members[0]
        _validate_archive_member(info.filename)
        if _is_symlink(info):
            raise UploadProcessingError(400, "zip upload contains a symbolic link")
        if not is_gcode_filename(info.filename):
            raise UploadProcessingError(
                400,
                "zip upload does not contain a gcode file",
            )

        stream = archive.open(info)
    except Exception:
        archive.close()
        raise

    return _ZipPayload(archive, stream)


class _ZipPayload:
    def __init__(self, archive, stream):
        self._archive = archive
        self._stream = stream

    def __enter__(self):
        return self._stream

    def __exit__(self, *args):
        self._stream.close()
        self._archive.close()
        return False


def _open_reader(source_path, suffix):
    if suffix == ".gz":
        return gzip.open(source_path, "rb")
    if suffix == ".xz":
        return lzma.open(source_path, "rb")
    raise ValueError(f"Unsupported compression suffix: {suffix}")


def decompress_upload(source_path, filename, destination_dir, max_size):
    """
    Decompress a compressed upload into a new temporary file in ``destination_dir``.

    The payload is streamed in fixed size blocks and never loaded into memory as
    a whole. Decompressed output larger than ``max_size`` is rejected. Returns a
    :class:`PreparedUpload`; the caller is responsible for calling
    :meth:`PreparedUpload.cleanup` once the file has been handed to the file
    manager.

    Raises :class:`UploadProcessingError` for anything the client can fix.
    """
    suffix = compression_suffix(filename)
    if suffix is None:
        raise ValueError(f"{filename} is not a compressed upload")

    if max_size is not None and max_size <= 0:
        raise UploadProcessingError(400, "compressed uploads are disabled")

    name = decompressed_upload_name(filename)
    if name is None:
        raise UploadProcessingError(
            400,
            "compressed upload does not contain a gcode file",
        )

    handle = tempfile.NamedTemporaryFile(
        mode="wb",
        prefix="octoprint-decompress-",
        suffix=".tmp",
        dir=destination_dir,
        delete=False,
    )
    destination_path = handle.name

    try:
        with handle:
            if suffix == ".zip":
                with _open_zip_payload(source_path) as payload:
                    _copy_capped(payload, handle, max_size)
            else:
                with _open_reader(source_path, suffix) as payload:
                    _copy_capped(payload, handle, max_size)
    except UploadProcessingError:
        silent_remove(destination_path)
        raise
    except (
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
        ValueError,
        lzma.LZMAError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
    ) as exc:
        silent_remove(destination_path)
        raise UploadProcessingError(400, "upload could not be decompressed") from exc
    except Exception as exc:
        silent_remove(destination_path)
        raise UploadProcessingError(500, "upload could not be decompressed") from exc

    return PreparedUpload(destination_path, name)
