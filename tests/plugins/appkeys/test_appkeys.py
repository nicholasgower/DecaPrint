"""App key request/approval workflow, polling and persistence."""

import os
import time

import flask
import pytest
import werkzeug.exceptions

from octoprint.plugins.appkeys import (
    CUTOFF_TIME,
    ActiveKey,
    AppKeysPlugin,
    PendingDecision,
    ReadyDecision,
)


def _start_request(client, app_name="My App", user=None):
    payload = {"app": app_name}
    if user:
        payload["user"] = user
    response = client.post("/plugin/appkeys/request", json=payload)
    assert response.status_code == 201
    return response


def test_request_returns_token_and_redirect(client, plugin):
    response = _start_request(client)

    data = response.get_json()
    assert data["app_token"]
    assert data["app_token"] in data["auth_dialog"]
    assert response.headers["Location"].endswith(
        "/plugin/appkeys/request/" + data["app_token"]
    )
    plugin._plugin_manager.send_plugin_message.assert_called_once()
    message = plugin._plugin_manager.send_plugin_message.call_args[0][1]
    assert message["type"] == "request_access"
    assert message["app_name"] == "My App"


def test_request_with_user_appends_query(client):
    response = _start_request(client, user="alice")

    data = response.get_json()
    assert data["auth_dialog"].endswith("?user=alice")


def test_request_requires_json(client):
    assert (
        client.post(
            "/plugin/appkeys/request", data="null", content_type="application/json"
        ).status_code
        == 400
    )
    assert client.post("/plugin/appkeys/request", json={}).status_code == 400


def test_probe_returns_no_content(client):
    response = client.get("/plugin/appkeys/probe")

    assert response.status_code == 204


def test_auth_dialog_unknown_token_is_404(client, plugin, monkeypatch):
    monkeypatch.setattr(
        "octoprint.plugins.appkeys.current_user",
        type("U", (), {"get_name": lambda s: "admin"})(),
    )

    assert client.get("/plugin/appkeys/auth/unknown").status_code == 404


def test_polling_states_and_approval(client, plugin):
    response = _start_request(client)
    token = response.get_json()["app_token"]
    location = response.headers["Location"]

    pending = client.get(location)
    assert pending.status_code == 202
    assert pending.get_json()["message"] == "Awaiting decision"

    decision = plugin._get_pending_by_app_token(token)[0]
    assert plugin._set_decision(decision.user_token, True, "admin") is True

    approved = client.get(location)
    assert approved.status_code == 200
    api_key = approved.get_json()["api_key"]
    assert api_key

    assert client.get(location).status_code == 404
    assert plugin._api_keys_for_user("admin")[0].api_key == api_key


def test_denied_request_never_yields_key(client, plugin):
    response = _start_request(client)
    token = response.get_json()["app_token"]
    location = response.headers["Location"]
    decision = plugin._get_pending_by_app_token(token)[0]

    assert plugin._set_decision(decision.user_token, False, "admin") is True

    assert client.get(location).status_code == 404
    assert plugin._api_keys_for_user("admin") == []


def test_decision_for_other_user_is_rejected(plugin):
    app_token, user_token = plugin._add_pending_decision(
        "127.0.0.1", "My App", user_id="alice"
    )

    assert plugin._set_decision(user_token, True, "bob") is False
    assert len(plugin._get_pending_by_app_token(app_token)) == 1


def test_pending_requests_are_listed_for_user(plugin):
    plugin._add_pending_decision("127.0.0.1", "Any App")
    plugin._add_pending_decision("127.0.0.1", "Alice App", user_id="alice")
    plugin._add_pending_decision("127.0.0.1", "Bob App", user_id="bob")

    alice = plugin._get_pending_by_user_id("alice")
    names = sorted(pending.app_id for pending in alice)

    assert names == ["Alice App", "Any App"]


def test_stale_pending_requests_are_removed(plugin):
    app_token, _ = plugin._add_pending_decision("127.0.0.1", "My App")
    pending = plugin._get_pending_by_app_token(app_token)[0]
    pending.created = time.monotonic() - CUTOFF_TIME - 1

    assert plugin._get_pending_by_app_token(app_token) == []
    plugin._logger.info.assert_called()


def test_expire_pending_sends_end_request(plugin):
    app_token, user_token = plugin._add_pending_decision("127.0.0.1", "My App")

    plugin._expire_pending(user_token)

    assert plugin._get_pending_by_app_token(app_token) == []
    message = plugin._plugin_manager.send_plugin_message.call_args[0][1]
    assert message == {"type": "end_request", "user_token": user_token}


def test_expire_pending_unknown_token_does_not_send(plugin):
    plugin._expire_pending("does-not-exist")

    plugin._plugin_manager.send_plugin_message.assert_not_called()


def test_ready_decision_for_pending():
    pending = PendingDecision("app", "app-token", "user", "user-token", "127.0.0.1")

    ready = ReadyDecision.for_pending(pending, "another-user")

    assert ready.app_id == "app"
    assert ready.app_token == "app-token"
    assert ready.user_id == "another-user"
    assert "ReadyDecision" in repr(ready)


def test_active_key_external_hides_key_by_default():
    key = ActiveKey("app", "secret", "user")

    assert key.external() == {"app_id": "app", "user_id": "user"}
    assert key.external(incl_key=True) == {
        "app_id": "app",
        "user_id": "user",
        "api_key": "secret",
    }
    assert key.internal() == {"app_id": "app", "api_key": "secret"}
    assert (
        ActiveKey.for_internal({"app_id": "app", "api_key": "secret"}, "user").user_id
        == "user"
    )
    assert "ActiveKey" in repr(key)


