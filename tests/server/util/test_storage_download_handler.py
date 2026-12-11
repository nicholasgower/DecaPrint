"""Raw handler tests for ``StorageFileDownloadHandler``.

``/downloads/files/<storage>/<path>`` is served by a plain Tornado request
handler, not by a static file handler: it streams the storage's file object.
It emits a weak ``ETag`` derived from the entry's modification time and size,
answers ``If-None-Match`` with a 304, and honours byte ranges with a 206. It
has no ``Last-Modified`` and does not honour ``If-Modified-Since``.

``/downloads/timelapse`` uses :class:`LargeResponseHandler` instead and does
support ranges, ETags and 304s; that behaviour is covered in
``test_tornado_handlers.py``.
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest import mock

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, HTTPError

from octoprint.server.util.tornado import StorageFileDownloadHandler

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
    def __init__(self, content=GCODE):
        self.registered_storages = {"local"}
        self._storage = _Storage(content)
        self.exists = True

    def file_exists(self, storage, path):
        return self.exists

    def capabilities(self, storage):
        return self._storage

    def read_file(self, storage, path):
        return self._storage.open()

    def get_storage_entry(self, storage, path):
        if not self.exists:
            return None
        return SimpleNamespace(
            name=path.rsplit("/", 1)[-1], size=len(GCODE), date=1_700_000_000
        )


class DownloadHandlerTest(AsyncHTTPTestCase):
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

    def test_get_streams_the_file(self):
        response = self._get()

        assert response.code == 200
        assert response.body == GCODE
        assert response.headers["Content-Length"] == str(len(GCODE))
        assert response.headers["X-Original-Content-Length"] == str(len(GCODE))
        assert response.headers["Content-Type"] == "text/plain"
        assert "attachment" in response.headers["Content-Disposition"]
        self.validator.assert_called_once()

    def test_get_sets_a_weak_etag(self):
        response = self._get()

        assert response.headers["ETag"].startswith('W/"local:cube.gcode:')
        assert "Last-Modified" not in response.headers
        assert response.headers["Cache-Control"] == "max-age=0, must-revalidate, private"

    def test_matching_etag_answers_304_without_body(self):
        first = self._get()

        again = self._get(headers={"If-None-Match": first.headers["ETag"]})

        assert again.code == 304
        assert again.body == b""

    def test_star_answers_304(self):
        response = self._get(headers={"If-None-Match": "*"})

        assert response.code == 304

    def test_stale_etag_answers_200(self):
        response = self._get(headers={"If-None-Match": 'W/"something-else"'})

        assert response.code == 200
        assert response.body == GCODE

    def test_if_modified_since_does_not_answer_304(self):
        since = format_datetime(datetime.now(timezone.utc) + timedelta(days=1))

        response = self._get(headers={"If-Modified-Since": since})

        assert response.code == 200
        assert response.body == GCODE

    def test_range_returns_partial_content(self):
        response = self._get(headers={"Range": "bytes=0-3"})

        assert response.code == 206
        assert response.body == GCODE[:4]
        assert response.headers["Content-Range"] == f"bytes 0-3/{len(GCODE)}"
        assert response.headers["Content-Length"] == "4"

    def test_open_ended_range_returns_the_full_body(self):
        response = self._get(headers={"Range": "bytes=0-"})

        assert response.code == 200
        assert response.body == GCODE
        assert "Content-Range" not in response.headers

    def test_suffix_range_returns_the_tail(self):
        response = self._get(headers={"Range": "bytes=-4"})

        assert response.code == 206
        assert response.body == GCODE[-4:]
        assert response.headers["Content-Range"] == (
            f"bytes {len(GCODE) - 4}-{len(GCODE) - 1}/{len(GCODE)}"
        )

    def test_range_longer_than_the_file_returns_the_whole_file(self):
        response = self._get(headers={"Range": "bytes=0-999"})

        assert response.code == 200
        assert response.body == GCODE
        assert response.headers["Content-Length"] == str(len(GCODE))

    def test_suffix_range_longer_than_the_file_returns_the_whole_file(self):
        response = self._get(headers={"Range": "bytes=-999"})

        assert response.code == 200
        assert response.body == GCODE

    def test_unsatisfiable_range_is_416(self):
        response = self._get(headers={"Range": "bytes=999-"})

        assert response.code == 416
        assert response.body == b""
        assert response.headers["Content-Range"] == f"bytes */{len(GCODE)}"

    def test_head_has_headers_but_no_body(self):
        response = self._get(method="HEAD")

        assert response.code == 200
        assert response.body == b""
        assert response.headers["Content-Length"] == str(len(GCODE))

    def test_unknown_storage_is_404(self):
        response = self._get("/downloads/files/printer/cube.gcode")

        assert response.code == 404

    def test_vanished_file_is_404(self):
        self.manager.exists = False

        response = self._get()

        assert response.code == 404

    def test_unknown_file_type_is_404(self):
        with mock.patch("octoprint.filemanager.valid_file_type", return_value=False):
            response = self._get()

        assert response.code == 404

    def test_capability_without_read_is_404(self):
        self.manager.capabilities = lambda storage: SimpleNamespace(read_file=False)

        response = self._get()

        assert response.code == 404

    def test_access_validation_refusal_is_reported(self):
        self.validator.side_effect = HTTPError(403)

        response = self._get()

        assert response.code == 403

    def test_vanished_between_check_and_read_is_a_server_error(self):
        """The handler checks existence and then opens the file; a file that is
        removed in between is not turned into a 404."""

        def read_file(storage, path):
            raise FileNotFoundError("gone")

        self.manager.read_file = read_file

        response = self._get()

        assert response.code == 500
