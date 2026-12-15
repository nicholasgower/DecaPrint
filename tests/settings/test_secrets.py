"""Secret references in ``config.yaml``.

These tests pin the resolution of ``${NAME}`` and ``${secret:NAME}`` in the settings
chain, the ordering of the environment over the secrets file, the failures that must
stay loud and value free, and the redaction that keeps a resolved secret inside the
process.
"""

import builtins
import os
import threading

import pytest
import yaml

from octoprint.plugin import PluginSettings
from octoprint.settings import InvalidSettings, Settings
from octoprint.settings.secrets import (
    PLACEHOLDER,
    SecretResolutionError,
    SecretsResolver,
    contains_reference,
    is_redacted,
    redacted,
    split_reference,
)


def _write_config(basedir, config):
    path = basedir / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def _write_secrets(basedir, data, mode=0o600):
    path = basedir / "secrets.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    if os.name == "posix":
        os.chmod(path, mode)
    return path


def _settings(basedir):
    return Settings(basedir=str(basedir))


# ~~ resolution


def test_resolves_environment_and_file_references_for_nested_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    _write_config(
        tmp_path,
        {
            "secrets": {"implicitReferences": True},
            "server": {"host": "${OCTOPRINT_TEST_HOST}"},
            "plugins": {
                "myplugin": {
                    "token": "${secret:plugin_token}",
                    "nested": {"password": "${secret:nested.password}"},
                }
            },
        },
    )
    _write_secrets(
        tmp_path,
        {"plugin_token": "file-token", "nested": {"password": "file-password"}},
    )

    settings = _settings(tmp_path)

    assert settings.get(["server", "host"]) == "printer.local"
    assert settings.get(["plugins", "myplugin", "token"]) == "file-token"
    assert settings.get(["plugins", "myplugin", "nested", "password"]) == (
        "file-password"
    )


def test_resolves_the_same_way_for_plugin_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "env-token")
    _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )

    settings = _settings(tmp_path)
    plugin_settings = PluginSettings(
        settings, "myplugin", defaults={"token": None, "count": 1}
    )

    assert plugin_settings.get(["token"]) == "env-token"
    # an unconfigured value is still the plugin default
    assert plugin_settings.get(["count"]) == 1


def test_precedence_environment_over_file(tmp_path, monkeypatch):
    _write_config(tmp_path, {"server": {"host": "${secret:host}"}})
    _write_secrets(tmp_path, {"host": "from-file"})

    monkeypatch.delenv("host", raising=False)
    assert _settings(tmp_path).get(["server", "host"]) == "from-file"

    monkeypatch.setenv("host", "from-environment")
    assert _settings(tmp_path).get(["server", "host"]) == "from-environment"


def test_plain_values_are_returned_unchanged(tmp_path):
    _write_config(tmp_path, {"server": {"host": "1.2.3.4"}})

    assert _settings(tmp_path).get(["server", "host"]) == "1.2.3.4"


def test_bare_reference_is_literal_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/home/pi")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.delenv("OCTOPRINT_TEST_MISSING", raising=False)
    _write_config(
        tmp_path,
        {
            "server": {
                "commands": {
                    "systemShutdownCommand": "echo ${HOME} && shutdown -h now",
                }
            },
            "plugins": {
                "myplugin": {
                    "token": "${OCTOPRINT_TEST_MISSING}",
                    "nested": ["${HOME}", "${secret:secret_from_env}"],
                }
            },
        },
    )
    monkeypatch.setenv("secret_from_env", "top-secret")
    settings = _settings(tmp_path)
    settings.set(["scripts", "gcode", "afterPrintDone"], "M117 ${PATH}")

    # Literal shell-style variables are neither resolved nor rejected at startup.
    assert settings.get(["server", "commands", "systemShutdownCommand"]) == (
        "echo ${HOME} && shutdown -h now"
    )
    assert settings.get(["scripts", "gcode", "afterPrintDone"]) == "M117 ${PATH}"
    assert settings.get(["plugins", "myplugin", "token"]) == ("${OCTOPRINT_TEST_MISSING}")
    assert settings.get(["plugins", "myplugin", "nested"]) == [
        "${HOME}",
        "top-secret",
    ]
    with redacted():
        assert settings.get(["server", "commands", "systemShutdownCommand"]) == (
            "echo ${HOME} && shutdown -h now"
        )
        assert settings.get(["scripts", "gcode", "afterPrintDone"]) == "M117 ${PATH}"
        assert settings.get(["plugins", "myplugin", "nested"]) == [
            "${HOME}",
            PLACEHOLDER,
        ]


