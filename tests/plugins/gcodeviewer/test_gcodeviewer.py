"""Tests for the bundled GCode Viewer plugin.

Rendering and the gcode analysis worker live in JavaScript.  The Python side is
covered here: settings (including the legacy migration), the ``skipuntilcheck``
blueprint endpoint that tells the viewer whether the configured ``skipUntilThis``
marker exists in a file, and the ``statistics`` endpoint that serves layer
statistics for files too large to render.
"""

import flask
import pytest
from werkzeug.exceptions import BadRequest, NotFound

import octoprint.plugins.gcodeviewer as plugin_module
from octoprint.plugins.gcodeviewer import GcodeviewerPlugin


class FakeSettings:
    def __init__(self, data=None, global_data=None):
        self.data = {"skipUntilThis": None}
        self.data.update(data or {})
        self.global_data = global_data or {}
        self.calls = []
        self.removed = []

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def set_int(self, path, value):
        self.calls.append(("set_int", path, value))

    def global_get(self, path, defaults=None):
        value = self.global_data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return defaults
        return value

    def global_remove(self, path):
        self.removed.append(path)


class FakeCapabilities:
    def __init__(self, path_on_disk=True):
        self.path_on_disk = path_on_disk


class FakeFileManager:
    def __init__(self, files=None, path_on_disk=True, storages=("local",)):
        self.files = files or {}
        self.registered_storages = list(storages)
        self._path_on_disk = path_on_disk

    def capabilities(self, origin):
        return FakeCapabilities(self._path_on_disk)

    def path_on_disk(self, origin, filename):
        return self.files[filename]


def unwrap(method):
    """Remove the permission/first-run decorators, keeping the endpoint body."""
    while hasattr(method, "__wrapped__"):
        method = method.__wrapped__
    return method


@pytest.fixture
def plugin():
    instance = GcodeviewerPlugin()
    instance._settings = FakeSettings()
    instance._logger = __import__("logging").getLogger("tests.gcodeviewer")
    return instance


@pytest.fixture
def app():
    return flask.Flask(__name__)


def call_endpoint(plugin, app, origin, filename):
    fn = unwrap(plugin.check_skip_until_presence)
    with app.test_request_context(f"/{origin}/{filename}"):
        response = fn(plugin, origin, filename)
    return response.get_json()


# ~~ settings and plugin contracts


def test_settings_defaults(plugin):
    defaults = plugin.get_settings_defaults()

    assert defaults["mobileSizeThreshold"] == 2 * 1024 * 1024
    assert defaults["sizeThreshold"] == 20 * 1024 * 1024
    assert defaults["skipUntilThis"] is None
    assert defaults["compressionSizeThreshold"] == 200 * 1024 * 1024
    assert plugin.get_settings_version() == 1


def test_settings_migration_from_legacy_gcodeviewer(plugin):
    plugin._settings.global_data["gcodeViewer"] = {
        "mobileSizeThreshold": 1024,
        "sizeThreshold": 2048,
    }

    plugin.on_settings_migrate(1, None)

    assert ("set_int", ["mobileSizeThreshold"], 1024) in plugin._settings.calls
    assert ("set_int", ["sizeThreshold"], 2048) in plugin._settings.calls
    assert ["gcodeViewer"] in plugin._settings.removed


def test_settings_migration_without_legacy_settings(plugin):
    plugin.on_settings_migrate(1, None)

    assert plugin._settings.calls == []
    assert plugin._settings.removed == []


def test_assets_and_templates(plugin):
    assets = plugin.get_assets()
    assert "js/viewer/reader.js" in assets["js"]
    assert "js/viewer/renderer.js" in assets["js"]
    assert "js/lib/pako.js" in assets["js"]

    templates = plugin.get_template_configs()
    assert {config["type"] for config in templates} == {"tab", "settings", "generic"}


def test_blueprint_is_csrf_protected(plugin):
    assert plugin.is_blueprint_csrf_protected() is True


def test_plugin_metadata():
    assert plugin_module.__plugin_license__ == "AGPLv3"
    assert plugin_module.__plugin_pythoncompat__ == ">=3.10,<4"
    assert plugin_module.__plugin_implementation__ is not None


