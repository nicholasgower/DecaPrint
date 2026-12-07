"""Tests for ``/api/access`` (users, groups, permissions)."""

from __future__ import annotations

import pytest


@pytest.fixture
def temp_user(api_client):
    """Create users through the API and delete them again afterwards."""
    created = []

    def make(name, **attributes):
        payload = {"name": name, "password": "secret-password", "active": True}
        payload.update(attributes)

        response = api_client.post_json("/api/access/users", payload)
        assert response.status_code == 200, response.get_json()
        created.append(name)
        return payload

    yield make

    for name in created:
        api_client.delete(f"/api/access/users/{name}")


@pytest.fixture
def temp_group(api_client):
    created = []

    def make(key, **attributes):
        payload = {
            "key": key,
            "name": key.title(),
            "permissions": ["STATUS"],
            "subgroups": [],
        }
        payload.update(attributes)

        response = api_client.post_json("/api/access/groups", payload)
        assert response.status_code == 200, response.get_json()
        created.append(key)
        return payload

    yield make

    for key in created:
        api_client.delete(f"/api/access/groups/{key}")


def _users(api_client):
    response = api_client.get("/api/access/users")
    assert response.status_code == 200
    return {user["name"]: user for user in response.get_json()["users"]}


def test_permissions_are_public(api_client):
    response = api_client.get("/api/access/permissions", user=None)

    assert response.status_code == 200
    keys = {permission["key"] for permission in response.get_json()["permissions"]}
    assert {"STATUS", "ADMIN", "FILES_UPLOAD", "CONNECTION"} <= keys


def test_list_users(api_client):
    users = _users(api_client)

    assert {"admin", "limited", "nobody"} <= set(users)
    assert users["admin"]["groups"] == ["admins"]
    assert users["admin"]["apikey"] == "test-admin-api-key"
    assert users["nobody"]["permissions"] == []


def test_add_update_and_delete_user(api_client, temp_user):
    temp_user("print-operator", permissions=["STATUS"])

    users = _users(api_client)
    assert "print-operator" in users
    assert users["print-operator"]["permissions"] == ["STATUS"]

    response = api_client.put(
        "/api/access/users/print-operator",
        json={"permissions": ["STATUS", "FILES_LIST"], "active": False},
    )
    assert response.status_code == 200

    user = api_client.get("/api/access/users/print-operator").get_json()
    assert set(user["permissions"]) == {"STATUS", "FILES_LIST"}
    assert user["active"] is False

    response = api_client.delete("/api/access/users/print-operator")
    assert response.status_code == 200
    assert "print-operator" not in _users(api_client)
    assert api_client.get("/api/access/users/print-operator").status_code == 404