def test_shipped_defaults_contain_no_accidental_references():
    from octoprint.settings import default_settings

    resolver = SecretsResolver("config.yaml", implicit_references=True)

    assert list(resolver.iter_references(default_settings)) == []


def test_bare_reference_resolves_only_when_opted_in(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    _write_config(
        tmp_path,
        {
            "secrets": {"implicitReferences": True},
            "server": {
                "host": "${OCTOPRINT_TEST_HOST}",
                "onlineCheck": {"name": "$${OCTOPRINT_TEST_HOST}"},
            },
        },
    )

    settings = _settings(tmp_path)

    assert settings.get(["server", "host"]) == "printer.local"
    assert settings.get(["server", "onlineCheck", "name"]) == ("${OCTOPRINT_TEST_HOST}")


def test_escaped_reference_stays_literal(tmp_path):
    _write_config(tmp_path, {"accessControl": {"user": "$${secret:NOT_A_REFERENCE}"}})

    assert _settings(tmp_path).get(["accessControl", "user"]) == (
        "${secret:NOT_A_REFERENCE}"
    )


def test_escaped_bare_reference_stays_literal_when_implicit_is_disabled(tmp_path):
    _write_config(tmp_path, {"accessControl": {"user": "$${HOME}"}})

    assert _settings(tmp_path).get(["accessControl", "user"]) == "$${HOME}"


def test_partial_reference_keeps_the_surrounding_text(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_PASSWORD", "s3cret")
    _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {
                    "url": "http://user:${secret:OCTOPRINT_TEST_PASSWORD}@camera/"
                }
            }
        },
    )

    assert _settings(tmp_path).get(["plugins", "myplugin", "url"]) == (
        "http://user:s3cret@camera/"
    )


def test_a_resolved_secret_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "first")
    _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )

    settings = _settings(tmp_path)
    assert settings.get(["plugins", "myplugin", "token"]) == "first"

    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "second")
    assert settings.get(["plugins", "myplugin", "token"]) == "second"


def test_resolving_does_not_touch_the_stored_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "value")
    _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )

    settings = _settings(tmp_path)
    settings.get(["plugins", "myplugin"])

    assert settings.config["plugins"]["myplugin"]["token"] == (
        "${secret:OCTOPRINT_TEST_TOKEN}"
    )


# ~~ failures


def test_missing_reference_fails_with_the_key_and_no_value(tmp_path):
    _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {"token": "${secret:plugin_token}"},
                "other": {"token": "${secret:present_token}"},
            }
        },
    )
    _write_secrets(tmp_path, {"present_token": "do-not-print-me"})

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    message = str(excinfo.value)
    assert "plugins.myplugin.token" in message
    assert "${secret:plugin_token}" in message
    assert "do-not-print-me" not in message


def test_missing_secrets_file_is_a_clear_error(tmp_path):
    _write_config(tmp_path, {"server": {"secretKey": "${secret:boot_key}"}})

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    message = str(excinfo.value)
    assert "server.secretKey" in message
    assert "${secret:boot_key}" in message
    assert "secrets.yaml" in message
    assert "config secrets" in message


