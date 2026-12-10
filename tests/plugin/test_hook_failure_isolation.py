"""One failing plugin must not take a hook family, or the server, down.

Every test loads real plugin modules from a temporary plugin folder through a real
:class:`~octoprint.plugin.core.PluginManager` and then drives the same code path the
server uses: ``call_plugin`` for startup/shutdown, the settings API, the template and
asset collectors in :mod:`octoprint.server.views`, the event bus, and the API blueprint
handler installation.
"""

import logging
import threading
import types

import flask
import jinja2
import pytest

import octoprint.plugin
import octoprint.server.views as views
from octoprint.events import EventManager, Events
from octoprint.plugin.core import PluginManager
from octoprint.server import Server
from octoprint.server.api import settings as settings_api

PYTHONCOMPAT = ">=3.11,<4"


@pytest.fixture
def plugin_folder(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    return folder


def write_plugin(folder, module, body):
    """Write a plugin module with the metadata the manager requires."""
    (folder / f"{module}.py").write_text(
        "import octoprint.plugin\n\n"
        f"__plugin_name__ = {module!r}\n"
        '__plugin_version__ = "1.0.0"\n'
        f'__plugin_pythoncompat__ = "{PYTHONCOMPAT}"\n\n' + body.lstrip("\n"),
        encoding="utf-8",
    )


def load_manager(folder, monkeypatch):
    manager = PluginManager([str(folder)], [octoprint.plugin.OctoPrintPlugin], [])
    manager.reload_plugins()
    monkeypatch.setattr(octoprint.plugin, "_instance", manager)
    return manager


@pytest.fixture
def app_context(monkeypatch):
    from flask_babel import Babel

    app = flask.Flask(__name__)
    Babel(app)
    # Server._setup_jinja_environment installs a prefix loader on the app's
    # environment, and the template collector's early-bail check reads it. Give
    # the process-wide app the same shape so this runs without a full server.
    monkeypatch.setattr(
        views.app.jinja_env,
        "prefix_loader",
        jinja2.PrefixLoader({}),
        raising=False,
    )
    with app.app_context():
        flask.g.locale = "en"
        yield app


# ~~ startup / shutdown


STARTUP_PLUGIN = """
class Plugin(octoprint.plugin.StartupPlugin, octoprint.plugin.ShutdownPlugin):
    def __init__(self):
        self.calls = []

    def on_startup(self, host, port):
        self.calls.append(("startup", host, port))

    def on_shutdown(self):
        self.calls.append(("shutdown",))


__plugin_implementation__ = Plugin()
__plugin_hooks__ = {}
"""


def test_startup_hook_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_startup",
        STARTUP_PLUGIN.replace(
            'self.calls.append(("startup", host, port))',
            'raise RuntimeError("startup exploded")',
        ),
    )
    write_plugin(plugin_folder, "b_good_startup", STARTUP_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)

    with caplog.at_level(logging.ERROR):
        octoprint.plugin.call_plugin(
            [octoprint.plugin.StartupPlugin],
            "on_startup",
            args=("127.0.0.1", 5000),
            manager=manager,
        )

    assert manager.get_plugin_info("b_good_startup").implementation.calls == [
        ("startup", "127.0.0.1", 5000)
    ]
    assert "Error while calling plugin a_bad_startup" in caplog.text


def test_shutdown_hook_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_shutdown",
        STARTUP_PLUGIN.replace(
            'self.calls.append(("shutdown",))',
            'raise RuntimeError("shutdown exploded")',
        ),
    )
    write_plugin(plugin_folder, "b_good_shutdown", STARTUP_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)

    with caplog.at_level(logging.ERROR):
        octoprint.plugin.call_plugin(
            [octoprint.plugin.ShutdownPlugin], "on_shutdown", manager=manager
        )

    assert manager.get_plugin_info("b_good_shutdown").implementation.calls == [
        ("shutdown",)
    ]
    assert "Error while calling plugin a_bad_shutdown" in caplog.text


# ~~ settings


SETTINGS_PLUGIN = """
class Plugin(octoprint.plugin.SettingsPlugin):
    def __init__(self):
        self.saved = []

    def on_settings_load(self):
        return {"answer": 42}

    def on_settings_save(self, data):
        self.saved.append(data)


__plugin_implementation__ = Plugin()
__plugin_hooks__ = {}
"""


