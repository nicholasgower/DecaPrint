"""Edge cases for ``/api/files`` that the main module does not cover.

The upload is delivered the way the Tornado upload handler delivers it: the
bytes go to a temporary file and ``file.name`` / ``file.path`` point at it (see
``tests/_fakes/app.py``). Events are observed through the real event manager
the application fixture exposes; its dispatcher thread is started explicitly
because the fixture never fires ``STARTUP``.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from octoprint.events import Events

GCODE = b"G28\nM104 S200\nM84\n"
GCODE_2 = b"G28\nM104 S210\nM84\n"


def _names(api_client, path="/api/files"):
    response = api_client.get(path)
    assert response.status_code == 200
    return {entry["name"] for entry in response.get_json()["files"]}


class _EventCollector:
    """Subscribes to the real event manager and waits for specific events.

    The event manager dispatches on its own worker thread, so assertions block
    on a condition that the listener signals instead of sleeping. ``time`` is
    only used for the deadline.
    """

    def __init__(self, manager):
        self.manager = manager
        self.events = []
        self._condition = threading.Condition()

    def subscribe(self, *names):
        for name in names:
            self.manager.subscribe(name, self)

    def unsubscribe(self, *names):
        for name in names:
            self.manager.unsubscribe(name, self)

    def __call__(self, event, payload):
        with self._condition:
            self.events.append((event, payload))
            self._condition.notify_all()

    def wait_for(self, name, timeout=5):
        deadline = time.monotonic() + timeout
        with self._condition:
            while not any(event == name for event, _ in self.events):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    seen = [event for event, _ in self.events]
                    raise AssertionError(
                        f"event {name!r} not fired within {timeout}s, saw {seen!r}"
                    )
                self._condition.wait(remaining)
            return [payload for event, payload in self.events if event == name][-1]


@pytest.fixture
def file_events(api_client):
    """An event collector on the fixture's real, started event manager."""
    manager = api_client.application.event_manager
    previous_signaled = manager._startup_signaled
    manager._startup_signaled = True

    collector = _EventCollector(manager)
    names = (Events.UPLOAD, Events.FILE_ADDED, Events.FILE_REMOVED, Events.FILE_MOVED)
    collector.subscribe(*names)
    try:
        yield collector
    finally:
        collector.unsubscribe(*names)
        manager._startup_signaled = previous_signaled


def _uploads(api_client):
    return Path(api_client.application.settings.getBaseFolder("uploads"))


# ~~ uploads


def test_upload_sanitizes_the_name(api_client):
    response = api_client.upload("my:file?.gcode", GCODE)

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["files"]["local"]["name"] == "myfile.gcode"
    assert payload["files"]["local"]["path"] == "myfile.gcode"
    assert (_uploads(api_client) / "myfile.gcode").read_bytes() == GCODE


def test_upload_keeps_a_unicode_name(api_client):
    response = api_client.upload("naïve.gcode", GCODE)

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["files"]["local"]["name"] == "naïve.gcode"
    assert (_uploads(api_client) / "naïve.gcode").read_bytes() == GCODE
    assert "na%C3%AFve.gcode" in payload["files"]["local"]["refs"]["download"]


def test_upload_name_with_path_separator_targets_a_subfolder(api_client):
    response = api_client.upload("nested/cube.gcode", GCODE)

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["files"]["local"]["path"] == "nested/cube.gcode"
    assert (_uploads(api_client) / "nested" / "cube.gcode").read_bytes() == GCODE


def test_upload_duplicate_name_overwrites(api_client):
    first = api_client.upload("cube.gcode", GCODE)
    assert first.status_code == 201

    second = api_client.upload("cube.gcode", GCODE_2)

    assert second.status_code == 201
    assert second.get_json()["files"]["local"]["name"] == "cube.gcode"
    assert _names(api_client) == {"cube.gcode"}
    assert (_uploads(api_client) / "cube.gcode").read_bytes() == GCODE_2


def test_upload_of_unknown_file_type_is_rejected(api_client):
    response = api_client.upload("notes.txt", b"not a model\n")

    assert response.status_code == 415
    assert "invalid type" in response.get_json()["error"]
    assert not (_uploads(api_client) / "notes.txt").exists()


# ~~ select and print right after upload


