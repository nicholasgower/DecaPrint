"""
Unit tests for the permissions of the job resume API endpoints.
"""

import unittest
from unittest import mock

from flask import Flask, g

import octoprint.filemanager.util  # noqa: F401  (import order workaround)
from octoprint.server.api import job as job_api
from octoprint.vendor.flask_principal import Identity, RoleNeed


def _make_client(roles, endpoint, view_func, methods):
    app = Flask(__name__)
    app.config["TESTING"] = True

    @app.before_request
    def _set_identity():
        identity = Identity("test")
        for role in roles:
            identity.provides.add(RoleNeed(role))
        g.identity = identity

    app.add_url_rule(
        "/api/job/resume",
        endpoint=endpoint,
        view_func=view_func,
        methods=methods,
    )
    return app.test_client()


class JobResumePermissionsTest(unittest.TestCase):
    def setUp(self):
        self.printer = mock.MagicMock()
        self.printer.is_operational.return_value = True
        self.printer.get_resume_info.return_value = {
            "available": False,
            "blockers": [],
            "warnings": [],
            "preamble": [],
        }
        self.printer.resume_print_from_line.return_value = {
            "line": 10,
            "pos": 100,
            "preamble": ["G28"],
        }

        self.current_user = mock.MagicMock()
        self.current_user.get_name.return_value = "test"

        self.settings = mock.MagicMock()
        self.settings.return_value.getBoolean.return_value = False

        self.patches = [
            mock.patch.object(job_api, "printer", self.printer),
            mock.patch.object(job_api, "current_user", self.current_user),
            mock.patch("octoprint.server.util.flask.settings", self.settings),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_post_requires_control(self):
        client = _make_client(
            ["print"], "job_resume_start", job_api.jobResumeStart, ["POST"]
        )

        response = client.post(
            "/api/job/resume", json={"command": "start", "confirm": True}
        )

        self.assertEqual(403, response.status_code)
        self.printer.resume_print_from_line.assert_not_called()

    def test_post_allows_print_and_control(self):
        client = _make_client(
            ["print", "control"],
            "job_resume_start",
            job_api.jobResumeStart,
            ["POST"],
        )

        response = client.post(
            "/api/job/resume", json={"command": "start", "confirm": True}
        )

        self.assertEqual(200, response.status_code)
        self.printer.resume_print_from_line.assert_called_once()

    def test_get_requires_status(self):
        client = _make_client(
            ["print", "control"], "job_resume_info", job_api.jobResumeInfo, ["GET"]
        )

        response = client.get("/api/job/resume")

        self.assertEqual(403, response.status_code)

    def test_get_allows_status(self):
        client = _make_client(
            ["status"], "job_resume_info", job_api.jobResumeInfo, ["GET"]
        )

        response = client.get("/api/job/resume")

        self.assertEqual(200, response.status_code)
        self.printer.get_resume_info.assert_called_once_with(line=None)
