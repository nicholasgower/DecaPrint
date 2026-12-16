import os

import pytest
import yaml

import octoprint.plugin_bisect.inventory as inventory_module


@pytest.fixture
def isolated_entry_points(monkeypatch):
    monkeypatch.setattr(inventory_module, "_iter_entry_points", lambda: [])


def write_plugin(settings_manager, name, metadata, marker=None):
    folder = os.path.join(settings_manager.getBaseFolder("plugins"), name)
    os.makedirs(folder, exist_ok=True)
    source = ""
    if marker:
        source += f"open({marker!r}, 'w').write('imported')\n"
    for key, value in metadata.items():
        source += f"{key} = {value!r}\n"
    with open(os.path.join(folder, "__init__.py"), "w", encoding="utf-8") as handle:
        handle.write(source)
    return folder


def test_inventory_parses_folder_plugins_without_importing(
    settings_manager, tmp_path, isolated_entry_points
):
    marker = str(tmp_path / "imported.txt")
    write_plugin(
        settings_manager,
        "alpha",
        {
            "__plugin_name__": "Alpha Plugin",
            "__plugin_version__": "1.2.3",
            "__plugin_pythoncompat__": ">=3.7,<4",
        },
        marker=marker,
    )

    result = inventory_module.scan_plugins(settings_manager)

    assert not os.path.exists(marker)
    assert result["suspects"] == [
        {"id": "alpha", "name": "Alpha Plugin", "version": "1.2.3"}
    ]
    assert result["installed"] == [
        {"id": "alpha", "name": "Alpha Plugin", "version": "1.2.3"}
    ]


def test_inventory_handles_metadata_less_plugin(settings_manager, isolated_entry_points):
    write_plugin(settings_manager, "bare", {})
    result = inventory_module.scan_plugins(settings_manager)
    assert result["suspects"] == [{"id": "bare", "name": "bare", "version": None}]


def test_inventory_excludes_disabled_incompatible_and_blocklisted(
    settings_manager, isolated_entry_points
):
    for name in ("good", "disabled", "old", "blocked"):
        write_plugin(
            settings_manager,
            name,
            {
                "__plugin_name__": name,
                "__plugin_version__": "1.0.0",
                "__plugin_pythoncompat__": ">=3.7,<4",
            },
        )
    write_plugin(
        settings_manager,
        "old",
        {
            "__plugin_name__": "Old",
            "__plugin_version__": "1.0.0",
            "__plugin_pythoncompat__": ">=2.7,<3",
        },
    )
    settings_manager.set(["plugins", "_disabled"], ["disabled"])
    settings_manager.setBoolean(["server", "pluginBlocklist", "enabled"], True)
    data_dir = settings_manager.getBaseFolder("data")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "plugin_blocklist.yaml"), "w") as handle:
        yaml.safe_dump(["blocked"], handle)

    result = inventory_module.scan_plugins(settings_manager)

    suspect_ids = [entry["id"] for entry in result["suspects"]]
    installed_ids = [entry["id"] for entry in result["installed"]]
    assert suspect_ids == ["good"]
    assert sorted(installed_ids) == ["blocked", "disabled", "good", "old"]


def test_inventory_forced_compatible_overrides_incompatible(
    settings_manager, isolated_entry_points
):
    write_plugin(
        settings_manager,
        "old",
        {"__plugin_pythoncompat__": ">=2.7,<3"},
    )
    settings_manager.set(["plugins", "_forcedCompatible"], ["old"])
    result = inventory_module.scan_plugins(settings_manager)
    assert [entry["id"] for entry in result["suspects"]] == ["old"]
