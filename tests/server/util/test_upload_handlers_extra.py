"""Failure and header cases for the Tornado upload/download handlers.

``test_tornado_handlers`` covers the happy paths of the multipart rewriter, the
large response handler and the simple handlers. This module adds what the file
transfer code depends on when something goes wrong: a truncated multipart body
and the cleanup of its temp file, a unicode upload name, and the caching,
range, attachment and hidden-file behaviour of the storage download handler.
"""

import gzip
import os
import shutil
import tempfile

import pytest
from tornado.httputil import HTTPHeaders, ResponseStartLine
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

import octoprint.plugin
import octoprint.server
from octoprint.filemanager.storage.local import LocalFileStorage
from octoprint.server.util.tornado import (
    LargeResponseHandler,
    StorageFileDownloadHandler,
    UploadStorageFallbackHandler,
)

CRLF = "\r\n"
BOUNDARY = "TestMultiPartBoundary1234567890"


def make_multipart(parts):
    """Build a multipart/form-data body from (name, filename, ctype, data)."""
    body = ""
    for name, filename, content_type, payload in parts:
        body += f"--{BOUNDARY}{CRLF}"
        if filename:
            body += (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"{CRLF}'
            )
        else:
            body += f'Content-Disposition: form-data; name="{name}"{CRLF}'
        if content_type:
            body += f"Content-Type: {content_type}{CRLF}"
        body += CRLF + payload + CRLF
    body += f"--{BOUNDARY}--{CRLF}"
    return body.encode("utf-8")


def body_field(body, name):
    """Extract the value of a rewritten form field from a multipart body."""
    marker = b'name="%s"' % name.encode()
    start = body.index(marker)
    start = body.index(b"\r\n\r\n", start) + 4
    end = body.index(b"\r\n", start)
    return body[start:end].decode()


class _RecordingFallback:
    """Fallback that records the rewritten request and answers with 200."""

    def __init__(self):
        self.requests = []

    def __call__(self, request, body):
        record = {"body": body}
        if b'name="file.path"' in body:
            temp_path = body_field(body, "file.path")
            record["temp_path"] = temp_path
            record["temp_path_exists"] = os.path.exists(temp_path)
            if os.path.exists(temp_path):
                with open(temp_path, "rb") as handle:
                    record["temp_content"] = handle.read()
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


class UploadFailureTest(AsyncHTTPTestCase):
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

    def fetch_multipart(self, body):
        return self.fetch(
            "/scoped",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

    def upload_temp_entries(self):
        return sorted(os.listdir(self.tmpdir))

    def test_extended_filename_is_rewritten_as_unicode(self):
        body = (
            f"--{BOUNDARY}{CRLF}"
            f'Content-Disposition: form-data; name="file"; '
            f"filename*=UTF-8''caf%C3%A9.gcode{CRLF}"
            f"Content-Type: text/plain{CRLF}{CRLF}"
            f"G28{CRLF}"
            f"--{BOUNDARY}--{CRLF}"
        ).encode()

        response = self.fetch_multipart(body)

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert body_field(record["body"], "file.name") == "café.gcode"
        assert record["temp_content"] == b"G28"
        assert record["temp_path_exists"] is True
        assert not os.path.exists(record["temp_path"])
        assert self.upload_temp_entries() == []

    def test_reserved_field_rejection_cleans_up(self):
        body = make_multipart(
            [
                ("file", "cube.gcode", "text/plain", "G28"),
                ("file.path", None, None, "/etc/passwd"),
            ]
        )

        response = self.fetch_multipart(body)

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.upload_temp_entries() == []

    @pytest.mark.xfail(
        strict=True,
        reason="UploadStorageFallbackHandler only removes temp files of parts "
        "that finished (_files); a truncated body never finishes the open file "
        "part, so its temp file stays in the configured upload folder",
    )
    def test_truncated_multipart_is_rejected_and_cleans_up(self):
        body = make_multipart([("file", "truncated.gcode", "text/plain", "G28")])
        body = body[: -len(f"--{BOUNDARY}--{CRLF}")]

        response = self.fetch_multipart(body)

        assert response.code == 400
        assert self.fallback.requests == []
        assert self.upload_temp_entries() == []


class LargeResponseCachingTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        with open(os.path.join(self.tmpdir, "test.txt"), "wb") as handle:
            handle.write(b"0123456789")
        self.original = b"0123456789" * 100
        with open(os.path.join(self.tmpdir, "pre.txt"), "wb") as handle:
            handle.write(self.original)
        with open(os.path.join(self.tmpdir, "pre.txt.gz"), "wb") as handle:
            handle.write(gzip.compress(self.original))
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (r"/files/(.*)", LargeResponseHandler, {"path": self.tmpdir}),
                (
                    r"/pre/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir, "is_pre_compressed": True},
                ),
            ]
        )

    def test_if_modified_since_returns_not_modified(self):
        first = self.fetch("/files/test.txt")
        assert first.code == 200
        last_modified = first.headers["Last-Modified"]

        response = self.fetch(
            "/files/test.txt", headers={"If-Modified-Since": last_modified}
        )

        assert response.code == 304
        assert response.body == b""

    def test_precompressed_asset_if_none_match_returns_not_modified(self):
        first = self.fetch("/pre/pre.txt", headers={"Accept-Encoding": "gzip"})
        assert first.code == 200
        assert first.headers["X-Consumed-Content-Encoding"] == "gzip"

        response = self.fetch(
            "/pre/pre.txt",
            headers={
                "Accept-Encoding": "gzip",
                "If-None-Match": first.headers["ETag"],
            },
        )

        assert response.code == 304
        assert response.body == b""

    def test_open_ended_range_request(self):
        response = self.fetch("/files/test.txt", headers={"Range": "bytes=4-"})

        assert response.code == 206
        assert response.body == b"456789"
        assert response.headers["Content-Range"] == "bytes 4-9/10"
        assert response.headers["Content-Length"] == "6"

    def test_suffix_range_request(self):
        response = self.fetch("/files/test.txt", headers={"Range": "bytes=-3"})

        assert response.code == 206
        assert response.body == b"789"
        assert response.headers["Content-Range"] == "bytes 7-9/10"