def test_a_reference_that_stops_resolving_is_a_loud_read_error(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "tok-4f19")
    _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )
    settings = _settings(tmp_path)

    monkeypatch.delenv("OCTOPRINT_TEST_TOKEN")

    with pytest.raises(SecretResolutionError) as excinfo:
        settings.get(["plugins", "myplugin", "token"])

    message = str(excinfo.value)
    assert "plugins.myplugin.token" in message
    assert "tok-4f19" not in message


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits required")
def test_group_or_world_readable_secrets_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "tok-4f19")
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "tok-4f19"}, mode=0o644)

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    message = str(excinfo.value)
    assert "chmod 600" in message
    assert "tok-4f19" not in message


def test_invalid_secrets_yaml_does_not_quote_the_file(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    (tmp_path / "secrets.yaml").write_text(
        "token: [unterminated\nother: do-not-print-me\n", encoding="utf-8"
    )
    if os.name == "posix":
        os.chmod(tmp_path / "secrets.yaml", 0o600)

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    message = str(excinfo.value)
    assert "not valid YAML" in message
    assert "do-not-print-me" not in message


def test_a_secret_that_is_not_a_scalar_is_refused(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": {"nested": "value"}})

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    assert "not a single value" in str(excinfo.value)
    assert "nested" not in str(excinfo.value)


# ~~ redaction


def test_redacted_view_only_yields_the_placeholder(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_HOST", "printer.local")
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    _write_config(
        tmp_path,
        {
            "secrets": {"implicitReferences": True},
            "server": {"host": "${OCTOPRINT_TEST_HOST}", "secretKey": "${secret:key}"},
            "plugins": {
                "myplugin": {"nested": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}
            },
        },
    )
    _write_secrets(tmp_path, {"key": "boot-secret"})
    settings = _settings(tmp_path)

    assert not is_redacted()
    with redacted():
        assert is_redacted()
        assert settings.get(["server", "host"]) == PLACEHOLDER
        assert settings.get(["server", "secretKey"]) == PLACEHOLDER
        assert settings.get(["plugins", "myplugin"]) == {"nested": {"token": PLACEHOLDER}}
        assert settings.get(["appearance", "name"]) == ""

    assert not is_redacted()
    assert settings.get(["server", "secretKey"]) == "boot-secret"


def test_redacted_view_does_not_read_the_secret(tmp_path):
    _write_config(tmp_path, {"server": {"secretKey": "${secret:missing}"}})
    _write_secrets(tmp_path, {})

    # a redacted read never resolves, so it cannot fail either
    resolver = SecretsResolver(str(tmp_path / "config.yaml"))
    resolved, touched = resolver.resolve("${secret:missing}", redacted=True)
    assert (resolved, touched) == (PLACEHOLDER, True)


def test_redaction_flag_leaves_the_context_after_an_exception(tmp_path):
    try:
        with redacted():
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    assert not is_redacted()


# ~~ writing back


def test_saving_keeps_the_reference_and_never_inlines_the_value(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    config_path = _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )
    settings = _settings(tmp_path)

    # a placeholder submitted by a client is mapped back onto the reference
    restored = settings.apply_secret_placeholders(
        {"plugins": {"myplugin": {"token": PLACEHOLDER}}}
    )
    assert restored == {
        "plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}
    }

    settings.set(["appearance", "name"], "My printer")
    settings.set(["plugins", "myplugin", "token"], PLACEHOLDER)
    settings.save()

    written = config_path.read_text(encoding="utf-8")
    assert "${secret:OCTOPRINT_TEST_TOKEN}" in written
    assert "top-secret" not in written
    assert settings.get(["plugins", "myplugin", "token"]) == "top-secret"


def test_writing_back_a_read_value_keeps_the_reference(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    config_path = _write_config(
        tmp_path, {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}}
    )
    settings = _settings(tmp_path)

    settings.set(
        ["plugins", "myplugin", "token"], settings.get(["plugins", "myplugin", "token"])
    )
    settings.save()

    written = config_path.read_text(encoding="utf-8")
    assert "${secret:OCTOPRINT_TEST_TOKEN}" in written
    assert "top-secret" not in written


def test_placeholders_without_a_reference_are_not_written(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "literal"}}})
    settings = _settings(tmp_path)

    settings.set(["plugins", "myplugin", "token"], PLACEHOLDER)
    settings.save()

    assert settings.config["plugins"]["myplugin"]["token"] == "literal"
    assert settings.get(["plugins", "myplugin", "token"]) == "literal"


