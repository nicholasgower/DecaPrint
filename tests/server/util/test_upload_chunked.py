"""End-to-end tests for chunked multipart uploads in the tornado upload handler.

The requests in this module are what jQuery fileupload with ``maxChunkSize``
sends: several multipart requests, each carrying one slice of the file and a
``Content-Range`` header. A fallback that uses the real
:class:`octoprint.server.upload.ChunkedUploadStore` stands in for the file upload
API, so the tests cover the whole path from the HTTP request through the
multipart rewrite to the assembled bytes.
"""

import io
import json
import os
import re
import shutil
import tempfile
import time

from tornado.httputil import HTTPHeaders, ResponseStartLine
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application
from werkzeug.formparser import parse_form_data

from octoprint.server.upload import ChunkedUploadStore, UploadProcessingError
from octoprint.server.util.tornado import UploadStorageFallbackHandler

CRLF = "\r\n"
BOUNDARY = "TestMultiPartBoundary1234567890"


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


class _ChunkedFallback:
    """Fallback that stages chunks with the real store and records the result."""

    def __init__(self, tmpdir, ttl=60, max_size=1024 * 1024):
        self.store = ChunkedUploadStore(tmpdir, ttl=ttl, max_size=max_size)
        self.requests = []
        self.assembled = []

    def __call__(self, request, body):
        content_type = request.headers.get("Content-Type")
        environ = {
            "wsgi.input": io.BytesIO(body),
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": content_type,
            "REQUEST_METHOD": "POST",
        }
        _, form, files = parse_form_data(environ)
        assert not files

        record = {
            "upload_id": form.get("upload_id"),
            "chunk_offset": form.get("chunk_offset"),
            "chunk_index": form.get("chunk_index"),
            "chunk_size": form.get("chunk_size"),
            "upload_size": form.get("upload_size"),
            "finalize": form.get("upload_finalize"),
            "select": form.get("select"),
            "name": form.get("file.name"),
            "size": form.get("file.size"),
            "path": form.get("file.path"),
        }
        if record["path"] and os.path.exists(record["path"]):
            with open(record["path"], "rb") as handle:
                record["content"] = handle.read()
        self.requests.append(record)

        try:
            self._handle(request, record)
        except UploadProcessingError as exc:
            self._respond(request, exc.status_code, str(exc).encode())
        except Exception as exc:  # pragma: no cover - surfaced by the assertion
            self._respond(request, 500, str(exc).encode())

    def _handle(self, request, record):
        if record["upload_id"] and record["finalize"] != "true":
            state = self.store.add_chunk(
                record["upload_id"],
                _optional_int(record["chunk_offset"]),
                record["path"],
                user="alice",
                target="local",
                filename=record["name"],
                chunk_size=_optional_int(record["chunk_size"]),
                upload_size=_optional_int(record["upload_size"]),
                chunk_index=_optional_int(record["chunk_index"]),
            )
            self._respond(
                request,
                202,
                json.dumps(
                    {"uploadId": state.upload_id, "offset": state.offset, "done": False}
                ).encode(),
            )
            return

        if record["upload_id"] and record["finalize"] == "true":
            if record["chunk_offset"] is not None or record["chunk_index"] is not None:
                self.store.add_chunk(
                    record["upload_id"],
                    _optional_int(record["chunk_offset"]),
                    record["path"],
                    user="alice",
                    target="local",
                    filename=record["name"],
                    chunk_size=_optional_int(record["chunk_size"]),
                    upload_size=_optional_int(record["upload_size"]),
                    chunk_index=_optional_int(record["chunk_index"]),
                    require_existing=True,
                )
            finalized = self.store.finalize(record["upload_id"], user="alice")
            with open(finalized.path, "rb") as handle:
                self.assembled.append(handle.read())
            self.store.discard(record["upload_id"])
            self._respond(request, 201, b'{"done": true}')
            return

        # a regular single request upload is passed through unchanged
        self._respond(request, 200, record.get("content", b""))

    @staticmethod
    def _respond(request, status, payload):
        request.connection.write_headers(
            ResponseStartLine("HTTP/1.1", status, "OK"),
            HTTPHeaders(
                {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(payload)),
                }
            ),
            chunk=payload,
        )
        request.connection.finish()


