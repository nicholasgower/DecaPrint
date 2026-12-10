"""Unit tests for the plugin compatibility harness (tools/ci/plugin_compat.py).

These pin the selection rules (org plugins + popular third-party plugins,
metadata exclusions recorded in the manifest), the archive pinning and URL
guard, the probe log scan, and the baseline recording transitions. The probe
itself (install + boot) is exercised by the weekly workflow, not here: the
unit suite must never touch the network.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "plugin_compat_harness", ROOT / "tools" / "ci" / "plugin_compat.py"
)
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)


def _record(
    plugin_id,
    *,
    homepage="https://github.com/someone/OctoPrint-Something",
    instances=0,
    installs=0,
    abandoned=False,
    python=">=2.7,<4",
    octoprint=(),
    tag="v1.0.0",
    archive="https://github.com/someone/OctoPrint-Something/archive/master.zip",
):
    record = {
        "id": plugin_id,
        "homepage": homepage,
        "archive": archive,
        "abandoned": abandoned,
        "compatibility": {"python": python, "octoprint": list(octoprint)},
        "stats": {"instances_month": instances, "install_events_month": installs},
        "github": {"last_push": "2026-01-01 00:00:00 +0000"},
    }
    if tag is not None:
        record["github"]["latest_release"] = {
            "tag": tag,
            "name": tag,
            "date": "2026-01-01",
        }
    return record


def _org_record(plugin_id, **kwargs):
    kwargs.setdefault(
        "homepage", f"https://github.com/OctoPrint/OctoPrint-{plugin_id.title()}"
    )
    kwargs.setdefault(
        "archive",
        f"https://github.com/OctoPrint/OctoPrint-{plugin_id.title()}/archive/master.zip",
    )
    return _record(plugin_id, **kwargs)


# -- specifier parsing --------------------------------------------------------


@pytest.mark.parametrize(
    "spec,version,expected",
    [
        (">=2.7,<4", "3.11", True),
        (">=2.7,<3", "3.11", False),
        (">=2.7,<3.12", "3.11", True),
        (">=3.11,<4", "3.11", True),
        (">=3.9", "3.11", True),
        (">=3,<4", "3.11", True),
        ("", "3.11", True),
        ("~=1.4", "1.9", True),
        ("~=1.4", "2.0", False),
        ("==3.11.*", "3.11.5", True),
        ("==3.11.*", "3.12.0", False),
    ],
)
def test_spec_allows(spec, version, expected):
    assert harness.spec_allows(spec, version) is expected


# -- manifest selection -------------------------------------------------------


def _manifest():
    records = [
        _org_record("orgsmall", instances=3),
        _org_record("orgpy2", python=">=2.7,<3"),
        _org_record("orgold", octoprint=[">=1.4.0,<1.4.1"]),
        _org_record("orgdead", abandoned=True),
        _record("popular1", instances=5000),
        _record("quiet1", instances=100),
        _record("deadpopular", instances=9000, abandoned=True),
        _record(
            "unpinned1",
            instances=3000,
            tag=None,
            archive="https://github.com/someone/OctoPrint-Unpinned/archive/master.zip",
        ),
    ]
    return harness.build_manifest(
        records, latest_upstream="2.0.3", generated_at="2026-12-10"
    )


def _by_id(manifest):
    return {entry["id"]: entry for entry in manifest["plugins"]}


def test_org_plugins_are_all_candidates_regardless_of_popularity():
    manifest = _manifest()
    by_id = _by_id(manifest)
    assert by_id["orgsmall"]["tier"] == "org"
    assert by_id["orgsmall"]["status"] == "candidate"


def test_metadata_exclusions_are_recorded_not_dropped():
    by_id = _by_id(_manifest())
    assert by_id["orgpy2"]["status"] == "excluded"
    assert "pythoncompat" in by_id["orgpy2"]["reason"]
    assert by_id["orgold"]["status"] == "excluded"
    assert "octoprint compatibility" in by_id["orgold"]["reason"]
    assert by_id["orgdead"]["status"] == "excluded"
    assert "abandoned" in by_id["orgdead"]["reason"]


def test_popular_selection_uses_the_instances_threshold():
    by_id = _by_id(_manifest())
    assert by_id["popular1"]["tier"] == "popular"
    assert by_id["popular1"]["status"] == "candidate"
    assert "quiet1" not in by_id
    assert "deadpopular" not in by_id


def test_install_url_is_pinned_to_the_latest_release_tag():
    by_id = _by_id(_manifest())
    assert by_id["popular1"]["pinned_ref"] == "v1.0.0"
    assert (
        by_id["popular1"]["install_url"]
        == "https://github.com/someone/OctoPrint-Something/archive/refs/tags/v1.0.0.zip"
    )
    harness.validate_install_url(by_id["popular1"]["install_url"])


def test_install_url_falls_back_to_the_archive_without_a_release():
    by_id = _by_id(_manifest())
    assert by_id["unpinned1"]["pinned_ref"] is None
    assert by_id["unpinned1"]["install_url"].endswith("/archive/master.zip")


def test_matrix_only_lists_runnable_plugins():
    assert harness.matrix_ids(_manifest()) == ["orgsmall", "popular1", "unpinned1"]


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/someone/repo/archive/refs/tags/v1.zip",
        "https://gitlab.example/someone/repo/archive/refs/tags/v1.zip",
        "https://github.com.evil.example/someone/repo.zip",
        "",
    ],
)
def test_validate_install_url_rejects_anything_but_https_github(url):
    with pytest.raises(ValueError):
        harness.validate_install_url(url)


def test_checked_in_manifest_is_well_formed():
    manifest = harness.load_manifest()
    ids = [entry["id"] for entry in manifest["plugins"]]
    assert len(ids) == len(set(ids))
    for entry in manifest["plugins"]:
        assert entry["status"] in {"candidate", "included", "excluded"}
        assert "upstream" in entry["baseline"] and "decaprint" in entry["baseline"]
        if entry["status"] == "excluded":
            assert entry["reason"]
        else:
            harness.validate_install_url(entry["install_url"])


# -- probe helpers ------------------------------------------------------------


def test_find_plugin_errors_flags_this_plugin_only():
    log = "\n".join(
        [
            "2026-12-10 INFO octoprint.plugin.core Loaded plugin mqtt",
            "2026-12-10 ERROR octoprint.plugin.core There was an error while enabling plugin mqtt",
            "2026-12-10 WARNING octoprint_mqtt broker unreachable, retrying",
            "2026-12-10 ERROR octoprint.plugin.core There was an error while enabling plugin other",
            "Traceback (most recent call last):",
            '  File "octoprint_mqtt/__init__.py", line 10, in <module>',
            "ImportError: boom",
        ]
    )
    errors = harness.find_plugin_errors(log, "mqtt", "octoprint_mqtt")
    assert len(errors) == 2
    assert all("other" not in error for error in errors)


def test_find_plugin_errors_flags_core_load_and_init_failures():
    log = "\n".join(
        [
            "2026-12-10 ERROR octoprint.plugin.core Error loading plugin mqtt",
            "2026-12-10 ERROR octoprint.plugin.core Exception while initializing plugin mqtt, disabling it",
            "2026-12-10 ERROR octoprint.plugin.core Exception while initializing plugin other, disabling it",
        ]
    )
    errors = harness.find_plugin_errors(log, "mqtt", "octoprint_mqtt")
    assert len(errors) == 2


def test_find_plugin_errors_ignores_log_lines_after_an_unrelated_traceback():
    log = "\n".join(
        [
            "Traceback (most recent call last):",
            '  File "sarge/__init__.py", line 747, in run',
            "    self.process = p = Popen(self.args, **self.kwargs)",
            "ValueError: Command not found: grep",
            "2026-12-10 ERROR octoprint.plugins.mqtt No broker URL defined",
        ]
    )
    assert harness.find_plugin_errors(log, "mqtt", "octoprint_mqtt") == []


def test_find_plugin_errors_ignores_plugin_operational_errors():
    # A plugin that loaded and enabled but logs about its own runtime state
    # (here: no MQTT broker configured in the throwaway basedir) is not a
    # compatibility failure.
    log = "\n".join(
        [
            "2026-12-10 WARNING octoprint_mqtt broker unreachable, retrying",
            "2026-12-10 ERROR octoprint.plugins.mqtt No broker URL defined, MQTT plugin won't be able to work",
            "INFO online",
        ]
    )
    assert harness.find_plugin_errors(log, "mqtt", "octoprint_mqtt") == []


def test_probe_components_mirror_the_server_component_keys():
    from pathlib import Path as _Path

    manager = object()
    components = harness._probe_components(_Path("basedir"), manager)
    for key in (
        "plugin_manager",
        "event_bus",
        "printer",
        "printer_profile_manager",
        "slicing_manager",
        "file_manager",
    ):
        assert key in components
    assert components["plugin_manager"] is manager
    assert components["printer"].register_callback(object()) is None
    assert components["slicing_manager"]._profile_path.endswith("slicing_profiles")
    assert components["file_manager"].anything_at_all("x") is None


def test_default_basedir_config_disables_discovery_and_keeps_the_probe_plugin_on():
    config = harness.default_basedir_config("mqtt")
    assert "discovery" in config["plugins"]["_disabled"]
    assert config["plugins"]["virtual_printer"]["enabled"] is True
    assert config["server"]["pluginBlocklist"]["enabled"] is False

    overridden = harness.default_basedir_config(
        "mqtt", {"plugins": {"_disabled": ["mqtt", "discovery"]}}
    )
    assert overridden["plugins"]["_disabled"] == ["discovery"]


# -- baseline recording --------------------------------------------------------


def _entry(plugin_id="mqtt"):
    return {
        "id": plugin_id,
        "status": "candidate",
        "reason": None,
        "baseline": {
            "upstream": {"status": "unverified"},
            "decaprint": {"status": "unverified"},
        },
    }


def _result(plugin_id="mqtt", target="upstream", ok=True, stages=None):
    return {
        "id": plugin_id,
        "target": target,
        "ok": ok,
        "date": "2026-12-10",
        "octoprint_version": "2.0.3",
        "plugin_version": "0.8.20",
        "pinned_ref": "0.8.20",
        "stages": stages
        or {"install": {"ok": True}, "import_probe": {"ok": True}, "boot": {"ok": True}},
    }


def test_upstream_pass_includes_a_candidate():
    manifest = {"plugins": [_entry()]}
    harness.record_result(manifest, _result(ok=True))
    entry = manifest["plugins"][0]
    assert entry["status"] == "included"
    assert entry["baseline"]["upstream"]["status"] == "pass"


def test_upstream_failure_excludes_with_the_failing_stage():
    manifest = {"plugins": [_entry()]}
    stages = {
        "install": {"ok": True},
        "import_probe": {"ok": False},
        "boot": {"ok": False},
    }
    harness.record_result(manifest, _result(ok=False, stages=stages))
    entry = manifest["plugins"][0]
    assert entry["status"] == "excluded"
    assert "import_probe" in entry["reason"]


def test_decaprint_failure_never_excludes_an_included_plugin():
    manifest = {"plugins": [_entry()]}
    manifest["plugins"][0]["status"] = "included"
    harness.record_result(manifest, _result(target="decaprint", ok=False))
    entry = manifest["plugins"][0]
    assert entry["status"] == "included"
    assert entry["baseline"]["decaprint"]["status"] == "fail"


def test_merge_with_existing_preserves_baseline_config_and_included_status():
    new = _manifest()
    existing = {
        "plugins": [
            {
                "id": "orgsmall",
                "status": "included",
                "reason": None,
                "baseline": {
                    "upstream": {"status": "pass"},
                    "decaprint": {"status": "pass"},
                },
                "config": {"plugins": {"orgsmall": {"some": "setting"}}},
            },
            {
                "id": "popular1",
                "status": "excluded",
                "reason": "baseline upstream probe failed at stage boot",
                "baseline": {
                    "upstream": {"status": "fail"},
                    "decaprint": {"status": "unverified"},
                },
                "config": {},
            },
        ]
    }
    merged = harness.merge_with_existing(new, existing)
    by_id = _by_id(merged)
    assert by_id["orgsmall"]["status"] == "included"
    assert by_id["orgsmall"]["baseline"]["upstream"]["status"] == "pass"
    assert by_id["orgsmall"]["config"] == {"plugins": {"orgsmall": {"some": "setting"}}}
    # previously baseline-excluded plugins get retried on the next refresh
    assert by_id["popular1"]["status"] == "candidate"
    assert by_id["popular1"]["baseline"]["upstream"]["status"] == "fail"


def test_summarize_renders_a_row_per_result():
    out = harness.summarize([_result(ok=True), _result(plugin_id="telegram", ok=False)])
    assert "| mqtt | upstream | ✅ | ✅ | ✅ | ✅ pass |" in out
    assert "| telegram | upstream | ✅ | ✅ | ✅ | ❌ fail |" in out
