"""Edge cases for uploads: multipart fallback, chunk metadata and cleanup.

The Tornado upload handler and the staging store are exercised with real
requests and temporary directories. Failure paths assert that no temporary
multipart file, decompressed file or staged chunk directory is left behind.
"""

from __future__ import annotations

import gzip
import io
import os
import re
import shutil
import tempfile
import time

import pytest
from tornado.httputil import HTTPHeaders, ResponseStartLine
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application
from werkzeug.formparser import parse_form_data

import octoprint.server.upload as upload
from octoprint.server.upload import (
    ChunkedUploadStore,
    UploadProcessingError,
    decompress_upload,
)
from octoprint.server.util.tornado import UploadStorageFallbackHandler

CRLF = "\r\n"
BOUNDARY = "TestMultiPartBoundary1234567890"
TEMP_PATH_RE = re.compile(
    rb'name="[^"]*\.path"\r\nContent-Type:[^\r\n]*\r\n\r\n([^\r\n]+)\r\n'
)


def make_multipart(parts, boundary=BOUNDARY):
    """Build a multipart/form-data body from (name, filename, ctype, payload)."""
    body = b""
    for name, filename, content_type, payload in parts:
        if isinstance(payload, str):
            payload = payload.encode()
        body += f"--{boundary}{CRLF}".encode()
        if filename:
            body += (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"{CRLF}'
            ).encode()
        else:
            body += f'Content-Disposition: form-data; name="{name}"{CRLF}'.encode()
        if content_type:
            body += f"Content-Type: {content_type}{CRLF}".encode()
        body += CRLF.encode() + payload + CRLF.encode()
    body += f"--{boundary}--{CRLF}".encode()
    return body


def _parse_rewritten(request, body):
    content_type = request.headers.get("Content-Type")
    if not content_type or not content_type.startswith("multipart/form-data"):
        return None, None
    environ = {
        "wsgi.input": io.BytesIO(body),
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": content_type,
        "REQUEST_METHOD": "POST",
    }
    _, form, files = parse_form_data(environ)
    return form, files


class _RecordingFallback:
    def __init__(self):
        self.requests = []

    def __call__(self, request, body):
        record = {"body": body}

        paths = [p.decode("utf-8") for p in TEMP_PATH_RE.findall(body)]
        if paths:
            record["temp_paths"] = paths
            record["temp_exists"] = [os.path.exists(p) for p in paths]
            contents = []
            for path in paths:
                if os.path.exists(path):
                    with open(path, "rb") as handle:
                        contents.append(handle.read())
                else:
                    contents.append(None)
            record["temp_contents"] = contents

        record["form"], _ = _parse_rewritten(request, body)
        self.requests.append(record)

        payload = b"fallback"
        request.connection.write_headers(
            ResponseStartLine("HTTP/1.1", 200, "OK"),
            HTTPHeaders(
                {
                    "Content-Type": "text/plain",
                    "Content-Length": str(len(payload)),
                }
            ),
            chunk=payload,
        )
        request.connection.finish()


class UploadFallbackEdgeTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.fallback = _RecordingFallback()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (
                    r"/scoped",
                    UploadStorageFallbackHandler,
                    {"fallback": self.fallback, "path": self.tmpdir},
                )
            ]
        )

    def post_multipart(self, parts):
        return self.fetch(
            "/scoped",
            method="POST",
            body=make_multipart(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

    def temp_entries(self):
        return sorted(os.listdir(self.tmpdir))

    def test_truncated_multipart_with_open_second_part_cleans_all_temp_files(self):
        body = make_multipart(
            [
                ("first", "first.gcode", "text/plain", "G28"),
                ("second", "second.gcode", "text/plain", "M104 S200"),
            ]
        )
        closing = f"--{BOUNDARY}--{CRLF}".encode()
        assert body.endswith(closing)
        body = body[: -len(closing)]

        response = self.fetch(
            "/scoped",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_truncated_part_header_cleans_earlier_temp_file(self):
        first = make_multipart([("first", "first.gcode", "text/plain", "G28")])
        header_start = first.index(b'Content-Disposition: form-data; name="first"')
        body = first[: header_start + 10]

        response = self.fetch(
            "/scoped",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_extended_filename_with_newline_is_rejected(self):
        body = (
            f"--{BOUNDARY}{CRLF}"
            f'Content-Disposition: form-data; name="file"; '
            f"filename*=UTF-8''evil%0A.gcode{CRLF}"
            f"Content-Type: text/plain{CRLF}{CRLF}"
            f"G28{CRLF}"
            f"--{BOUNDARY}--{CRLF}"
        ).encode()

        response = self.fetch(
            "/scoped",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_put_and_patch_plain_bodies_are_passed_through(self):
        for method in ("PUT", "PATCH"):
            with self.subTest(method=method):
                response = self.fetch("/scoped", method=method, body=b"payload")

                assert response.code == 200
                assert self.fallback.requests[-1]["body"] == b"payload"

    def test_multiple_file_parts_are_rewritten_and_cleaned(self):
        response = self.post_multipart(
            [
                ("first", "one.gcode", "text/plain", "G28"),
                ("second", "two.gcode", "text/plain", "M104"),
            ]
        )

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert record["temp_exists"] == [True, True]
        assert record["temp_contents"] == [b"G28", b"M104"]
        assert all(not os.path.exists(path) for path in record["temp_paths"])
        assert self.temp_entries() == []

    def test_rewritten_fields_carry_values(self):
        response = self.post_multipart(
            [
                ("file", "test.gcode", "text/plain", "G28"),
                ("select", None, None, "true"),
            ]
        )

        assert response.code == 200
        form = self.fallback.requests[-1]["form"]
        assert form["file.name"] == "test.gcode"
        assert form["file.size"] == "3"
        assert form["file.content_type"] == "text/plain"
        assert form["select"] == "true"


class ChunkedHandlerEdgeTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.fallback = _RecordingFallback()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (
                    r"/api/files/local",
                    UploadStorageFallbackHandler,
                    {
                        "fallback": self.fallback,
                        "path": self.tmpdir,
                        "max_chunk_size": 64,
                        "max_upload_size": 4096,
                    },
                )
            ]
        )

    def send_chunk(self, payload, content_range=None, fields=None):
        parts = [("file", "model.gcode", "text/plain", payload)]
        for name, value in (fields or {}).items():
            parts.append((name, None, None, value))
        headers = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
        if content_range is not None:
            headers["Content-Range"] = content_range
        return self.fetch(
            "/api/files/local",
            method="POST",
            body=make_multipart(parts),
            headers=headers,
        )

    def temp_entries(self):
        return sorted(os.listdir(self.tmpdir))

    def test_chunks_without_chunk_field_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", fields={"chunks": "2"})

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_zero_chunks_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", fields={"chunk": "0", "chunks": "0"})

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_chunk_index_must_be_below_chunks(self):
        response = self.send_chunk(b"G1 X0 Y0\n", fields={"chunk": "2", "chunks": "2"})

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_invalid_chunk_numbers_rejected(self):
        cases = [
            {"chunk": "x", "chunks": "2"},
            {"chunk": "0", "chunks": "x"},
            {"chunk": "-1", "chunks": "2"},
            {"chunk": "0", "chunks": "9" * 5000},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                response = self.send_chunk(b"G1 X0 Y0\n", fields=fields)

                assert response.code == 400
                assert self.fallback.requests == []
                assert self.temp_entries() == []

    def test_invalid_content_range_headers_rejected(self):
        for header in (
            "bytes 5-4/20",
            "bytes 0-20/20",
            "bytes 0-8/5",
            "bytes 0-8/*",
            "bytes 0-8/" + "9" * 5000,
        ):
            with self.subTest(header=header):
                response = self.send_chunk(b"G1 X0 Y0\n", content_range=header)

                assert response.code == 400
                assert self.fallback.requests == []
                assert self.temp_entries() == []

    def test_content_range_with_chunk_fields_requires_total(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 0-8/*",
            fields={"chunk": "0", "chunks": "2"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_chunk_zero_must_start_at_offset_zero(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 5-13/20",
            fields={"chunk": "0", "chunks": "2"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_last_chunk_flag_must_match_content_range(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 0-8/20",
            fields={"chunk": "1", "chunks": "2"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_non_ascii_upload_id_is_rejected(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 0-8/20",
            fields={"upload_id": "ünïd-upload"},
        )

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.temp_entries() == []

    def test_index_only_chunk_over_max_chunk_size_rejected(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n" * 10, fields={"chunk": "0", "chunks": "2"}
        )

        assert response.code == 413
        assert self.fallback.requests == []
        assert self.temp_entries() == []


def _upload_store(tmp_path, **kwargs):
    return ChunkedUploadStore(str(tmp_path), **kwargs)


def _chunk_file(tmp_path, name, payload):
    path = tmp_path / name
    path.write_bytes(payload)
    return str(path)


def test_store_discard_invalid_id_does_not_remove_outside_directory(tmp_path):
    store = _upload_store(tmp_path)
    victim = tmp_path / "victim"
    victim.mkdir()
    sentinel = victim / "keep.txt"
    sentinel.write_text("keep")

    store.discard("../victim")

    assert sentinel.read_text() == "keep"
    assert victim.is_dir()


def test_store_finalize_empty_upload_rejected(tmp_path):
    store = _upload_store(tmp_path)
    source = tmp_path / "empty"
    source.write_bytes(b"")

    store.add_chunk(
        "upload-01234567",
        0,
        str(source),
        user="alice",
        target="local",
        filename="model.gcode",
    )
    try:
        with pytest.raises(UploadProcessingError) as exc:
            store.finalize("upload-01234567", user="alice")
        assert exc.value.status_code == 400
        assert "empty" in str(exc.value)
    finally:
        store.discard("upload-01234567")


def test_store_negative_offset_and_index_rejected(tmp_path):
    store = _upload_store(tmp_path)
    source = _chunk_file(tmp_path, "chunk", b"G1 X0 Y0\n")

    with pytest.raises(UploadProcessingError) as exc:
        store.add_chunk(
            "upload-01234567", -1, source, user="alice", filename="model.gcode"
        )
    assert exc.value.status_code == 400

    with pytest.raises(UploadProcessingError) as exc:
        store.add_chunk(
            "upload-01234567",
            None,
            source,
            user="alice",
            filename="model.gcode",
            chunk_index=-1,
        )
    assert exc.value.status_code == 400


def test_store_finalize_invalid_id_rejected(tmp_path):
    store = _upload_store(tmp_path)

    with pytest.raises(UploadProcessingError) as exc:
        store.finalize("../evil", user="alice")

    assert exc.value.status_code == 400


def test_store_corrupt_metadata_discards_upload_dir(tmp_path):
    store = _upload_store(tmp_path)
    upload_dir = tmp_path / ChunkedUploadStore.SUBFOLDER / "upload-01234567"
    upload_dir.mkdir(parents=True)
    (upload_dir / ChunkedUploadStore.META_FILENAME).write_text("not json")
    source = _chunk_file(tmp_path, "chunk", b"G1 X0 Y0\n")

    with pytest.raises(UploadProcessingError) as exc:
        store.add_chunk(
            "upload-01234567",
            0,
            source,
            user="alice",
            filename="model.gcode",
        )

    assert exc.value.status_code == 409
    assert not upload_dir.exists()


def test_store_cleanup_ignores_stray_files_and_removes_aged_orphans(tmp_path):
    store = _upload_store(tmp_path, ttl=60)
    os.makedirs(store.base_folder)
    stray = tmp_path / ChunkedUploadStore.SUBFOLDER / "stray.txt"
    stray.write_text("keep")
    orphan = tmp_path / ChunkedUploadStore.SUBFOLDER / "orphan"
    orphan.mkdir()
    old = time.time() - 120
    os.utime(orphan, (old, old))
    fresh = tmp_path / ChunkedUploadStore.SUBFOLDER / "fresh"
    fresh.mkdir()

    store.cleanup()

    assert stray.exists()
    assert not orphan.exists()
    assert fresh.exists()


def test_decompress_unexpected_error_cleans_partial_temp(tmp_path, monkeypatch):
    source = tmp_path / "model.gcode.gz"
    with gzip.open(source, "wb") as handle:
        handle.write(b"G1 X0 Y0\n" * 10)
    workdir = tmp_path / "out"
    workdir.mkdir()

    class Boom(Exception):
        pass

    def boom(*args, **kwargs):
        raise Boom("unexpected")

    monkeypatch.setattr(upload, "_copy_capped", boom)

    with pytest.raises(UploadProcessingError) as exc:
        decompress_upload(str(source), "model.gcode.gz", str(workdir), 1024)

    assert exc.value.status_code == 500
    assert list(workdir.iterdir()) == []


def test_decompress_unsupported_suffix_raises_value_error_without_temp(tmp_path):
    source = tmp_path / "model.gcode"
    source.write_bytes(b"G1 X0 Y0\n")
    workdir = tmp_path / "out"
    workdir.mkdir()

    with pytest.raises(ValueError):
        decompress_upload(str(source), "model.gcode", str(workdir), 1024)

    assert list(workdir.iterdir()) == []


def test_decompress_empty_gzip_succeeds(tmp_path):
    source = tmp_path / "model.gcode.gz"
    with gzip.open(source, "wb"):
        pass

    prepared = decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 1024)
    try:
        assert prepared.name == "model.gcode"
        with open(prepared.path, "rb") as handle:
            assert handle.read() == b""
    finally:
        prepared.cleanup()

    assert not os.path.exists(prepared.path)