# ~~ skipuntilcheck endpoint


def test_unknown_origin_returns_404(plugin, app, tmp_path):
    plugin._file_manager = FakeFileManager(storages=("local",))

    with pytest.raises(NotFound):
        call_endpoint(plugin, app, "other", "file.gcode")


def test_storage_without_path_on_disk_returns_404(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(
        files={"file.gcode": str(path)}, path_on_disk=False
    )

    with pytest.raises(NotFound):
        call_endpoint(plugin, app, "local", "file.gcode")


def test_missing_file_returns_404(plugin, app, tmp_path):
    plugin._file_manager = FakeFileManager(
        files={"file.gcode": str(tmp_path / "does-not-exist.gcode")}
    )

    with pytest.raises(NotFound):
        call_endpoint(plugin, app, "local", "file.gcode")


def test_without_skip_marker_reports_absent(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\nG1 X10\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    plugin._settings.data["skipUntilThis"] = None

    assert call_endpoint(plugin, app, "local", "file.gcode") == {"present": False}


def test_skip_marker_found_in_file(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\n; start printing\nG1 X10\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    plugin._settings.data["skipUntilThis"] = "start printing"

    assert call_endpoint(plugin, app, "local", "file.gcode") == {"present": True}


def test_skip_marker_missing_from_file(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\nG1 X10\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    plugin._settings.data["skipUntilThis"] = "start printing"

    assert call_endpoint(plugin, app, "local", "file.gcode") == {"present": False}


# ~~ statistics endpoint


def call_statistics(plugin, app, query_string=""):
    fn = unwrap(plugin.get_statistics)
    with app.test_request_context(f"/statistics?{query_string}"):
        return fn(plugin)


def test_statistics_requires_origin_and_path(plugin, app):
    plugin._file_manager = FakeFileManager()

    for query_string in ("", "origin=local", "path=file.gcode"):
        with pytest.raises(BadRequest):
            call_statistics(plugin, app, query_string)


def test_statistics_unknown_origin_returns_404(plugin, app):
    plugin._file_manager = FakeFileManager(storages=("local",))

    with pytest.raises(NotFound):
        call_statistics(plugin, app, "origin=other&path=file.gcode")


def test_statistics_storage_without_path_on_disk_returns_404(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(
        files={"file.gcode": str(path)}, path_on_disk=False
    )

    with pytest.raises(NotFound):
        call_statistics(plugin, app, "origin=local&path=file.gcode")


def test_statistics_missing_file_returns_404(plugin, app, tmp_path):
    plugin._file_manager = FakeFileManager(
        files={"file.gcode": str(tmp_path / "does-not-exist.gcode")}
    )

    with pytest.raises(NotFound):
        call_statistics(plugin, app, "origin=local&path=file.gcode")


def test_statistics_pending_returns_202(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    plugin._get_statistics_entry = lambda key, target: {"status": "pending"}

    response, status = call_statistics(plugin, app, "origin=local&path=file.gcode")

    assert status == 202
    assert response.get_json() == {"pending": True}


def test_statistics_error_returns_500(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G28\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    plugin._get_statistics_entry = lambda key, target: {
        "status": "error",
        "error": "boom",
    }

    response, status = call_statistics(plugin, app, "origin=local&path=file.gcode")

    assert status == 500
    assert response.get_json() == {"pending": False, "error": "boom"}


def test_statistics_ready_answers_with_the_statistics(plugin, app, tmp_path):
    path = tmp_path / "file.gcode"
    path.write_text("G1 X10 Y10 E1\n", encoding="utf-8")
    plugin._file_manager = FakeFileManager(files={"file.gcode": str(path)})
    asked = {}

    def entry(key, target):
        asked["key"] = key
        asked["path"] = target
        return {"status": "ready", "data": {"layerCount": 1}}

    plugin._get_statistics_entry = entry

    response = call_statistics(plugin, app, "origin=local&path=file.gcode")

    stat = path.stat()
    assert asked["key"] == ("local", "file.gcode", stat.st_mtime_ns, stat.st_size)
    assert asked["path"] == str(path)
    assert response.get_json() == {
        "layerCount": 1,
        "pending": False,
        "size": stat.st_size,
    }