def test_settings_load_isolates_failing_plugin(
    plugin_folder, monkeypatch, app_context, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_settings",
        SETTINGS_PLUGIN.replace('return {"answer": 42}', 'raise RuntimeError("load")'),
    )
    write_plugin(plugin_folder, "b_good_settings", SETTINGS_PLUGIN)
    load_manager(plugin_folder, monkeypatch)

    with caplog.at_level(logging.ERROR):
        data = settings_api._get_plugin_settings()

    assert data == {"b_good_settings": {"answer": 42}}
    assert "Could not load settings for plugin" in caplog.text


def test_settings_save_isolates_failing_plugin(
    plugin_folder, monkeypatch, app_context, settings_manager, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_settings",
        SETTINGS_PLUGIN.replace("self.saved.append(data)", 'raise RuntimeError("save")'),
    )
    write_plugin(plugin_folder, "b_good_settings", SETTINGS_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(settings_api, "settings", lambda: settings_manager)
    # Keep the settings-saved event off the process-wide event bus.
    monkeypatch.setattr(
        "octoprint.events.eventManager",
        lambda: types.SimpleNamespace(fire=lambda *a, **k: None),
    )

    with caplog.at_level(logging.ERROR):
        result = settings_api._saveSettings(
            {"plugins": {"a_bad_settings": {"x": 1}, "b_good_settings": {"x": 2}}}
        )

    assert result is None
    assert manager.get_plugin_info("b_good_settings").implementation.saved == [{"x": 2}]
    assert "Could not save settings for plugin" in caplog.text


# ~~ assets


def test_asset_hook_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_asset",
        """
def get_assets():
    raise RuntimeError("asset exploded")


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.theming.login": get_assets}
""",
    )
    write_plugin(
        plugin_folder,
        "b_good_asset",
        """
def get_assets():
    return ["good.css"]


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.theming.login": get_assets}
""",
    )
    write_plugin(
        plugin_folder,
        "c_invalid_asset",
        """
def get_assets():
    return "not-a-list"


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.theming.login": get_assets}
""",
    )
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(views, "pluginManager", manager)

    with caplog.at_level(logging.ERROR):
        assets = views._add_additional_assets("octoprint.theming.login")

    assert assets == ["good.css"]
    assert "Error fetching theming CSS" in caplog.text


# ~~ templates


TEMPLATE_PLUGIN = """
class Plugin(octoprint.plugin.TemplatePlugin):
    def get_template_configs(self):
        return [{"type": "navbar", "template": "plugin_navbar.jinja2"}]


__plugin_implementation__ = Plugin()
__plugin_hooks__ = {}
"""


