"""Tests for ``/api/connection``."""

from __future__ import annotations

V2 = {"X-OctoPrint-Api-Version": "2.0.0"}


def test_connection_state_pre_2_api(api_client):
    response = api_client.get("/api/connection")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["current"] == {
        "state": "Offline",
        "printerProfile": None,
        "port": None,
        "baudrate": None,
    }
    options = payload["options"]
    assert options["printerProfiles"] == [{"id": "_default", "name": "Default"}]
    assert options["printerProfilePreference"] == "_default"
    assert options["autoconnect"] is False


def test_connection_state_2_api(api_client):
    response = api_client.get("/api/connection", headers=V2)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["current"] == {
        "state": "Offline",
        "connector": None,
        "parameters": {},
        "capabilities": None,
        "profile": None,
    }
    connectors = payload["options"]["connectors"]
    assert connectors == [
        {
            "connector": "fake",
            "name": "Fake printer",
            "parameters": {"port": ["FAKE"], "baudrate": [115200]},
        }
    ]


def test_connection_options_hide_parameters_without_connection_permission(api_client):
    response = api_client.get("/api/connection", headers=V2, user="limited")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["options"]["connectors"][0]["parameters"] == {}
    assert payload["options"]["preferredConnector"]["parameters"] == {}


def test_connection_state_after_connect(api_client):
    response = api_client.post_json(
        "/api/connection", {"command": "connect", "connector": "fake"}, headers=V2
    )
    assert response.status_code == 204

    payload = api_client.get("/api/connection", headers=V2).get_json()
    assert payload["current"]["state"] == "Operational"
    assert payload["current"]["connector"] == "fake"
    assert payload["current"]["profile"] == "_default"
    assert payload["current"]["capabilities"] == {
        "job_on_hold": False,
        "temperature_offsets": True,
    }


def test_connect_requires_connector_for_2_api(api_client):
    response = api_client.post_json("/api/connection", {"command": "connect"}, headers=V2)

    assert response.status_code == 400
    assert 'required parameter "connector" is missing' in response.get_json()["error"]


def test_connect_rejects_unknown_connector(api_client):
    response = api_client.post_json(
        "/api/connection", {"command": "connect", "connector": "gadget"}, headers=V2
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == 'unknown connector: "gadget"'


def test_connect_rejects_non_dict_parameters(api_client):
    response = api_client.post_json(
        "/api/connection",
        {"command": "connect", "connector": "fake", "parameters": ["port"]},
        headers=V2,
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == '"parameters" must be a dictionary'


def test_connect_rejects_unknown_printer_profile(api_client):
    response = api_client.post_json(
        "/api/connection",
        {"command": "connect", "connector": "fake", "printerProfile": "missing"},
        headers=V2,
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "printerProfile is invalid"


def test_pre_2_connect_needs_the_serial_connector(api_client):
    """The pre 2.0 API always targets ``serial``; this app has no serial plugin."""
    response = api_client.post_json(
        "/api/connection", {"command": "connect", "port": "AUTO"}
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == 'unknown connector: "serial"'


def test_disconnect(api_client):
    api_client.post_json(
        "/api/connection", {"command": "connect", "connector": "fake"}, headers=V2
    )

    response = api_client.post_json(
        "/api/connection", {"command": "disconnect"}, headers=V2
    )
    assert response.status_code == 204
    assert api_client.application.printer.is_operational() is False

    payload = api_client.get("/api/connection", headers=V2).get_json()
    assert payload["current"]["state"] == "Offline"


def test_repair_and_fake_ack(api_client):
    api_client.post_json(
        "/api/connection", {"command": "connect", "connector": "fake"}, headers=V2
    )

    response = api_client.post_json("/api/connection", {"command": "repair"}, headers=V2)
    assert response.status_code == 204

    response = api_client.post_json(
        "/api/connection", {"command": "fake_ack"}, headers=V2
    )
    assert response.status_code == 204

    assert api_client.application.connector.repaired == 2


def test_unknown_connection_command(api_client):
    response = api_client.post_json("/api/connection", {"command": "teleport"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"


def test_connect_can_save_preferred_connection(api_client):
    settings = api_client.application.settings
    previous = settings.get(["printerConnection", "preferred"])
    autoconnect = settings.getBoolean(["printerConnection", "autoconnect"])
    try:
        response = api_client.post_json(
            "/api/connection",
            {
                "command": "connect",
                "connector": "fake",
                "printerProfile": "_default",
                "save": True,
                "autoconnect": True,
            },
            headers=V2,
        )

        assert response.status_code == 204
        assert settings.get(["printerConnection", "preferred", "connector"]) == "fake"
        assert settings.getBoolean(["printerConnection", "autoconnect"]) is True
    finally:
        settings.set(["printerConnection", "preferred"], previous)
        settings.setBoolean(["printerConnection", "autoconnect"], autoconnect)


def test_connect_requires_connection_permission(api_client):
    response = api_client.post_json(
        "/api/connection",
        {"command": "connect", "connector": "fake"},
        headers=V2,
        user="limited",
    )

    assert response.status_code == 403
