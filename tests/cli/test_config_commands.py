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
