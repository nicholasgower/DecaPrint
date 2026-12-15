"""Value level tests for ``octoprint config``.

``test_config.py`` checks that the commands are wired up; these tests check
what is actually read, written and removed, including typed values and plugin
scoped settings.
"""

import json
import os

import yaml


def test_config_set_get_remove_string(invoke):
    result = invoke(["config", "set", "server.host", "1.2.3.4"])
    assert result.exit_code == 0

    result = invoke(["config", "get", "server.host"])
    assert result.exit_code == 0
    assert result.output.strip() == "'1.2.3.4'"

    result = invoke(["config", "remove", "server.host"])
    assert result.exit_code == 0

    result = invoke(["config", "get", "server.host"])
    assert result.exit_code == 0
    assert result.output.strip() == "None"


def test_config_set_int_float_and_bool(invoke):
    assert invoke(["config", "set", "server.port", "1234", "--int"]).exit_code == 0
    assert invoke(["config", "get", "server.port"]).output.strip() == "1234"

    assert invoke(["config", "set", "server.port", "1.5", "--float"]).exit_code == 0
    assert invoke(["config", "get", "server.port"]).output.strip() == "1.5"

    assert (
        invoke(
            ["config", "set", "server.startOnceInSafeMode", "true", "--bool"]
        ).exit_code
        == 0
    )
    assert (
        invoke(["config", "get", "server.startOnceInSafeMode"]).output.strip() == "True"
    )


