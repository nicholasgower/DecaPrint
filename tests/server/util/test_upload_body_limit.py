"""Oversized request bodies are answered with 413 before they reach the app."""

from __future__ import annotations

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, RequestHandler

from octoprint.server.util.tornado import CustomHTTPServer


class _RecordingHandler(RequestHandler):
    def initialize(self, recording):
        self.recording = recording

    def post(self):
        self.recording.append(self.request.body)
        self.write("ok")


class BodyLimitTest(AsyncHTTPTestCase):
    def setUp(self):
        self.recording = []
        super().setUp()

    def get_app(self):
        return Application(
            [(r"/api/files/.*", _RecordingHandler, {"recording": self.recording})]
        )

    def get_http_server(self):
        return CustomHTTPServer(
            self._app,
            max_body_sizes=[("POST", r"/api/files/.*", 16)],
            default_max_body_size=1024,
        )

    def test_request_within_limit_reaches_the_handler(self):
        response = self.fetch("/api/files/local", method="POST", body=b"x" * 16)

        assert response.code == 200
        assert response.body == b"ok"
        assert self.recording == [b"x" * 16]

    def test_oversized_request_is_rejected_with_413(self):
        response = self.fetch("/api/files/local", method="POST", body=b"x" * 32)

        assert response.code == 413
        assert response.body == b""
        assert self.recording == []
