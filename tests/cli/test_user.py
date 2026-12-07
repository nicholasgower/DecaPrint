"""Tests for ``octoprint user``.

The commands are exercised against a real basedir and therefore a real
``FilebasedUserManager``, so the assertions also verify what ended up in
``users.yaml``.
"""

import os

import pytest
import yaml


def _users(cli_basedir):
    path = os.path.join(cli_basedir, "users.yaml")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_user_list_empty(invoke):
    result = invoke(["user", "list"])

    assert result.exit_code == 0
    assert "0 users registered in the system:" in result.output


def test_user_add_and_list(invoke, cli_basedir):
    result = invoke(["user", "add", "alice", "--password", "secret"])

    assert result.exit_code == 0
    assert "User created:" in result.output
    assert "alice" in result.output
    assert _users(cli_basedir)["alice"]["active"] is True

    result = invoke(["user", "list"])

    assert result.exit_code == 0
    assert "1 users registered in the system:" in result.output
    assert "alice" in result.output


def test_user_add_groups(invoke, cli_basedir):
    result = invoke(["user", "add", "operator", "--password", "secret", "-g", "users"])

    assert result.exit_code == 0
    assert "users" in result.output
    assert _users(cli_basedir)["operator"]["groups"] == ["users"]


def test_user_add_admin(invoke, cli_basedir):
    result = invoke(["user", "add", "admin", "--password", "secret", "--admin"])

    assert result.exit_code == 0
    assert "admins" in result.output
    assert "admins" in _users(cli_basedir)["admin"]["groups"]


@pytest.mark.xfail(
    strict=True,
    reason="click provides --group as a tuple, so add_user_command crashes when "
    "--admin appends to a non-empty tuple",
)
def test_user_add_admin_with_explicit_groups(invoke):
    result = invoke(
        ["user", "add", "admin", "--password", "secret", "--admin", "-g", "users"]
    )

    assert result.exit_code == 0


def test_user_add_duplicate_reports_error(invoke):
    invoke(["user", "add", "alice", "--password", "secret"])

    result = invoke(["user", "add", "alice", "--password", "other"])

    assert "A user with the name alice does already exist!" in result.output


@pytest.mark.xfail(
    strict=True,
    reason="a duplicate user is reported on stderr but the command still exits 0",
)
def test_user_add_duplicate_exits_nonzero(invoke):
    invoke(["user", "add", "alice", "--password", "secret"])

    result = invoke(["user", "add", "alice", "--password", "other"])

    assert result.exit_code != 0


def test_user_add_invalid_username(invoke):
    result = invoke(["user", "add", " alice", "--password", "secret"])

    assert result.exit_code == 0
    assert "The username ' alice' is invalid!" in result.output


def test_user_add_without_username_fails(invoke):
    result = invoke(["user", "add", "--password", "secret"])

    assert result.exit_code == 2
    assert "Missing argument 'USERNAME'" in result.output


def test_user_password_change_updates_hash(invoke, cli_basedir):
    invoke(["user", "add", "alice", "--password", "secret"])
    old_hash = _users(cli_basedir)["alice"]["password"]

    result = invoke(["user", "password", "alice", "--password", "newsecret"])

    assert result.exit_code == 0
    assert "Password changed for user alice." in result.output
    new_hash = _users(cli_basedir)["alice"]["password"]
    assert new_hash != old_hash
    assert "newsecret" not in new_hash


def test_user_password_unknown_user(invoke):
    result = invoke(["user", "password", "bob", "--password", "secret"])

    assert result.exit_code == 0
    assert "User bob does not exist!" in result.output


def test_user_deactivate_and_activate(invoke, cli_basedir):
    invoke(["user", "add", "alice", "--password", "secret"])

    result = invoke(["user", "deactivate", "alice"])

    assert result.exit_code == 0
    assert "User alice deactivated." in result.output
    assert "active: False" in result.output
    assert _users(cli_basedir)["alice"]["active"] is False

    result = invoke(["user", "activate", "alice"])

    assert result.exit_code == 0
    assert "User alice activated." in result.output
    assert "active: True" in result.output
    assert _users(cli_basedir)["alice"]["active"] is True


def test_user_remove_requires_confirmation(invoke):
    invoke(["user", "add", "alice", "--password", "secret"])

    result = invoke(["user", "remove", "alice"], input="no\n")

    assert result.exit_code == 0
    assert "User alice not removed." in result.output

    result = invoke(["user", "list"])

    assert "1 users registered in the system:" in result.output


def test_user_remove_confirmed(invoke):
    invoke(["user", "add", "alice", "--password", "secret"])

    result = invoke(["user", "remove", "alice"], input="yes\n")

    assert result.exit_code == 0
    assert "User alice removed." in result.output

    result = invoke(["user", "list"])

    assert "0 users registered in the system:" in result.output


@pytest.mark.xfail(
    strict=True,
    reason="removing an unknown user raises UnknownUser instead of reporting an error",
)
def test_user_remove_unknown_user_reports_error(invoke):
    result = invoke(["user", "remove", "bob"], input="yes\n")

    assert "does not exist" in result.output