class _FileManagerAdapter:
    """The five file manager methods ``StorageFileDownloadHandler`` reaches.

    A real :class:`LocalFileStorage` does the path sanitization and lookup, so
    the handler is exercised against real storage behaviour instead of a mock.
    """

    def __init__(self, storage):
        self._storage = storage
        self.registered_storages = {storage.storage: storage}

    def capabilities(self, storage):
        return self._storage.capabilities

    def file_exists(self, storage, path):
        return self._storage.file_exists(path)

    def get_storage_entry(self, storage, path):
        return self._storage.get_storage_entry(path)

    def read_file(self, storage, path):
        return self._storage.read_file(path)


class StorageFileDownloadHandlerTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.storage = LocalFileStorage(self.tmpdir, create=True)
        with open(os.path.join(self.tmpdir, "cube.gcode"), "wb") as handle:
            handle.write(b"G28\n")
        with open(os.path.join(self.tmpdir, "café.gcode"), "wb") as handle:
            handle.write(b"M104 S200\n")
        # a hidden file that sanitization must not make reachable
        with open(os.path.join(self.tmpdir, ".secret.gcode"), "wb") as handle:
            handle.write(b"secret\n")

        # valid_file_type needs the plugin manager to build the extension tree
        self.previous_plugin_manager = octoprint.plugin._instance
        if octoprint.plugin._instance is None:
            octoprint.plugin.plugin_manager(
                init=True,
                plugin_folders=[],
                plugin_bases=[],
                plugin_entry_points=[],
                plugin_disabled_list=[],
            )

        self.previous_file_manager = octoprint.server.fileManager
        octoprint.server.fileManager = _FileManagerAdapter(self.storage)

        super().setUp()

    def tearDown(self):
        super().tearDown()
        octoprint.server.fileManager = self.previous_file_manager
        octoprint.plugin._instance = self.previous_plugin_manager
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [(r"/downloads/files/([^/]+)/(.*)", StorageFileDownloadHandler, {})]
        )

    def test_download_sets_attachment_and_length(self):
        response = self.fetch("/downloads/files/local/cube.gcode")

        assert response.code == 200
        assert response.body == b"G28\n"
        assert response.headers["Content-Length"] == "4"
        disposition = response.headers["Content-Disposition"]
        assert 'filename="cube.gcode"' in disposition

    def test_unicode_download_name_is_url_encoded(self):
        response = self.fetch("/downloads/files/local/caf%C3%A9.gcode")

        assert response.code == 200
        assert response.body == b"M104 S200\n"
        disposition = response.headers["Content-Disposition"]
        assert 'filename="caf%C3%A9.gcode"' in disposition
        assert "filename*=UTF-8''caf%C3%A9.gcode" in disposition

    def test_hidden_file_is_refused(self):
        response = self.fetch("/downloads/files/local/.secret.gcode")

        assert response.code == 404
        assert b"secret" not in response.body

    def test_missing_file_is_404(self):
        response = self.fetch("/downloads/files/local/missing.gcode")

        assert response.code == 404
