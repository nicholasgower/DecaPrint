__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2024 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Helpers for post-processing incoming file uploads.

This module implements the server side of two upload features that both work on
the payload of an upload request before it is handed over to the file manager:

* decompression of ``.gz``, ``.xz`` and ``.zip`` uploads, so that analysis, the
  file list and printing always see a plain gcode file, and
* a chunked/resumable upload protocol which stages individual chunks on disk
  until a finalize request assembles them into the normal upload.

Both features are purely additive: a regular single request upload without any
of the new form fields behaves exactly like it always did.
"""

import gzip
import json
import lzma
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath

from octoprint.util import atomic_write, silent_remove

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


def compressed_upload_extensions():
    """
    Return the compressed upload extensions the web UI should offer.

    These are the gcode suffixes combined with the supported compression
    suffixes, plus a bare ``.zip`` because the stored name of a zip upload is
    derived from the upload's own name.
    """
    extensions = [
        f"{gcode}{suffix}" for gcode in GCODE_SUFFIXES for suffix in COMPRESSED_SUFFIXES
    ]
    extensions.append(".zip")
    return extensions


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


@dataclass
class ChunkedUploadState:
    """Current state of a chunked upload after a chunk was accepted."""

    upload_id: str
    offset: int
    upload_size: int | None = None


@dataclass
class ChunkedUploadResult:
    """A finalized chunked upload, ready to be handed to the file manager."""

    path: str
    size: int
    filename: str


_locks_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}
_last_cleanup = 0.0
_cleanup_interval = 5 * 60


def _lock_for(upload_id):
    with _locks_guard:
        lock = _locks.get(upload_id)
        if lock is None:
            lock = threading.RLock()
            _locks[upload_id] = lock
        return lock


class ChunkedUploadStore:
    """
    On-disk staging area for chunked uploads.

    Every upload lives in its own folder below ``base_folder/chunked`` and
    consists of a ``meta.json`` describing the upload and a ``data`` file that
    chunks are appended to. Chunks are only accepted at the exact offset that
    matches the current size of ``data``, which makes duplicates and gaps easy
    to detect and report.

    ``base_folder`` is expected to be a temporary folder that is cleaned on
    server startup, but abandoned uploads are also removed by the configurable
    TTL.
    """

    SUBFOLDER = "chunked"
    META_FILENAME = "meta.json"
    DATA_FILENAME = "data"

    def __init__(self, base_folder, ttl=24 * 60 * 60, max_size=None):
        self.base_folder = os.path.join(base_folder, self.SUBFOLDER)
        self.ttl = ttl
        self.max_size = max_size

    # ~~ public API

    def add_chunk(
        self,
        upload_id,
        offset,
        source_path,
        user=None,
        target=None,
        filename=None,
        chunk_size=None,
        upload_size=None,
        chunk_index=None,
        require_existing=False,
    ):
        """
        Append the chunk stored at ``source_path`` to the upload ``upload_id``.

        ``offset`` has to match the current size of the staged data exactly,
        anything else is reported as a conflict. Clients that identify their
        chunks by index instead of a byte range pass ``None`` as ``offset`` and
        the zero based position as ``chunk_index``; the chunk is then appended at
        the current end and a wrong index is reported as a conflict, which
        catches duplicates and gaps just like the offset check does.

        With ``require_existing`` an unknown upload is reported instead of being
        created, which keeps a finalize request from accepting an incomplete
        upload. Returns the new state of the upload.
        """
        self._validate_id(upload_id)
        if offset is not None and offset < 0:
            raise UploadProcessingError(400, "chunk_offset must not be negative")
        if chunk_index is not None and chunk_index < 0:
            raise UploadProcessingError(400, "chunk_index must not be negative")

        actual_size = os.path.getsize(source_path)
        if chunk_size is not None and chunk_size != actual_size:
            raise UploadProcessingError(
                400,
                f"chunk_size does not match the uploaded chunk ({chunk_size} != {actual_size})",
            )

        with _lock_for(upload_id):
            meta = self._load_meta(upload_id)
            if meta is None and require_existing:
                raise UploadProcessingError(404, "unknown chunked upload id")

            current_size = self._current_size(upload_id) if meta else 0
            if offset is None:
                offset = current_size
            self._check_size_cap(offset + actual_size)

            if meta is None:
                if offset != 0:
                    raise UploadProcessingError(
                        409,
                        f"unexpected chunk offset, expected 0 but got {offset}",
                    )
                if chunk_index not in (None, 0):
                    raise UploadProcessingError(
                        409,
                        f"unexpected chunk index, expected 0 but got {chunk_index}",
                    )
                meta = {
                    "upload_id": upload_id,
                    "user": user,
                    "target": target,
                    "filename": filename,
                    "upload_size": upload_size,
                    "created": time.time(),
                    "next_chunk": 0,
                }
                os.makedirs(self._upload_dir(upload_id), exist_ok=True)
            else:
                self._check_owner(meta, user)
                if target is not None and meta.get("target") != target:
                    raise UploadProcessingError(
                        409,
                        "chunked upload is bound to a different target storage",
                    )
                if filename is not None and meta.get("filename") != filename:
                    raise UploadProcessingError(
                        409,
                        "chunked upload is bound to a different file name",
                    )

                if offset != current_size:
                    raise UploadProcessingError(
                        409,
                        f"unexpected chunk offset, expected {current_size} but got {offset}",
                    )

                expected_index = meta.get("next_chunk", 0)
                if chunk_index is not None and chunk_index != expected_index:
                    raise UploadProcessingError(
                        409,
                        f"unexpected chunk index, expected {expected_index} but got {chunk_index}",
                    )

                stored_size = meta.get("upload_size")
                if upload_size is not None and stored_size not in (None, upload_size):
                    raise UploadProcessingError(
                        409,
                        "chunked upload was declared with a different total size",
                    )
                if upload_size is not None:
                    meta["upload_size"] = upload_size

            if upload_size is not None and offset + actual_size > upload_size:
                raise UploadProcessingError(
                    413,
                    f"chunk exceeds the declared total upload size of {upload_size} bytes",
                )

            if chunk_index is not None:
                meta["next_chunk"] = chunk_index + 1

            meta["updated"] = time.time()
            self._update_meta(upload_id, meta)

            with (
                open(source_path, "rb") as source,
                open(self._data_path(upload_id), "ab") as destination,
            ):
                shutil.copyfileobj(source, destination, COPY_BUFFER_SIZE)

            new_size = offset + actual_size
            self._maybe_cleanup()

        return ChunkedUploadState(
            upload_id=upload_id,
            offset=new_size,
            upload_size=meta.get("upload_size"),
        )

    def exists(self, upload_id):
        """Whether an upload with this id has been started already."""
        try:
            self._validate_id(upload_id)
        except UploadProcessingError:
            return False
        return os.path.isfile(self._meta_path(upload_id))

    def finalize(self, upload_id, user=None, expected_size=None):
        """
        Validate a complete chunked upload and return its staged data.

        The caller is responsible for handing the returned file to the file
        manager and calling :meth:`discard` afterwards.
        """
        self._validate_id(upload_id)

        with _lock_for(upload_id):
            meta = self._load_meta(upload_id)
            if meta is None:
                raise UploadProcessingError(404, "unknown chunked upload id")
            self._check_owner(meta, user)

            size = self._current_size(upload_id)
            if size <= 0:
                raise UploadProcessingError(400, "chunked upload is empty")

            if expected_size is not None and size != expected_size:
                raise UploadProcessingError(
                    409,
                    f"chunked upload size mismatch, expected {expected_size} but got {size}",
                )

            declared_size = meta.get("upload_size")
            if declared_size is not None and size != declared_size:
                raise UploadProcessingError(
                    409,
                    f"chunked upload size mismatch, expected {declared_size} but got {size}",
                )

            self._check_size_cap(size)

            return ChunkedUploadResult(
                path=self._data_path(upload_id),
                size=size,
                filename=meta.get("filename"),
            )

    def discard(self, upload_id):
        """Remove all data and metadata of an upload, if it exists."""
        try:
            self._validate_id(upload_id)
        except UploadProcessingError:
            return

        with _lock_for(upload_id):
            shutil.rmtree(self._upload_dir(upload_id), ignore_errors=True)
        with _locks_guard:
            _locks.pop(upload_id, None)

    def cleanup(self, now=None):
        """Remove all uploads that have not been touched for longer than the TTL."""
        if now is None:
            now = time.time()

        if not os.path.isdir(self.base_folder):
            return

        for entry in os.listdir(self.base_folder):
            path = os.path.join(self.base_folder, entry)
            if not os.path.isdir(path):
                continue

            last_activity = None
            try:
                with open(os.path.join(path, self.META_FILENAME), "rb") as f:
                    last_activity = json.load(f).get("updated")
            except (OSError, ValueError):
                last_activity = None

            if last_activity is None:
                try:
                    last_activity = os.path.getmtime(path)
                except OSError:
                    continue

            if now - last_activity > self.ttl:
                shutil.rmtree(path, ignore_errors=True)

    # ~~ internals

    def _maybe_cleanup(self):
        global _last_cleanup

        now = time.monotonic()
        if now - _last_cleanup < _cleanup_interval:
            return
        _last_cleanup = now
        self.cleanup()

    def _validate_id(self, upload_id):
        if not isinstance(upload_id, str) or not UPLOAD_ID_PATTERN.match(upload_id):
            raise UploadProcessingError(
                400,
                "upload_id must be 8 to 64 characters of a-z, A-Z, 0-9, _ or -",
            )

    def _check_size_cap(self, size):
        if self.max_size is not None and size > self.max_size:
            raise UploadProcessingError(
                413,
                f"chunked upload exceeds the maximum upload size of {self.max_size} bytes",
            )

    def _check_owner(self, meta, user):
        if meta.get("user") != user:
            raise UploadProcessingError(403, "chunked upload belongs to a different user")

    def _upload_dir(self, upload_id):
        return os.path.join(self.base_folder, upload_id)

    def _meta_path(self, upload_id):
        return os.path.join(self._upload_dir(upload_id), self.META_FILENAME)

    def _data_path(self, upload_id):
        return os.path.join(self._upload_dir(upload_id), self.DATA_FILENAME)

    def _current_size(self, upload_id):
        try:
            return os.path.getsize(self._data_path(upload_id))
        except OSError:
            return 0

    def _load_meta(self, upload_id):
        try:
            with open(self._meta_path(upload_id), "rb") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            self.discard(upload_id)
            raise UploadProcessingError(
                409, "chunked upload state is corrupt, please restart the upload"
            ) from exc

    def _update_meta(self, upload_id, meta):
        with atomic_write(
            self._meta_path(upload_id), mode="w", encoding="utf-8"
        ) as handle:
            json.dump(meta, handle)