def test_a_placeholder_for_an_unset_path_is_ignored(tmp_path):
    _write_config(tmp_path, {})
    settings = _settings(tmp_path)

    settings.set(["plugins", "myplugin", "token"], PLACEHOLDER)

    assert "plugins" not in settings.config
    assert settings.get(["plugins", "myplugin", "token"]) is None


def test_a_placeholder_in_a_changed_length_list_is_not_written(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    config_path = _write_config(
        tmp_path,
        {"plugins": {"myplugin": {"tokens": ["${secret:OCTOPRINT_TEST_TOKEN}"]}}},
    )
    settings = _settings(tmp_path)

    settings.set(["plugins", "myplugin", "tokens"], [PLACEHOLDER, "extra"])
    settings.save()

    assert settings.config["plugins"]["myplugin"]["tokens"] == [
        "${secret:OCTOPRINT_TEST_TOKEN}"
    ]
    written = config_path.read_text(encoding="utf-8")
    assert PLACEHOLDER not in written
    assert "top-secret" not in written


def test_a_placeholder_with_a_mismatched_shape_is_not_written(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    config_path = _write_config(
        tmp_path,
        {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}},
    )
    settings = _settings(tmp_path)

    settings.set(["plugins", "myplugin", "token"], {"nested": PLACEHOLDER})
    settings.save()

    assert settings.config["plugins"]["myplugin"]["token"] == (
        "${secret:OCTOPRINT_TEST_TOKEN}"
    )
    written = config_path.read_text(encoding="utf-8")
    assert PLACEHOLDER not in written
    assert "top-secret" not in written


def test_apply_placeholders_never_keeps_a_marker_in_new_or_mismatched_keys(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {
                    "token": "literal",
                    "tokens": ["${secret:OCTOPRINT_TEST_TOKEN}"],
                }
            }
        },
    )
    settings = _settings(tmp_path)

    restored = settings.apply_secret_placeholders(
        {
            "plugins": {
                "myplugin": {
                    "token": PLACEHOLDER,
                    "target": {"value": PLACEHOLDER},
                    "targets": [PLACEHOLDER],
                    "tokens": [PLACEHOLDER, "extra"],
                }
            }
        }
    )

    assert restored == {
        "plugins": {
            "myplugin": {
                "token": "literal",
                "tokens": ["${secret:OCTOPRINT_TEST_TOKEN}"],
            }
        }
    }
    assert PLACEHOLDER not in str(restored)


def test_writing_back_a_read_list_keeps_the_references(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {"tokens": ["${secret:OCTOPRINT_TEST_TOKEN}", "plain"]}
            }
        },
    )
    settings = _settings(tmp_path)

    settings.set(
        ["plugins", "myplugin", "tokens"],
        settings.get(["plugins", "myplugin", "tokens"]),
    )

    assert settings.config["plugins"]["myplugin"]["tokens"] == [
        "${secret:OCTOPRINT_TEST_TOKEN}",
        "plain",
    ]


def test_writing_back_a_changed_length_list_keeps_the_reference(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "top-secret")
    config_path = _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {"tokens": ["${secret:OCTOPRINT_TEST_TOKEN}", "plain"]}
            }
        },
    )
    settings = _settings(tmp_path)

    resolved = settings.get(["plugins", "myplugin", "tokens"])
    settings.set(["plugins", "myplugin", "tokens"], ["new"] + resolved + ["tail"])
    settings.save()

    assert settings.config["plugins"]["myplugin"]["tokens"] == [
        "new",
        "${secret:OCTOPRINT_TEST_TOKEN}",
        "plain",
        "tail",
    ]
    written = config_path.read_text(encoding="utf-8")
    assert "${secret:OCTOPRINT_TEST_TOKEN}" in written
    assert "top-secret" not in written