def test_config_set_json_and_get_json(invoke):
    result = invoke(
        [
            "config",
            "set",
            "server.allowedLoginRedirectPaths",
            '["/one", "/two"]',
            "--json",
        ]
    )
    assert result.exit_code == 0

    result = invoke(["config", "get", "server.allowedLoginRedirectPaths", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == ["/one", "/two"]


def test_config_set_invalid_json_fails(invoke):
    result = invoke(["config", "set", "server.host", "{", "--json"])

    assert result.exit_code == -1
    assert "Expecting property name" in result.output


def test_config_get_unknown_path_is_none(invoke):
    result = invoke(["config", "get", "does.not.exist"])

    assert result.exit_code == 0
    assert result.output.strip() == "None"


def test_config_set_int_ignores_invalid_value(invoke):
    invoke(["config", "set", "server.port", "8080", "--int"])

    result = invoke(["config", "set", "server.port", "notanint", "--int"])

    # the conversion failure is only logged, the command reports success and
    # keeps the previous value
    assert result.exit_code == 0
    assert invoke(["config", "get", "server.port"]).output.strip() == "8080"


def test_config_list_operations(invoke):
    result = invoke(["config", "set", "plugins.foo.values", '["b"]', "--json"])
    assert result.exit_code == 0

    assert invoke(["config", "append_value", "plugins.foo.values", "a"]).exit_code == 0
    assert (
        invoke(["config", "insert_value", "plugins.foo.values", "0", "c"]).exit_code == 0
    )
    assert invoke(["config", "remove_value", "plugins.foo.values", "b"]).exit_code == 0

    result = invoke(["config", "get", "plugins.foo.values", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == ["c", "a"]


def test_config_append_value_keeps_a_secret_reference_in_the_list(
    invoke, write_config, cli_basedir, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_CLI_TOKEN", "tok-4f19")
    _write_secrets(cli_basedir, {"token": "tok-4f19"})
    write_config({"plugins": {"foo": {"values": ["${secret:token}", "plain"]}}})

    result = invoke(["config", "append_value", "plugins.foo.values", "new"])

    assert result.exit_code == 0, result.output
    with open(os.path.join(cli_basedir, "config.yaml"), encoding="utf-8") as f:
        written = f.read()
    config = yaml.safe_load(written)
    assert config["plugins"]["foo"]["values"] == [
        "${secret:token}",
        "plain",
        "new",
    ]
    assert "tok-4f19" not in written


def test_config_insert_value_keeps_a_secret_reference_in_the_list(
    invoke, write_config, cli_basedir, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_CLI_TOKEN", "tok-4f19")
    _write_secrets(cli_basedir, {"token": "tok-4f19"})
    write_config({"plugins": {"foo": {"values": ["${secret:token}", "plain"]}}})

    result = invoke(["config", "insert_value", "plugins.foo.values", "0", "first"])

    assert result.exit_code == 0, result.output
    with open(os.path.join(cli_basedir, "config.yaml"), encoding="utf-8") as f:
        written = f.read()
    config = yaml.safe_load(written)
    assert config["plugins"]["foo"]["values"] == [
        "first",
        "${secret:token}",
        "plain",
    ]
    assert "tok-4f19" not in written


def test_config_remove_value_keeps_a_secret_reference_in_the_list(
    invoke, write_config, cli_basedir, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_CLI_TOKEN", "tok-4f19")
    _write_secrets(cli_basedir, {"token": "tok-4f19"})
    write_config({"plugins": {"foo": {"values": ["${secret:token}", "plain"]}}})

    result = invoke(["config", "remove_value", "plugins.foo.values", "plain"])

    assert result.exit_code == 0, result.output
    with open(os.path.join(cli_basedir, "config.yaml"), encoding="utf-8") as f:
        written = f.read()
    config = yaml.safe_load(written)
    assert config["plugins"]["foo"]["values"] == ["${secret:token}"]
    assert "tok-4f19" not in written


def test_config_append_value_rejects_non_list(invoke):
    invoke(["config", "set", "server.host", "1.2.3.4"])

    result = invoke(["config", "append_value", "server.host", "value"])

    assert result.exit_code == -1
    assert "Cannot append to non-list value at given path" in result.output


def test_config_insert_value_rejects_non_list(invoke):
    invoke(["config", "set", "server.host", "1.2.3.4"])

    result = invoke(["config", "insert_value", "server.host", "0", "value"])

    assert result.exit_code == -1
    assert "Cannot insert into non-list value at given path" in result.output


def test_config_remove_value_not_in_list(invoke):
    invoke(["config", "set", "plugins.foo.values", "[]", "--json"])

    result = invoke(["config", "remove_value", "plugins.foo.values", "missing"])

    assert result.exit_code == 0
    assert "Value is not contained in list at given path" in result.output


def test_config_plugin_scoped_settings(invoke):
    assert invoke(["config", "set", "plugins.foo.bar", "42", "--int"]).exit_code == 0

    result = invoke(["config", "get", "plugins.foo.bar"])

    assert result.exit_code == 0
    assert result.output.strip() == "42"

    result = invoke(["config", "get", "plugins.foo", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == {"bar": 42}

    assert invoke(["config", "remove", "plugins.foo.bar"]).exit_code == 0
    assert invoke(["config", "get", "plugins.foo.bar"]).output.strip() == "None"


def test_config_uses_custom_config_file(invoke, tmp_path, cli_basedir):
    configfile = tmp_path / "custom-config.yaml"

    result = invoke(
        ["config", "set", "server.host", "9.9.9.9"],
        configfile=configfile,
    )

    assert result.exit_code == 0
    assert os.path.isfile(configfile)
    with open(configfile, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    assert config["server"]["host"] == "9.9.9.9"

    basedir_config = os.path.join(cli_basedir, "config.yaml")
    if os.path.exists(basedir_config):
        with open(basedir_config, encoding="utf-8") as f:
            assert "host" not in (yaml.safe_load(f) or {}).get("server", {})


def test_config_effective_outputs_full_config(invoke):
    result = invoke(["config", "effective", "--json"])

    assert result.exit_code == 0
    config = json.loads(result.output)
    assert config["server"]["port"] == 5000
    assert "plugins" in config


def _write_secrets(cli_basedir, data):
    os.makedirs(cli_basedir, exist_ok=True)
    path = os.path.join(cli_basedir, "secrets.yaml")
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f)
    if os.name == "posix":
        os.chmod(path, 0o600)
    return path


def test_config_get_redacts_a_secret_reference(invoke, write_config, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    write_config(
        {
            "secrets": {"implicitReferences": True},
            "server": {"host": "${OCTOPRINT_TEST_HOST}"},
        }
    )

    result = invoke(["config", "get", "server.host"])

    assert result.exit_code == 0
    assert result.output.strip() == "'<secret>'"
    assert "printer.local" not in result.output


def test_config_get_keeps_a_bare_reference_literal_by_default(
    invoke, write_config, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    write_config({"server": {"host": "${OCTOPRINT_TEST_HOST}"}})

    result = invoke(["config", "get", "server.host"])

    assert result.exit_code == 0
    assert result.output.strip() == "'${OCTOPRINT_TEST_HOST}'"
    assert "printer.local" not in result.output


def test_config_effective_keeps_the_references_as_stored(
    invoke, write_config, cli_basedir, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    write_config({"server": {"host": "${secret:OCTOPRINT_TEST_HOST}"}})
    _write_secrets(cli_basedir, {"token": "tok-4f19"})
    invoke(["config", "set", "plugins.foo.token", "${secret:token}"])

    result = invoke(["config", "effective", "--json"])

    assert result.exit_code == 0
    config = json.loads(result.output)
    assert config["server"]["host"] == "${secret:OCTOPRINT_TEST_HOST}"
    assert config["plugins"]["foo"]["token"] == "${secret:token}"
    assert "printer.local" not in result.output
    assert "tok-4f19" not in result.output


def test_config_secrets_reports_resolved_references_without_values(
    invoke, write_config, cli_basedir, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    write_config(
        {
            "server": {
                "host": "${secret:OCTOPRINT_TEST_HOST}",
                "secretKey": "${secret:bt}",
            },
            "plugins": {"foo": {"token": "${secret:token}"}},
        }
    )
    _write_secrets(cli_basedir, {"bt": "boot-9f3a", "token": "tok-4f19"})

    result = invoke(["config", "secrets"])

    assert result.exit_code == 0, result.output
    assert "server.host: ${secret:OCTOPRINT_TEST_HOST} resolves from the environment" in (
        result.output
    )
    assert "server.secretKey: ${secret:bt} resolves from" in result.output
    assert "plugins.foo.token: ${secret:token} resolves from" in result.output
    assert "boot-9f3a" not in result.output
    assert "tok-4f19" not in result.output
    assert "printer.local" not in result.output


def test_config_secrets_ignores_bare_references_by_default(
    invoke, write_config, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    write_config({"server": {"host": "${OCTOPRINT_TEST_HOST}"}})

    result = invoke(["config", "secrets"])

    assert result.exit_code == 0, result.output
    assert "No secret references found" in result.output
    assert "printer.local" not in result.output


def test_config_secrets_reports_an_unresolved_reference(invoke, write_config):
    write_config({"server": {"secretKey": "${secret:missing}"}})

    result = invoke(["config", "secrets"])

    assert result.exit_code == -1
    assert "server.secretKey" in result.output
    assert "UNRESOLVED" in result.output
    assert "${secret:missing}" in result.output


def test_config_secrets_filters_by_path(invoke, write_config, cli_basedir):
    _write_secrets(cli_basedir, {"a": "one", "b": "two"})
    write_config(
        {
            "server": {"host": "${secret:a}"},
            "plugins": {"foo": {"token": "${secret:b}"}},
        }
    )

    result = invoke(["config", "secrets", "plugins"])

    assert result.exit_code == 0, result.output
    assert "plugins.foo.token" in result.output
    assert "server.host" not in result.output


def test_config_secrets_without_a_config_file(invoke):
    result = invoke(["config", "secrets"])

    assert result.exit_code == 0
    assert "No configuration found" in result.output


def test_config_secrets_scans_overlays(invoke, write_config, cli_basedir, tmp_path):
    write_config({"server": {"host": "1.2.3.4"}})
    _write_secrets(cli_basedir, {"a": "one", "b": "two"})

    overlay_dir = tmp_path / "overlays"
    overlay_dir.mkdir()
    (overlay_dir / "extra.yaml").write_text(
        yaml.safe_dump({"plugins": {"foo": {"token": "${secret:b}"}}}),
        encoding="utf-8",
    )
    (overlay_dir / "ignored.txt").write_text("not yaml", encoding="utf-8")

    overlay_file = tmp_path / "one.yaml"
    overlay_file.write_text(
        yaml.safe_dump({"appearance": {"name": "${secret:a}"}}), encoding="utf-8"
    )

    result = invoke(
        [
            "--overlay",
            str(overlay_dir),
            "--overlay",
            str(overlay_file),
            "config",
            "secrets",
        ]
    )

    assert result.exit_code == 0, result.output
    assert "plugins.foo.token" in result.output
    assert "appearance.name" in result.output
    assert "ignored.txt" not in result.output


def test_config_secrets_does_not_quote_a_broken_overlay(invoke, write_config, tmp_path):
    write_config({"server": {"host": "1.2.3.4"}})
    overlay = tmp_path / "broken.yaml"
    overlay.write_text("appearance: [unterminated\nname: sekrit-4f19\n", encoding="utf-8")

    result = invoke(["--overlay", str(overlay), "config", "secrets"])

    assert result.exit_code == 0, result.output
    assert "not valid YAML" in result.output
    assert "sekrit-4f19" not in result.output