def test_template_plugin_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, app_context, settings_manager, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_template",
        TEMPLATE_PLUGIN.replace(
            'return [{"type": "navbar", "template": "plugin_navbar.jinja2"}]',
            'raise RuntimeError("template exploded")',
        ),
    )
    write_plugin(plugin_folder, "b_good_template", TEMPLATE_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(views, "pluginManager", manager)
    monkeypatch.setattr(views, "settings", lambda: settings_manager)

    with caplog.at_level(logging.ERROR):
        templates, plugin_names, _ = views.fetch_template_data(refresh=True)

    assert "b_good_template" in plugin_names
    navbar_keys = list(templates["navbar"]["entries"])
    assert "plugin_b_good_template" in navbar_keys
    assert "plugin_a_bad_template" not in navbar_keys
    assert "Error while retrieving template data for plugin a_bad_template" in caplog.text


def test_template_config_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, app_context, settings_manager, caplog
):
    """A plugin whose configs blow up while they are processed is skipped.

    ``get_template_configs`` succeeds here, so the failure happens inside the
    config processing itself and must not leave the per-plugin collection
    unbound for the rest of the render.
    """

    write_plugin(plugin_folder, "a_bad_configs", TEMPLATE_PLUGIN)
    write_plugin(plugin_folder, "b_good_configs", TEMPLATE_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(views, "pluginManager", manager)
    monkeypatch.setattr(views, "settings", lambda: settings_manager)

    process = views._process_template_configs

    def exploding_process(name, implementation, configs, rules):
        if name == "a_bad_configs":
            raise RuntimeError("configs exploded")
        return process(name, implementation, configs, rules)

    monkeypatch.setattr(views, "_process_template_configs", exploding_process)

    with caplog.at_level(logging.ERROR):
        templates, _, _ = views.fetch_template_data(refresh=True)

    navbar_keys = list(templates["navbar"]["entries"])
    assert "plugin_b_good_configs" in navbar_keys
    assert "plugin_a_bad_configs" not in navbar_keys
    assert "Error while processing template configs for plugin a_bad_configs" in (
        caplog.text
    )


def test_template_type_hook_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, app_context, settings_manager, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_templatetypes",
        """
def get_types(template_sorting, template_rules):
    raise RuntimeError("types exploded")


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.ui.web.templatetypes": get_types}
""",
    )
    write_plugin(
        plugin_folder,
        "b_good_templatetypes",
        """
def get_types(template_sorting, template_rules):
    return [("customtype", {"add": "append", "key": "name"}, {})]


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.ui.web.templatetypes": get_types}
""",
    )
    write_plugin(plugin_folder, "c_template", TEMPLATE_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(views, "pluginManager", manager)
    monkeypatch.setattr(views, "settings", lambda: settings_manager)

    with caplog.at_level(logging.ERROR):
        templates, _, _ = views.fetch_template_data(refresh=True)

    assert "plugin_b_good_templatetypes_customtype" in templates
    assert "Error while retrieving custom template type definitions" in caplog.text


def test_template_types_without_template_plugins_does_not_crash(
    plugin_folder, monkeypatch, app_context, settings_manager
):
    write_plugin(
        plugin_folder,
        "a_templatetypes",
        """
def get_types(template_sorting, template_rules):
    return [("customtype", {"add": "append", "key": "name"}, {})]


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.ui.web.templatetypes": get_types}
""",
    )
    manager = load_manager(plugin_folder, monkeypatch)
    monkeypatch.setattr(views, "pluginManager", manager)
    monkeypatch.setattr(views, "settings", lambda: settings_manager)

    templates, _, _ = views.fetch_template_data(refresh=True)

    assert "plugin_a_templatetypes_customtype" in templates


# ~~ events


EVENT_PLUGIN = """
class Plugin(octoprint.plugin.EventHandlerPlugin):
    def __init__(self):
        self.calls = []

    def on_event(self, event, payload):
        self.calls.append((event, payload))


__plugin_implementation__ = Plugin()
__plugin_hooks__ = {}
"""


def test_event_handler_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_event",
        EVENT_PLUGIN.replace(
            "self.calls.append((event, payload))",
            'raise RuntimeError("event exploded")',
        ),
    )
    write_plugin(plugin_folder, "b_good_event", EVENT_PLUGIN)
    manager = load_manager(plugin_folder, monkeypatch)

    instance = EventManager()
    sentinel = threading.Event()

    try:
        instance.subscribe("sentinel", lambda event, payload: sentinel.set())

        with caplog.at_level(logging.ERROR):
            instance.fire(Events.STARTUP)
            instance.fire("test_event", {"n": 1})
            # The sentinel listener runs after the previous event's plugin handlers.
            instance.fire("sentinel")
            assert sentinel.wait(2), "timed out waiting for the event bus"
    finally:
        instance.fire(Events.SHUTDOWN)
        instance.join(2)

    assert ("test_event", {"n": 1}) in manager.get_plugin_info(
        "b_good_event"
    ).implementation.calls
    assert "Error while calling plugin a_bad_event" in caplog.text


# ~~ API hooks


def test_api_before_request_hook_failure_does_not_stop_other_plugins(
    plugin_folder, monkeypatch, caplog
):
    write_plugin(
        plugin_folder,
        "a_bad_api",
        """
def before_request(plugin=None, **kwargs):
    raise RuntimeError("api exploded")


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.server.api.before_request": before_request}
""",
    )
    write_plugin(
        plugin_folder,
        "b_good_api",
        """
def handler():
    return "good"


def before_request(plugin=None, **kwargs):
    return [handler]


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.server.api.before_request": before_request}
""",
    )
    write_plugin(
        plugin_folder,
        "c_invalid_api",
        """
def before_request(plugin=None, **kwargs):
    return "not-a-list"


class Implementation(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {"octoprint.server.api.before_request": before_request}
""",
    )
    load_manager(plugin_folder, monkeypatch)
    server = types.SimpleNamespace(_logger=logging.getLogger("test.server"))
    blueprint = flask.Blueprint("api", __name__)

    with caplog.at_level(logging.ERROR):
        Server._add_plugin_request_handlers_to_blueprints(server, blueprint)

    registered = blueprint.before_request_funcs.get(None, [])
    assert [handler.__name__ for handler in registered] == ["handler"]
    assert "Error processing before_request hooks" in caplog.text