# ~~ parsing helpers


@pytest.mark.parametrize(
    "value, expected",
    [
        ("${FOO}", [("${FOO}", "FOO")]),
        ("${secret:FOO}", [("${secret:FOO}", "FOO")]),
        ("${secret:nested.key}", [("${secret:nested.key}", "nested.key")]),
        ("prefix ${FOO} suffix", [("${FOO}", "FOO")]),
        ("$${FOO}", []),
        ("${1} ${} ${not a name}", []),
        (
            "${FOO} and ${secret:BAR}",
            [("${FOO}", "FOO"), ("${secret:BAR}", "BAR")],
        ),
    ],
)
def test_split_reference(value, expected):
    references = [
        (reference.text, reference.name)
        for _, reference in split_reference(value)
        if reference is not None
    ]
    assert references == expected


def test_contains_reference():
    assert contains_reference("${FOO}")
    assert contains_reference("a ${secret:B} c")
    assert not contains_reference("plain")
    assert not contains_reference("$${FOO}")
    assert not contains_reference(42)


def test_implicit_references_are_ignored_when_disabled():
    assert not contains_reference("${HOME}", implicit=False)
    assert contains_reference("${secret:HOME}", implicit=False)
    assert split_reference("${HOME}", implicit=False) == [("${HOME}", None)]
    assert split_reference("$${HOME}", implicit=False) == [("$${HOME}", None)]
    assert split_reference("$${secret:HOME}", implicit=False) == [
        ("${secret:HOME}", None)
    ]


def test_unterminated_reference_stays_literal():
    assert split_reference("a ${FOO") == [("a ${FOO", None)]
    assert split_reference("a $${FOO") == [("a ${FOO", None)]


# ~~ file handling details


def test_a_changed_secrets_file_is_read_again(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "env")
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "first"})
    settings = _settings(tmp_path)

    monkeypatch.delenv("OCTOPRINT_TEST_TOKEN")
    assert settings.get(["plugins", "myplugin", "token"]) == "first"

    # the file is edited and a new read picks up the new value
    _write_secrets(tmp_path, {"token": "second"})
    assert settings.get(["plugins", "myplugin", "token"]) == "second"

    # and a removed file is not used any more either
    (tmp_path / "secrets.yaml").unlink()
    with pytest.raises(SecretResolutionError):
        settings.get(["plugins", "myplugin", "token"])