def test_add_user_validation(api_client):
    for payload, message in (
        ({"password": "pw", "active": True}, "name is missing"),
        ({"name": "x", "active": True}, "password is missing"),
        ({"name": "x", "password": "pw"}, "active is missing"),
    ):
        response = api_client.post_json("/api/access/users", payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == message


def test_add_duplicate_user(api_client):
    response = api_client.post_json(
        "/api/access/users",
        {"name": "admin", "password": "pw", "active": True},
    )

    assert response.status_code == 409


def test_update_unknown_user(api_client):
    response = api_client.put("/api/access/users/ghost", json={})

    assert response.status_code == 404


def test_cannot_delete_yourself(api_client):
    response = api_client.delete("/api/access/users/admin")

    assert response.status_code == 400
    assert response.get_json()["error"] == "You cannot delete yourself"


def test_delete_unknown_user(api_client):
    response = api_client.delete("/api/access/users/ghost")

    assert response.status_code == 404


def test_user_can_read_own_record(api_client):
    response = api_client.get("/api/access/users/limited", user="limited")

    assert response.status_code == 200
    assert response.get_json()["name"] == "limited"


def test_user_cannot_read_other_record(api_client):
    response = api_client.get("/api/access/users/admin", user="limited")

    assert response.status_code == 403


def test_change_own_password_requires_current_password(api_client, temp_user):
    temp_user("password-user")

    response = api_client.put(
        "/api/access/users/password-user/password",
        json={"password": "new-password", "current": "wrong"},
        user=None,
    )
    assert response.status_code == 403

    response = api_client.put(
        "/api/access/users/password-user/password",
        json={"password": "new-password", "current": "secret-password"},
        user=None,
    )
    assert response.status_code == 403

    # as the user herself, with the correct current password
    login_client = api_client.application.app.test_client()
    login = login_client.post(
        "/api/login",
        json={"user": "password-user", "pass": "secret-password"},
    )
    assert login.status_code == 200

    response = login_client.put(
        "/api/access/users/password-user/password",
        json={"password": "new-password", "current": "secret-password"},
    )
    assert response.status_code == 200

    fresh_client = api_client.application.app.test_client()
    login = fresh_client.post(
        "/api/login",
        json={"user": "password-user", "pass": "new-password"},
    )
    assert login.status_code == 200


def test_password_change_without_password_is_rejected(api_client, temp_user):
    temp_user("password-user")

    response = api_client.put("/api/access/users/password-user/password", json={})

    assert response.status_code == 400
    assert response.get_json()["error"] == "new password is missing"


def test_api_key_lifecycle(api_client, temp_user):
    temp_user("api-user")

    response = api_client.post("/api/access/users/api-user/apikey")
    assert response.status_code == 200
    apikey = response.get_json()["apikey"]
    assert apikey

    current = api_client.get("/api/currentuser", headers={"X-Api-Key": apikey})
    assert current.status_code == 200
    assert current.get_json()["name"] == "api-user"

    response = api_client.delete("/api/access/users/api-user/apikey")
    assert response.status_code == 200

    current = api_client.get("/api/currentuser", headers={"X-Api-Key": apikey})
    assert current.get_json()["name"] != "api-user"


def test_user_settings(api_client, temp_user):
    temp_user("settings-user")

    response = api_client.patch(
        "/api/access/users/settings-user/settings", json={"speed": 1.5}
    )
    assert response.status_code == 200

    response = api_client.get("/api/access/users/settings-user/settings")
    assert response.status_code == 200
    assert response.get_json() == {"speed": 1.5}

    response = api_client.get("/api/access/users/ghost/settings")
    assert response.status_code == 404


def test_groups_crud(api_client, temp_group):
    temp_group("operators")

    groups = api_client.get("/api/access/groups").get_json()["groups"]
    keys = {group["key"] for group in groups}
    assert {"admins", "operators"} <= keys

    response = api_client.get("/api/access/groups/operators")
    assert response.status_code == 200
    assert response.get_json()["key"] == "operators"

    response = api_client.put(
        "/api/access/groups/operators", json={"permissions": ["STATUS", "CONTROL"]}
    )
    assert response.status_code == 200
    assert set(response.get_json()) == {"groups"}

    group = api_client.get("/api/access/groups/operators").get_json()
    assert set(group["permissions"]) == {"STATUS", "CONTROL"}

    response = api_client.delete("/api/access/groups/operators")
    assert response.status_code == 200
    assert api_client.get("/api/access/groups/operators").status_code == 404


def test_group_validation(api_client):
    for payload, message in (
        ({"name": "X", "permissions": [], "subgroups": []}, "key is missing"),
        ({"key": "g", "permissions": [], "subgroups": []}, "name is missing"),
        ({"key": "g", "name": "X", "subgroups": []}, "permissions are missing"),
        ({"key": "g", "name": "X", "permissions": []}, "subgroups are missing"),
    ):
        response = api_client.post_json("/api/access/groups", payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == message


def test_group_delete_protection(api_client):
    response = api_client.delete("/api/access/groups/admins")

    assert response.status_code == 403

    response = api_client.delete("/api/access/groups/ghost")
    assert response.status_code == 404

    response = api_client.put("/api/access/groups/ghost", json={})
    assert response.status_code == 404


def test_current_user_endpoint(api_client):
    response = api_client.get("/api/currentuser")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["name"] == "admin"
    assert "ADMIN" in payload["permissions"]
    assert payload["groups"] == ["admins"]

    response = api_client.get("/api/currentuser", user=None)
    assert response.status_code == 200
    anonymous = response.get_json()
    assert anonymous["name"] is None
    assert anonymous["permissions"] == []
    assert anonymous["groups"] == ["guests"]