def test_pending_decision_external_and_repr():
    pending = PendingDecision("app", "app-token", "user", "user-token", "1.2.3.4")

    assert pending.external() == {
        "app_id": "app",
        "user_id": "user",
        "user_token": "user-token",
        "remote_address": "1.2.3.4",
    }
    assert "PendingDecision" in repr(pending)


def test_add_api_key_is_idempotent_and_case_insensitive(plugin):
    first = plugin._add_api_key("admin", "My App")
    second = plugin._add_api_key("admin", "my app")

    assert first == second
    assert len(plugin._api_keys_for_user("admin")) == 1
    assert plugin._api_keys_for_user("admin")[0].app_id == "My App"


def test_api_keys_persist_to_disk_and_reload(plugin):
    key = plugin._add_api_key("admin", "My App")

    assert os.path.exists(plugin._key_path)
    with open(plugin._key_path, encoding="utf-8") as f:
        assert "My App" in f.read()

    other = AppKeysPlugin()
    other._key_path = plugin._key_path
    other._keys = plugin._keys.__class__(list)
    other._load_keys()

    assert other._api_key_for_user_and_app_id("admin", "my app").api_key == key


def test_load_keys_ignores_missing_file(plugin):
    plugin._key_path = "/does/not/exist/keys.yaml"

    plugin._load_keys()

    assert plugin._all_api_keys() == []


def test_delete_api_key(plugin):
    key = plugin._add_api_key("admin", "My App")

    plugin._delete_api_key(key)

    assert plugin._api_keys_for_user("admin") == []
    assert plugin._user_for_api_key(key) is None


def test_user_for_api_key(plugin):
    plugin._user_manager.add("admin")
    key = plugin._add_api_key("admin", "My App")

    user = plugin._user_for_api_key(key)

    assert user is plugin._user_manager.users["admin"]
    assert plugin._user_for_api_key("unknown") is None
    assert plugin.validate_api_key(key) is user


def test_api_key_lookup_helpers(plugin):
    first = plugin._add_api_key("admin", "App One")
    second = plugin._add_api_key("admin", "App Two")
    plugin._add_api_key("bob", "Bob App")

    assert plugin._api_key_for_user_and_app_id("admin", "app one").api_key == first
    assert plugin._api_key_for_user_and_app_id("admin", "missing") is None
    assert plugin._api_key_for_user_and_app_id("nobody", "app one") is None
    assert {key.api_key for key in plugin._all_api_keys()} == {
        first,
        second,
        plugin._api_key_for_user_and_app_id("bob", "Bob App").api_key,
    }


def test_get_decision_creates_key_and_removes_ready(plugin):
    app_token, user_token = plugin._add_pending_decision("127.0.0.1", "My App")
    plugin._set_decision(user_token, True, "admin")

    key = plugin._get_decision(app_token)

    assert key
    assert plugin._get_decision(app_token) is False
    assert plugin._api_keys_for_user("admin")[0].api_key == key


def test_on_api_get_lists_keys_and_pending(plugin, monkeypatch):
    import octoprint.plugins.appkeys as appkeys

    monkeypatch.setattr(
        appkeys, "current_user", type("U", (), {"get_name": lambda s: "admin"})()
    )
    monkeypatch.setattr(appkeys, "credentials_checked_recently", lambda: True)
    key = plugin._add_api_key("admin", "My App")
    plugin._add_pending_decision("127.0.0.1", "Pending App", user_id="admin")

    app = flask.Flask(__name__)
    with app.test_request_context("/?app=My%20App"):
        data = plugin.on_api_get(flask.request).get_json()

    assert data["key"] == {
        "app_id": "My App",
        "user_id": "admin",
        "api_key": key,
    }

    with app.test_request_context("/"):
        data = plugin.on_api_get(flask.request).get_json()

    assert data["keys"] == [{"app_id": "My App", "user_id": "admin"}]
    assert len(data["pending"]) == 1


def test_on_api_get_unknown_app_is_404(plugin, monkeypatch):
    import octoprint.plugins.appkeys as appkeys

    monkeypatch.setattr(
        appkeys, "current_user", type("U", (), {"get_name": lambda s: "admin"})()
    )
    app = flask.Flask(__name__)

    with app.test_request_context("/?app=Unknown"):
        with pytest.raises(werkzeug.exceptions.NotFound):
            plugin.on_api_get(flask.request)


def test_on_api_command_generate_and_revoke(plugin, monkeypatch):
    import octoprint.plugins.appkeys as appkeys

    monkeypatch.setattr(
        appkeys, "current_user", type("U", (), {"get_name": lambda s: "admin"})()
    )
    monkeypatch.setattr(appkeys, "ensure_credentials_checked_recently", lambda: None)
    monkeypatch.setattr(appkeys, "Permissions", _permissions())
    app = flask.Flask(__name__)

    with app.test_request_context("/"):
        generated = plugin.on_api_command("generate", {"app": "My App"})
        key = generated.get_json()["api_key"]
        assert key

        plugin.on_api_command("revoke", {"app": "my app"})

    assert plugin._api_keys_for_user("admin") == []


def _permissions():
    from unittest import mock

    permissions = mock.MagicMock()
    permissions.PLUGIN_APPKEYS_ADMIN.can.return_value = True
    permissions.PLUGIN_APPKEYS_GRANT.can.return_value = True
    return permissions


def test_api_commands_declaration():
    assert AppKeysPlugin().get_api_commands() == {"generate": ["app"], "revoke": []}


def test_additional_permissions():
    definitions = AppKeysPlugin().get_additional_permissions()

    assert {entry["key"] for entry in definitions} == {"ADMIN", "GRANT"}
    admin = next(entry for entry in definitions if entry["key"] == "ADMIN")
    assert admin["dangerous"] is True