def test_boolean_entries_are_strings(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": True})

    assert _settings(tmp_path).get(["plugins", "myplugin", "token"]) == "true"


def test_secrets_file_must_be_a_mapping(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    (tmp_path / "secrets.yaml").write_text("- one\n- two\n", encoding="utf-8")
    if os.name == "posix":
        os.chmod(tmp_path / "secrets.yaml", 0o600)

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    assert "mapping of names to values" in str(excinfo.value)


def test_conversion_warnings_do_not_log_the_secret(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("OCTOPRINT_TEST_PORT", "not-a-number")
    _write_config(tmp_path, {"server": {"port": "${secret:OCTOPRINT_TEST_PORT}"}})
    settings = _settings(tmp_path)

    with caplog.at_level("WARNING"):
        assert settings.getInt(["server", "port"]) is None
        assert settings.getFloat(["server", "port"]) is None
        settings.setInt(["server", "port"], "still-not-a-number")
        settings.setFloat(["server", "port"], "still-not-a-number")

    assert "'server', 'port'" in caplog.text
    assert "not-a-number" not in caplog.text


def test_prevented_write_to_a_deprecated_path_does_not_log_the_secret(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "tok-4f19")
    _write_config(tmp_path, {})
    settings = _settings(tmp_path)
    settings.add_overlay(
        {"plugins": {"myplugin": {"token": "${secret:OCTOPRINT_TEST_TOKEN}"}}},
        key="legacy",
        deprecated="legacy overlay",
    )

    with caplog.at_level("WARNING"):
        settings.set(
            ["plugins", "myplugin", "token"],
            settings.get(["plugins", "myplugin", "token"]),
        )

    assert "deprecated settings path" in caplog.text
    assert "tok-4f19" not in caplog.text


def test_unreadable_secrets_file_names_the_file(tmp_path, monkeypatch):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "tok-4f19"})
    original_open = builtins.open

    def fail_open(file, *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and str(file).endswith("secrets.yaml"):
            raise PermissionError(13, "Permission denied")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fail_open)

    with pytest.raises(InvalidSettings) as excinfo:
        _settings(tmp_path)

    message = str(excinfo.value)
    assert "secrets.yaml" in message
    assert "cannot be read" in message


def test_secrets_file_uses_fstat_instead_of_a_separate_stat(tmp_path, monkeypatch):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "tok-4f19"})
    real_stat = os.stat

    def fail_stat(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and str(path).endswith("secrets.yaml"):
            raise AssertionError("secrets.yaml must be checked through its open fd")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", fail_stat)

    resolver = SecretsResolver(str(tmp_path / "config.yaml"))
    assert resolver.lookup("token") == ("tok-4f19", resolver.path)


def test_resolver_is_safe_under_concurrent_lookups_and_invalidations(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "tok-4f19"})
    resolver = SecretsResolver(str(tmp_path / "config.yaml"))
    errors = []
    barrier = threading.Barrier(8)

    def worker():
        try:
            barrier.wait(timeout=5)
            for _ in range(50):
                assert resolver.lookup("token")[0] == "tok-4f19"
                resolver.invalidate()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []


def test_permissions_are_warned_about_where_they_cannot_be_checked(
    tmp_path, monkeypatch, caplog
):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "${secret:token}"}}})
    _write_secrets(tmp_path, {"token": "tok-4f19"})
    monkeypatch.setattr(os, "name", "nt")

    resolver = SecretsResolver(str(tmp_path / "config.yaml"))
    with caplog.at_level("WARNING"):
        assert resolver.lookup("token") == ("tok-4f19", resolver.path)

    assert "permissions cannot be verified" in caplog.text
    assert "tok-4f19" not in caplog.text


# ~~ redacted trees


def test_apply_placeholders_walks_lists(tmp_path, monkeypatch):
    monkeypatch.setenv("OCTOPRINT_TEST_TOKEN", "tok-4f19")
    _write_config(
        tmp_path,
        {
            "plugins": {
                "myplugin": {"tokens": ["${secret:OCTOPRINT_TEST_TOKEN}", "plain"]}
            }
        },
    )
    settings = _settings(tmp_path)

    restored = settings.apply_secret_placeholders(
        {"plugins": {"myplugin": {"tokens": [PLACEHOLDER, "plain"]}}}
    )

    assert restored == {
        "plugins": {"myplugin": {"tokens": ["${secret:OCTOPRINT_TEST_TOKEN}", "plain"]}}
    }


def test_apply_placeholders_drops_a_marker_without_a_reference(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"token": "literal"}}})
    settings = _settings(tmp_path)

    restored = settings.apply_secret_placeholders(
        {"plugins": {"myplugin": {"token": PLACEHOLDER, "unknown": PLACEHOLDER}}}
    )

    assert restored == {"plugins": {"myplugin": {"token": "literal"}}}


def test_iter_references_reports_list_indexes(tmp_path):
    _write_config(tmp_path, {"plugins": {"myplugin": {"tokens": ["${secret:A}"]}}})
    resolver = SecretsResolver(str(tmp_path / "config.yaml"))

    references = [
        (path, reference.name)
        for path, reference in resolver.iter_references(
            {"plugins": {"myplugin": {"tokens": ["${secret:A}"]}}}
        )
    ]

    assert references == [
        (["plugins", "myplugin", "tokens", "0"], "A"),
    ]