def test_upload_with_select_selects_the_file(api_client, connected):
    response = api_client.upload("cube.gcode", GCODE, select="true")

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["effectiveSelect"] is True
    assert payload["effectivePrint"] is False
    assert api_client.application.printer.get_current_job()["file"]["path"] == (
        "cube.gcode"
    )


def test_upload_with_print_starts_the_job(api_client, connected):
    response = api_client.upload("cube.gcode", GCODE, print="true")

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["effectivePrint"] is True
    assert payload["effectiveSelect"] is False
    job = api_client.application.printer.get_current_job()
    assert job["file"]["path"] == "cube.gcode"
    assert connected.started == 1
    assert api_client.application.printer.is_printing()


def test_upload_with_select_without_a_connection_is_not_selected(api_client):
    response = api_client.upload("cube.gcode", GCODE, select="true")

    assert response.status_code == 201
    assert response.get_json()["effectiveSelect"] is False
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


# ~~ folder deletion while a job references the folder


def test_delete_folder_of_selected_file_deselects_and_deletes(api_client, connected):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201
    selected = api_client.post_json(
        "/api/files/local/prints/cube.gcode", {"command": "select"}
    )
    assert selected.status_code == 204
    assert api_client.application.printer.get_current_job()["file"]["path"] == (
        "prints/cube.gcode"
    )

    response = api_client.delete("/api/files/local/prints")

    assert response.status_code == 204
    assert _names(api_client) == set()
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


def test_delete_folder_of_printing_file_is_refused(api_client, connected):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    upload = api_client.upload("cube.gcode", GCODE, path="prints", print="true")
    assert upload.status_code == 201
    assert api_client.application.printer.is_printing()

    response = api_client.delete("/api/files/local/prints")

    assert response.status_code == 409
    assert "currently in use" in response.get_json()["error"]
    assert _names(api_client) == {"prints"}

    # once the job no longer uses the folder, the delete is allowed
    api_client.application.printer.cancel_print()
    assert api_client.delete("/api/files/local/prints").status_code == 204
    assert _names(api_client) == set()


# ~~ free space


def test_free_space_reporting_is_sane(api_client, v2):
    payload = api_client.get("/api/files", headers=v2).get_json()

    usage = payload["local"]["usage"]
    assert usage["total"] > 0
    assert usage["free"] > 0
    assert usage["free"] <= usage["total"]

    legacy = api_client.get("/api/files").get_json()
    assert legacy["total"] > 0
    assert 0 < legacy["free"] <= legacy["total"]


# ~~ events


def test_upload_fires_file_added_and_upload(api_client, file_events):
    response = api_client.upload("cube.gcode", GCODE)
    assert response.status_code == 201

    added = file_events.wait_for(Events.FILE_ADDED)
    assert added == {
        "storage": "local",
        "path": "cube.gcode",
        "name": "cube.gcode",
        "type": ["machinecode", "gcode"],
        "operation": "add",
    }

    uploaded = file_events.wait_for(Events.UPLOAD)
    assert uploaded["name"] == "cube.gcode"
    assert uploaded["path"] == "cube.gcode"
    assert uploaded["target"] == "local"
    assert uploaded["select"] is False
    assert uploaded["print"] is False
    assert uploaded["effective_select"] is False
    assert uploaded["effective_print"] is False


def test_delete_fires_file_removed(api_client, file_events):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = api_client.delete("/api/files/local/cube.gcode")
    assert response.status_code == 204

    removed = file_events.wait_for(Events.FILE_REMOVED)
    assert removed == {
        "storage": "local",
        "path": "cube.gcode",
        "name": "cube.gcode",
        "type": ["machinecode", "gcode"],
        "operation": "remove",
    }


def test_move_fires_file_moved(api_client, file_events):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "move", "destination": "moved.gcode"},
    )
    assert response.status_code == 201

    moved = file_events.wait_for(Events.FILE_MOVED)
    assert moved == {
        "source_storage": "local",
        "source_path": "cube.gcode",
        "source_name": "cube.gcode",
        "source_type": ["machinecode", "gcode"],
        "destination_storage": "local",
        "destination_path": "moved.gcode",
        "destination_name": "moved.gcode",
        "destination_type": ["machinecode", "gcode"],
        "storage": "local",
    }
