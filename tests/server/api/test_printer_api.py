"""Tests for ``/api/printer`` and its command endpoints."""

from __future__ import annotations


def _printer(api_client, **params):
    response = api_client.get("/api/printer", **params)
    assert response.status_code == 200
    return response.get_json()


def test_printer_state_requires_connection(api_client):
    response = api_client.get("/api/printer")

    assert response.status_code == 409
    assert response.get_json()["error"] == "Printer is not operational"


def test_printer_state(api_client, connected):
    payload = _printer(api_client)

    assert payload["state"]["text"] == "Operational"
    assert payload["state"]["flags"]["operational"] is True
    assert payload["state"]["flags"]["printing"] is False
    assert payload["state"]["error"] is None
    assert payload["temperature"] == {}
    assert payload["sd"] == {"ready": False}


def test_printer_state_excludes(api_client, connected):
    payload = _printer(api_client, query_string={"exclude": "state"})
    assert "state" not in payload

    payload = _printer(
        api_client,
        query_string={"exclude": "state,temperature,storage,sd,sensors"},
    )
    assert payload == {}


def test_printer_state_storage_key_for_api_2(api_client, connected, v2):
    payload = _printer(api_client, headers=v2)

    assert "storage" in payload
    assert "sd" not in payload


def test_printer_state_sensors_empty_by_default(api_client, connected):
    payload = _printer(api_client)

    assert payload["sensors"] == {}


def test_printer_state_exposes_published_sensors(api_client, connected):
    api_client.application.printer.set_sensors(
        {
            "enclosure": {
                "value": 41.2,
                "type": "humidity",
                "unit": "%",
                "label": "Enclosure humidity",
            }
        }
    )

    payload = _printer(api_client)

    assert payload["sensors"] == {
        "enclosure": {
            "value": 41.2,
            "type": "humidity",
            "unit": "%",
            "label": "Enclosure humidity",
        }
    }
    assert payload["temperature"] == {}


def test_printer_state_sensors_exclude(api_client, connected):
    payload = _printer(api_client, query_string={"exclude": "sensors"})
    assert "sensors" not in payload

    payload = _printer(api_client, query_string={"exclude": "state"})
    assert payload["sensors"] == {}


def test_printer_state_sensors_in_both_api_versions(api_client, connected, v2):
    assert _printer(api_client, headers=v2)["sensors"] == {}
    assert _printer(api_client)["sensors"] == {}


def test_tool_commands(api_client, connected):
    response = api_client.post_json(
        "/api/printer/tool", {"command": "select", "tool": "tool1"}
    )
    assert response.status_code == 204
    assert connected.tool == "tool1"

    response = api_client.post_json(
        "/api/printer/tool",
        {"command": "target", "targets": {"tool0": 200}},
    )
    assert response.status_code == 204
    assert connected.temperatures == {"tool0": 200}

    response = api_client.post_json(
        "/api/printer/tool",
        {"command": "target", "targets": {"tool0": 210}},
    )
    assert response.status_code == 204
    assert connected.temperatures == {"tool0": 210}