def _optional_int(value):
    return None if value is None or value == "" else int(value)


class ChunkedUploadTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.fallback = _ChunkedFallback(self.tmpdir)
        self.max_chunk_size = 64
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
                        "max_chunk_size": self.max_chunk_size,
                        "max_upload_size": 4096,
                    },
                ),
                (
                    r"/other",
                    UploadStorageFallbackHandler,
                    {"fallback": self.fallback, "path": self.tmpdir},
                ),
            ]
        )

    # ~~ helpers

    def send_chunk(
        self, payload, content_range=None, fields=None, path="/api/files/local", **headers
    ):
        parts = [("file", "model.gcode", "text/plain", payload)]
        for name, value in (fields or {}).items():
            parts.append((name, None, None, value))

        request_headers = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
        if content_range is not None:
            request_headers["Content-Range"] = content_range
        request_headers.update(headers)

        return self.fetch(
            path,
            method="POST",
            body=make_multipart(parts),
            headers=request_headers,
        )

    def temp_files(self):
        """The per-request multipart temp files, not the staged chunk folders."""
        return sorted(
            entry
            for entry in os.listdir(self.tmpdir)
            if os.path.isfile(os.path.join(self.tmpdir, entry))
        )

    def staged_uploads(self):
        chunked = os.path.join(self.tmpdir, ChunkedUploadStore.SUBFOLDER)
        if not os.path.isdir(chunked):
            return []
        return sorted(os.listdir(chunked))

    # ~~ single request behaviour

    def test_single_chunk_content_range_is_a_regular_upload(self):
        payload = b"G1 X0 Y0\n"

        response = self.send_chunk(payload, content_range=f"bytes 0-8/{len(payload)}")

        assert response.code == 200
        assert response.body == payload
        record = self.fallback.requests[-1]
        assert record["upload_id"] is None
        assert record["finalize"] is None
        assert record["content"] == payload
        assert self.staged_uploads() == []
        assert self.temp_files() == []

    def test_single_chunk_index_is_a_regular_upload(self):
        payload = b"G1 X0 Y0\n"

        response = self.send_chunk(payload, fields={"chunk": "0", "chunks": "1"})

        assert response.code == 200
        assert response.body == payload
        record = self.fallback.requests[-1]
        assert record["upload_id"] is None
        assert self.staged_uploads() == []

    def test_non_api_path_is_not_treated_as_chunked(self):
        payload = b"G1 X0 Y0\n"

        response = self.send_chunk(payload, content_range="bytes 5-8/20", path="/other")

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert record["upload_id"] is None
        assert record["content"] == payload

    # ~~ assembling a multi chunk upload

    def test_content_range_chunks_assemble_to_the_exact_bytes(self):
        payload = b"G1 X0 Y0\n" * 20
        chunks = [payload[i : i + 20] for i in range(0, len(payload), 20)]

        for index, chunk in enumerate(chunks):
            start = index * 20
            response = self.send_chunk(
                chunk,
                content_range=f"bytes {start}-{start + len(chunk) - 1}/{len(payload)}",
                fields={"select": "true"} if index == len(chunks) - 1 else None,
            )
            assert response.code == (201 if index == len(chunks) - 1 else 202)
            assert self.temp_files() == []

        assert self.fallback.assembled == [payload]
        assert self.staged_uploads() == []
        assert self.fallback.requests[-1]["select"] == "true"
        ids = {record["upload_id"] for record in self.fallback.requests}
        assert len(ids) == 1
        assert re.fullmatch(r"[A-Za-z0-9_-]{8,64}", ids.pop())

    def test_chunk_and_chunks_fields_assemble_to_the_exact_bytes(self):
        payload = b"G1 X1 Y1\n" * 6
        chunks = [payload[i : i + 9] for i in range(0, len(payload), 9)]

        for index, chunk in enumerate(chunks):
            response = self.send_chunk(
                chunk,
                fields={"chunk": str(index), "chunks": str(len(chunks))},
            )
            assert response.code == (201 if index == len(chunks) - 1 else 202)

        assert self.fallback.assembled == [payload]
        assert self.staged_uploads() == []

    def test_client_upload_id_is_used(self):
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 0-8/20",
            fields={"upload_id": "my-client-upload-1"},
        )

        assert response.code == 202
        assert self.fallback.requests[-1]["upload_id"] == "my-client-upload-1"

    def test_derived_upload_id_is_stable_and_bound_to_the_credentials(self):
        first = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 0-8/20",
            Authorization="Bearer first",
        )
        assert first.code == 202

        second = self.send_chunk(
            b"G1 X1 Y0\n",
            content_range="bytes 9-17/20",
            Authorization="Bearer first",
        )
        assert second.code == 202

        third = self.send_chunk(
            b"G1 X2 Y0\n",
            content_range="bytes 0-8/20",
            Authorization="Bearer second",
        )
        assert third.code == 202

        ids = [record["upload_id"] for record in self.fallback.requests]
        assert ids[0] == ids[1]
        assert ids[2] != ids[0]
        assert len(self.staged_uploads()) == 2

    # ~~ invalid chunk sequences

    def test_out_of_order_chunk_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 9-17/20")

        assert response.code == 409
        assert b"expected 0" in response.body
        assert self.staged_uploads() == []
        assert self.temp_files() == []

    def test_duplicate_chunk_is_rejected(self):
        assert self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 0-8/20").code == 202

        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 0-8/20")

        assert response.code == 409
        assert self.temp_files() == []

    def test_duplicate_chunk_index_is_rejected(self):
        assert (
            self.send_chunk(b"G1 X0 Y0\n", fields={"chunk": "0", "chunks": "3"}).code
            == 202
        )

        response = self.send_chunk(b"G1 X0 Y0\n", fields={"chunk": "0", "chunks": "3"})

        assert response.code == 409
        assert self.staged_uploads() != []

    def test_content_range_size_mismatch_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 0-9/20")

        assert response.code == 400
        assert self.staged_uploads() == []
        assert self.temp_files() == []

    def test_invalid_content_range_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes nope")

        assert response.code == 400
        assert self.temp_files() == []

    def test_chunk_beyond_total_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 15-23/20")

        assert response.code == 400
        assert self.temp_files() == []

    def test_chunk_without_chunks_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", fields={"chunk": "0"})

        assert response.code == 400
        assert self.temp_files() == []

    def test_inconsistent_chunk_metadata_is_rejected(self):
        # the range ends the file but the chunk says it is not the last one
        response = self.send_chunk(
            b"G1 X0 Y0\n",
            content_range="bytes 11-19/20",
            fields={"chunk": "0", "chunks": "2"},
        )

        assert response.code == 400
        assert self.staged_uploads() == []
        assert self.temp_files() == []

    def test_oversized_chunk_is_rejected_before_reading(self):
        response = self.send_chunk(b"G1 X0 Y0\n" * 10, content_range="bytes 0-89/180")

        assert response.code == 413
        assert self.fallback.requests == []
        assert self.temp_files() == []

    def test_oversized_total_is_rejected(self):
        response = self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 0-8/100000")

        assert response.code == 413
        assert self.fallback.requests == []
        assert self.temp_files() == []

    # ~~ cleanup

    def test_missing_final_chunk_is_removed_by_the_timeout(self):
        assert self.send_chunk(b"G1 X0 Y0\n", content_range="bytes 0-8/20").code == 202
        assert len(self.staged_uploads()) == 1
        assert self.temp_files() == []

        self.fallback.store.cleanup(now=time.time() + self.fallback.store.ttl + 1)

        assert self.staged_uploads() == []
        assert self.temp_files() == []

    def test_temp_file_is_removed_after_each_chunk(self):
        for start in (0, 9):
            response = self.send_chunk(
                b"G1 X0 Y0\n", content_range=f"bytes {start}-{start + 8}/20"
            )
            assert response.code == 202
            assert self.temp_files() == []
