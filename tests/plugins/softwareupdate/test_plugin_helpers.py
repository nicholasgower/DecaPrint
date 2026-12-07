import copy

from octoprint.plugins.softwareupdate import SoftwareUpdatePlugin


class FakeSettings:
    def __init__(self, data):
        self.data = copy.deepcopy(data)
        self.saved = False

    def get(self, path, incl_defaults=True):
        value = self.data
        for key in path:
            if not isinstance(value, dict) or key not in value:
                return None
            value = value[key]
        return copy.deepcopy(value)

    def set(self, path, value, force=False):
        parent = self.data
        for key in path[:-1]:
            parent = parent.setdefault(key, {})
        parent[path[-1]] = copy.deepcopy(value)

    def remove(self, path):
        parent = self.data
        for key in path[:-1]:
            if not isinstance(parent, dict) or key not in parent:
                return
            parent = parent[key]
        if isinstance(parent, dict):
            parent.pop(path[-1], None)

    def save(self):
        self.saved = True


def _plugin(settings):
    plugin = SoftwareUpdatePlugin()
    plugin._settings = settings
    plugin._refresh_configured_checks = False
    return plugin


def test_reconcile_source_after_switch_back():
    settings = FakeSettings(
        {
            "checks": {
                "octoprint": {"source": "octoprint"},
                "decaprint": {"type": "github_commit", "current": "abc"},
            }
        }
    )
    plugin = _plugin(settings)

    plugin._reconcile_source()

    assert settings.get(["checks", "octoprint"]) == {"source": "decaprint"}
    assert settings.get(["checks", "decaprint"]) is None
    assert settings.saved
    assert plugin._refresh_configured_checks


def test_reconcile_source_leaves_custom_config_alone():
    settings = FakeSettings(
        {"checks": {"octoprint": {"source": "custom", "type": "github_release"}}}
    )
    plugin = _plugin(settings)

    plugin._reconcile_source()

    assert settings.get(["checks", "octoprint"]) == {
        "source": "custom",
        "type": "github_release",
    }
    assert not settings.saved


def test_reconcile_source_keeps_decaprint_source():
    settings = FakeSettings({"checks": {"octoprint": {"source": "decaprint"}}})
    plugin = _plugin(settings)

    plugin._reconcile_source()

    assert settings.get(["checks", "octoprint"]) == {"source": "decaprint"}
    assert not settings.saved