def test_tool_command_validation(api_client, connected):
    response = api_client.post_json(
        "/api/printer/tool", {"command": "select", "tool": "nope"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "tool is invalid"

    response = api_client.post_json(
        "/api/printer/tool", {"command": "target", "targets": {"nope": 200}}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "targets contains invalid tool"

    response = api_client.post_json(
        "/api/printer/tool", {"command": "target", "targets": {"tool0": "hot"}}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "targets contains invalid value"


def test_tool_offset(api_client, connected):
    response = api_client.post_json(
        "/api/printer/tool", {"command": "offset", "offsets": {"tool0": 5}}
    )
    assert response.status_code == 204
    assert connected.temperature_offsets == {"tool0": 5}

    response = api_client.post_json(
        "/api/printer/tool", {"command": "offset", "offsets": {"tool0": 60}}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "offsets contains invalid value"


def test_tool_extrude_and_flowrate(api_client, connected):
    response = api_client.post_json(
        "/api/printer/tool",
        {"command": "extrude", "amount": 10, "speed": 100},
    )
    assert response.status_code == 204
    assert connected.extrusions == [{"amount": 10, "speed": 100}]

    response = api_client.post_json(
        "/api/printer/tool", {"command": "extrude", "amount": "lots"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "amount is invalid"

    response = api_client.post_json(
        "/api/printer/tool", {"command": "flowrate", "factor": 90}
    )
    assert response.status_code == 204
    assert connected.flow_rates == [90]

    response = api_client.post_json(
        "/api/printer/tool", {"command": "flowrate", "factor": "fast"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "factor is invalid"


def test_tool_state(api_client, connected):
    response = api_client.get("/api/printer/tool")

    assert response.status_code == 200
    assert response.get_json() == {}


def test_tool_temperature_history_limit(api_client, connected):
    response = api_client.get("/api/printer/tool?history=true&limit=1")

    assert response.status_code == 200
    history = response.get_json()["history"]
    # the fixture adds one entry on every disconnect, and limit caps the list
    assert len(history) == 1
    assert isinstance(history[0], dict)


def test_printhead_commands(api_client, connected):
    response = api_client.post_json(
        "/api/printer/printhead", {"command": "jog", "x": 10, "y": 5, "speed": 3000}
    )
    assert response.status_code == 204
    assert connected.jogs == [
        {"axes": {"x": 10, "y": 5}, "relative": True, "speed": 3000}
    ]

    response = api_client.post_json(
        "/api/printer/printhead", {"command": "jog", "x": 10, "absolute": True}
    )
    assert response.status_code == 204
    assert connected.jogs[-1]["relative"] is False

    response = api_client.post_json(
        "/api/printer/printhead", {"command": "home", "axes": ["x", "y"]}
    )
    assert response.status_code == 204
    assert connected.homed == [["x", "y"]]

    response = api_client.post_json(
        "/api/printer/printhead", {"command": "feedrate", "factor": 50}
    )
    assert response.status_code == 204
    assert connected.feed_rates == [50]


def test_printhead_validation(api_client, connected):
    response = api_client.post_json(
        "/api/printer/printhead", {"command": "jog", "x": "left"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "axis value is invalid"

    response = api_client.post_json(
        "/api/printer/printhead", {"command": "home", "axes": ["w"]}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "axis is invalid"

    response = api_client.post_json(
        "/api/printer/printhead", {"command": "feedrate", "factor": "fast"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "factor is invalid"


def test_gcode_command(api_client, connected):
    response = api_client.post_json("/api/printer/command", {"command": "M115"})
    assert response.status_code == 204
    assert connected.commands_sent == ["M115"]

    response = api_client.post_json(
        "/api/printer/command", {"commands": ["M114", "M105"]}
    )
    assert response.status_code == 204
    assert connected.commands_sent == ["M115", "M114", "M105"]


def test_gcode_command_validation(api_client, connected):
    response = api_client.post_json("/api/printer/command", {})
    assert response.status_code == 400
    assert "Need one of" in response.get_json()["error"]

    response = api_client.post_json(
        "/api/printer/command", {"command": "M115", "commands": ["M114"]}
    )
    assert response.status_code == 400
    assert "mutually exclusive" in response.get_json()["error"]

    response = api_client.post_json(
        "/api/printer/command", {"command": "M115", "script": "cancel"}
    )
    assert response.status_code == 400
    assert "mutually exclusive" in response.get_json()["error"]

    response = api_client.post_json("/api/printer/command", {"commands": "M114"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "commands is invalid"


def test_unknown_script_is_404(api_client, connected):
    response = api_client.post_json("/api/printer/command", {"script": "does_not_exist"})

    assert response.status_code == 404
    assert response.get_json()["error"] == "Unknown script"


def test_custom_controls(api_client, connected):
    response = api_client.get("/api/printer/command/custom")

    assert response.status_code == 200
    assert response.get_json() == {"controls": []}


def test_heated_bed(api_client, connected):
    response = api_client.get("/api/printer/bed")
    assert response.status_code == 200
    assert response.get_json() == {}

    response = api_client.post_json(
        "/api/printer/bed", {"command": "target", "target": 60}
    )
    assert response.status_code == 204
    assert connected.temperatures == {"bed": 60}

    response = api_client.post_json(
        "/api/printer/bed", {"command": "offset", "offset": 10}
    )
    assert response.status_code == 204
    assert connected.temperature_offsets == {"bed": 10}


def test_heated_bed_validation(api_client, connected):
    response = api_client.post_json(
        "/api/printer/bed", {"command": "target", "target": "hot"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "target is invalid"

    response = api_client.post_json(
        "/api/printer/bed", {"command": "offset", "offset": 60}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "offset is invalid"


def test_chamber_without_heated_chamber(api_client, connected):
    response = api_client.get("/api/printer/chamber")

    assert response.status_code == 409
    assert response.get_json()["error"] == "Printer does not have a heated chamber"


def test_storage(api_client, connected):
    response = api_client.get("/api/printer/sd")
    assert response.status_code == 200
    assert response.get_json() == {"ready": False}

    response = api_client.post_json("/api/printer/sd", {"command": "init"})
    assert response.status_code == 204

    response = api_client.get("/api/printer/storage")
    assert response.status_code == 200
    assert response.get_json() == {"ready": False}

    response = api_client.post_json("/api/printer/storage", {"command": "release"})
    assert response.status_code == 204


def test_storage_can_be_disabled(api_client, connected):
    settings = api_client.application.settings
    settings.setBoolean(["feature", "sdSupport"], False)
    try:
        response = api_client.get("/api/printer/sd")
        assert response.status_code == 404
        assert "disabled" in response.get_json()["error"]

        response = api_client.post_json("/api/printer/sd", {"command": "init"})
        assert response.status_code == 404
    finally:
        settings.setBoolean(["feature", "sdSupport"], True)


def test_storage_command_validation(api_client, connected):
    response = api_client.post_json("/api/printer/sd", {"command": "bogus"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"


def test_last_error_is_empty(api_client):
    response = api_client.get("/api/printer/error")

    assert response.status_code == 200
    assert response.get_json() == {"error": "", "reason": ""}


def test_commands_need_control_permission(api_client, connected):
    response = api_client.post_json(
        "/api/printer/tool",
        {"command": "target", "targets": {"tool0": 200}},
        user="limited",
    )

    assert response.status_code == 403
