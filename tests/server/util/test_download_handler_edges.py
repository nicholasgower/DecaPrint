"""Edge cases for the download handlers in ``octoprint.server.util.tornado``.

These complement the existing handler tests with the conditional request,
range, HEAD and precompressed paths that the main module does not assert:
weak ETag candidate lists, HEAD conditional/range responses, malformed and
unsatisfiable ranges, entries without a modification date, and precompressed
assets served with and without ``Accept-Encoding: gzip``.
"""

from __future__ import annotations

import gzip
import io
import os
import shutil
import tempfile
from types import SimpleNamespace
from unittest import mock

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from octoprint.server.util.tornado import (
    LargeResponseHandler,
    StorageFileDownloadHandler,
)

GCODE = b"G28\nM104 S200\n"


class _Storage:
    def __init__(self, content=GCODE):
        self.content = content

    @property
    def read_file(self):
        return True

    def open(self):
        if self.content is None:
            raise FileNotFoundError("vanished")
        return io.BytesIO(self.content)


class _FileManager:
    def __init__(self, content=GCODE, entry_date=1_700_000_000):
        self.registered_storages = {"local"}
        self._storage = _Storage(content)
        self.exists = True
        self.hide_entry = False
        self.entry_date = entry_date

    def file_exists(self, storage, path):
        return self.exists

    def capabilities(self, storage):
        return self._storage

    def read_file(self, storage, path):
        return self._storage.open()

    def get_storage_entry(self, storage, path):
        if not self.exists or self.hide_entry:
            return None
        content = self._storage.content
        size = len(GCODE) if content is None else len(content)
        return SimpleNamespace(
            name=path.rsplit("/", 1)[-1],
            size=size,
            date=self.entry_date,
        )


