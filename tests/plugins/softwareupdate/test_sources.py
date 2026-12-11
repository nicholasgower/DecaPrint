import octoprint
from octoprint.plugins.softwareupdate import sources


def test_installed_source(monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)
    assert sources.installed_source() == "decaprint"

    monkeypatch.setattr(octoprint, "__decaprint__", False, raising=False)
    assert sources.installed_source() == "octoprint"


def test_expand_decaprint_check():
    check = sources.expand_check(
        {"source": "decaprint", "update_script": "update-octoprint.py"}
    )

    assert check["source"] == "decaprint"
    assert check["type"] == "github_commit"
    assert check["user"] == "nicholasgower"
    assert check["repo"] == "DecaPrint"
    assert check["branch"] == "dev"
    assert check["method"] == "pip"
    assert check["pip"] == sources.CORE_SOURCES["decaprint"]["pip"]
    assert check["restart"] == "octoprint"
    assert check["update_script"] == "update-octoprint.py"


def test_expand_nightly_check():
    check = sources.expand_check({"source": "nightly"})

    assert check["source"] == "nightly"
    assert check["type"] == "github_nightly"
    assert check["user"] == "nicholasgower"
    assert check["repo"] == "DecaPrint"
    assert check["package"] == "octoprint"
    assert check["tag"] == "nightly"
    assert check["method"] == "pip"
    assert check["pip"] == sources.CORE_SOURCES["nightly"]["pip"]
    assert check["restart"] == "octoprint"
    assert check["release_compare"] == "unequal"
    assert check["cache_ttl"] == 30


def test_expand_octoprint_check():
    check = sources.expand_check({"source": "octoprint"})

    assert check["source"] == "octoprint"
    assert check["type"] == "github_release"
    assert check["user"] == "OctoPrint"
    assert check["repo"] == "OctoPrint"
    assert check["stable_branch"]["branch"] == "stable"
    assert check["prerelease_branches"][0]["branch"] == "prerelease"
    assert check["method"] == "pip"
    assert (
        check["pip"]
        == "https://github.com/OctoPrint/OctoPrint/archive/{target_version}.zip"
    )
    assert check["restart"] == "octoprint"


def test_expand_check_keeps_overrides():
    check = sources.expand_check(
        {"source": "decaprint", "branch": "main", "displayName": "Custom"}
    )

    assert check["branch"] == "main"
    assert check["displayName"] == "Custom"
    assert check["repo"] == "DecaPrint"


def test_expand_custom_check_is_unchanged():
    check = {"source": "custom", "type": "github_release", "user": "someone"}

    assert sources.expand_check(check) is check


def test_expand_check_without_source_is_unchanged():
    check = {"type": "github_release", "user": "someone"}

    assert sources.expand_check(check) is check


def test_switch_target():
    assert sources.switch_target("decaprint") == "octoprint"
    assert sources.switch_target("octoprint") == "decaprint"
    assert sources.switch_target("unknown") is None


def test_same_core_source():
    assert sources.same_core_source("decaprint", "nightly")
    assert sources.same_core_source("nightly", "decaprint")
    assert sources.same_core_source("decaprint", "decaprint")
    assert not sources.same_core_source("decaprint", "octoprint")
    assert not sources.same_core_source("nightly", "octoprint")
    assert not sources.same_core_source("custom", "decaprint")
    assert not sources.same_core_source(None, "decaprint")


def test_ensure_switch_plugin(tmp_path):
    plugins_folder = tmp_path / "plugins"

    success, message = sources.ensure_switch_plugin(str(plugins_folder))

    assert success, message
    target = plugins_folder / sources.SWITCH_PLUGIN_KEY
    assert (target / "__init__.py").is_file()
    assert (target / sources.SWITCH_PLUGIN_MARKER).is_file()
    assert (target / "templates" / "decaprint_switch_settings.jinja2").is_file()
    assert (target / "static" / "js" / "decaprint_switch.js").is_file()


def test_ensure_switch_plugin_is_idempotent(tmp_path):
    plugins_folder = tmp_path / "plugins"

    assert sources.ensure_switch_plugin(str(plugins_folder))[0]
    assert sources.ensure_switch_plugin(str(plugins_folder))[0]


def test_ensure_switch_plugin_refuses_foreign_plugin(tmp_path):
    plugins_folder = tmp_path / "plugins"
    target = plugins_folder / sources.SWITCH_PLUGIN_KEY
    target.mkdir(parents=True)
    (target / "__init__.py").write_text("# somebody else's plugin", encoding="utf-8")

    success, message = sources.ensure_switch_plugin(str(plugins_folder))

    assert not success
    assert "not managed" in message
    assert not (target / sources.SWITCH_PLUGIN_MARKER).exists()