class StorageFileDownloadHandlerEdgeTest(AsyncHTTPTestCase):
    def setUp(self):
        self.manager = _FileManager()
        self.validator = mock.Mock()
        super().setUp()
        self.patcher = mock.patch("octoprint.server.fileManager", self.manager)
        self.patcher.start()
        appointment = mock.patch(
            "octoprint.filemanager.valid_file_type", return_value=True
        )
        appointment.start()
        self.addCleanup(appointment.stop)
        mimetype = mock.patch(
            "octoprint.filemanager.get_mime_type", return_value="text/plain"
        )
        mimetype.start()
        self.addCleanup(mimetype.stop)

    def tearDown(self):
        self.patcher.stop()
        super().tearDown()

    def get_app(self):
        return Application(
            [
                (
                    r"/downloads/files/([^/]+)/(.*)",
                    StorageFileDownloadHandler,
                    {"access_validation": self.validator},
                )
            ]
        )

    def _get(self, path="/downloads/files/local/cube.gcode", **kwargs):
        return self.fetch(path, **kwargs)

    def test_if_none_match_accepts_a_candidate_list(self):
        first = self._get()
        etag = first.headers["ETag"]

        response = self._get(
            headers={"If-None-Match": f'W/"something-else", {etag}, "another"'}
        )

        assert response.code == 304
        assert response.body == b""
        assert response.headers["ETag"] == etag

    def test_star_with_surrounding_whitespace_answers_304(self):
        response = self._get(headers={"If-None-Match": " * "})

        assert response.code == 304
        assert response.body == b""

    def test_head_with_matching_etag_is_304_without_body(self):
        first = self._get()
        etag = first.headers["ETag"]

        response = self._get(method="HEAD", headers={"If-None-Match": etag})

        assert response.code == 304
        assert response.body == b""
        assert response.headers["ETag"] == etag

    def test_head_range_returns_partial_headers_without_body(self):
        response = self._get(method="HEAD", headers={"Range": "bytes=0-3"})

        assert response.code == 206
        assert response.body == b""
        assert response.headers["Content-Range"] == f"bytes 0-3/{len(GCODE)}"
        assert response.headers["Content-Length"] == "4"
        assert response.headers["Accept-Ranges"] == "bytes"

    def test_head_of_missing_file_is_404(self):
        self.manager.exists = False

        response = self._get(method="HEAD")

        assert response.code == 404

    def test_nonzero_open_ended_range_is_partial_content(self):
        response = self._get(headers={"Range": "bytes=2-"})

        assert response.code == 206
        assert response.body == GCODE[2:]
        assert response.headers["Content-Range"] == (
            f"bytes 2-{len(GCODE) - 1}/{len(GCODE)}"
        )
        assert response.headers["Content-Length"] == str(len(GCODE) - 2)

    def test_single_byte_range(self):
        response = self._get(headers={"Range": "bytes=0-0"})

        assert response.code == 206
        assert response.body == GCODE[:1]
        assert response.headers["Content-Range"] == f"bytes 0-0/{len(GCODE)}"
        assert response.headers["Content-Length"] == "1"

    def test_invalid_or_unsupported_range_falls_back_to_full_body(self):
        for range_header in ("bytes=abc-def", "items=0-2", "bytes=0-1,3-4"):
            with self.subTest(range_header=range_header):
                response = self._get(headers={"Range": range_header})

                assert response.code == 200
                assert response.body == GCODE
                assert "Content-Range" not in response.headers
                assert response.headers["Content-Length"] == str(len(GCODE))

    def test_unsatisfiable_range_variants_are_416(self):
        for range_header in ("bytes=4-3", "bytes=-0"):
            with self.subTest(range_header=range_header):
                response = self._get(headers={"Range": range_header})

                assert response.code == 416
                assert response.body == b""
                assert response.headers["Content-Range"] == f"bytes */{len(GCODE)}"

    def test_range_request_with_matching_etag_answers_304(self):
        etag = self._get().headers["ETag"]

        response = self._get(headers={"Range": "bytes=0-3", "If-None-Match": etag})

        assert response.code == 304
        assert response.body == b""

    def test_entry_without_date_has_no_etag_and_ignores_if_none_match(self):
        self.manager.entry_date = None

        first = self._get()
        assert first.code == 200
        assert "ETag" not in first.headers

        again = self._get(headers={"If-None-Match": "*"})

        assert again.code == 200
        assert again.body == GCODE

    def test_entry_vanishing_after_existence_check_is_404(self):
        self.manager.hide_entry = True

        response = self._get()

        assert response.code == 404

    def test_empty_file_download_and_unsatisfiable_range(self):
        self.manager._storage.content = b""

        response = self._get()

        assert response.code == 200
        assert response.body == b""
        assert response.headers["Content-Length"] == "0"

        ranged = self._get(headers={"Range": "bytes=0-"})

        assert ranged.code == 416
        assert ranged.headers["Content-Range"] == "bytes */0"


class LargeResponseHandlerEdgeTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.plain = b"0123456789"
        with open(os.path.join(self.tmpdir, "test.txt"), "wb") as handle:
            handle.write(self.plain)
        self.original = b"0123456789" * 100
        with open(os.path.join(self.tmpdir, "pre.txt"), "wb") as handle:
            handle.write(self.original)
        with open(os.path.join(self.tmpdir, "pre.txt.gz"), "wb") as handle:
            self.compressed = gzip.compress(self.original)
            handle.write(self.compressed)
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

    def test_get_and_head_report_validators_and_lengths(self):
        first = self.fetch("/files/test.txt")
        assert first.code == 200
        assert first.body == self.plain
        assert first.headers["Content-Length"] == str(len(self.plain))
        assert first.headers["X-Original-Content-Length"] == str(len(self.plain))
        assert first.headers["Last-Modified"]
        assert first.headers["ETag"].startswith('"')

        head = self.fetch("/files/test.txt", method="HEAD")

        assert head.code == 200
        assert head.body == b""
        assert head.headers["Content-Length"] == str(len(self.plain))
        assert head.headers["ETag"] == first.headers["ETag"]
        assert head.headers["Last-Modified"] == first.headers["Last-Modified"]
        assert head.headers["X-Original-Content-Length"] == str(len(self.plain))

    def test_head_range_returns_partial_headers_without_body(self):
        response = self.fetch(
            "/files/test.txt", method="HEAD", headers={"Range": "bytes=2-4"}
        )

        assert response.code == 206
        assert response.body == b""
        assert response.headers["Content-Range"] == "bytes 2-4/10"
        assert response.headers["Content-Length"] == "3"

    def test_stale_if_none_match_returns_the_file(self):
        response = self.fetch(
            "/files/test.txt", headers={"If-None-Match": '"stale-etag"'}
        )

        assert response.code == 200
        assert response.body == self.plain

    def test_if_modified_since_in_the_past_returns_the_file(self):
        response = self.fetch(
            "/files/test.txt",
            headers={"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"},
        )

        assert response.code == 200
        assert response.body == self.plain

    def test_unsatisfiable_range_is_416(self):
        response = self.fetch("/files/test.txt", headers={"Range": "bytes=10-"})

        assert response.code == 416
        assert response.headers["Content-Range"] == "bytes */10"
        assert response.body == b""

    def test_precompressed_reports_original_content_length(self):
        response = self.fetch(
            "/pre/pre.txt",
            headers={"Accept-Encoding": "gzip"},
            decompress_response=False,
        )

        assert response.code == 200
        assert response.headers["Content-Encoding"] == "gzip"
        assert response.headers["Content-Length"] == str(len(self.compressed))
        assert response.headers["X-Original-Content-Length"] == str(len(self.original))

    def test_precompressed_asset_is_not_used_without_gzip_support(self):
        response = self.fetch(
            "/pre/pre.txt",
            headers={"Accept-Encoding": "identity"},
            decompress_response=False,
        )

        assert response.code == 200
        assert response.body == self.original
        assert response.headers["Content-Type"].startswith("text/plain")
        assert "Content-Encoding" not in response.headers
        assert "X-Consumed-Content-Encoding" not in response.headers

    def test_precompressed_head_has_encoding_and_no_body(self):
        response = self.fetch(
            "/pre/pre.txt", method="HEAD", headers={"Accept-Encoding": "gzip"}
        )

        assert response.code == 200
        assert response.body == b""
        assert response.headers["X-Consumed-Content-Encoding"] == "gzip"
        assert response.headers["Content-Type"].startswith("text/plain")
        assert response.headers["Content-Length"] == str(len(self.compressed))

    def test_precompressed_asset_if_modified_since_returns_304(self):
        first = self.fetch("/pre/pre.txt", headers={"Accept-Encoding": "gzip"})
        assert first.code == 200

        response = self.fetch(
            "/pre/pre.txt",
            headers={
                "Accept-Encoding": "gzip",
                "If-Modified-Since": first.headers["Last-Modified"],
            },
        )

        assert response.code == 304
        assert response.body == b""

    def test_precompressed_missing_falls_back_without_content_encoding(self):
        response = self.fetch("/pre/test.txt", headers={"Accept-Encoding": "gzip"})

        assert response.code == 200
        assert response.body == self.plain
        assert response.headers["Content-Type"].startswith("text/plain")
        assert "Content-Encoding" not in response.headers
        assert "X-Consumed-Content-Encoding" not in response.headers

    def test_precompressed_fallback_etag_returns_304(self):
        first = self.fetch("/pre/test.txt", headers={"Accept-Encoding": "gzip"})
        assert first.code == 200

        response = self.fetch(
            "/pre/test.txt",
            headers={
                "Accept-Encoding": "gzip",
                "If-None-Match": first.headers["ETag"],
            },
        )

        assert response.code == 304
        assert response.body == b""
