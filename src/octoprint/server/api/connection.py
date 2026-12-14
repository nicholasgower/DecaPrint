__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

from flask import abort, jsonify, request

from octoprint.access.permissions import Permissions
from octoprint.printer.connection import ConnectedPrinter
from octoprint.schema import BaseModel
from octoprint.server import NO_CONTENT, printerProfileManager
from octoprint.server.api import api
from octoprint.server.util.flask import (
    api_version_matches,
    api_versioned,
    get_json_command_from_request,
    no_firstrun_access,
)
from octoprint.server.util.printer_resolution import (
    UnknownPrinterError,
    abort_unknown_printer,
    check_printer_permission,
    resolve_from_request,
    stamp_printer_id,
)
from octoprint.settings import settings, valid_boolean_trues

## Schema


class CurrentConnectionState(BaseModel):
    state: str
    connector: str | None
    parameters: dict | None
    capabilities: dict | None
    profile: str | None


class AvailablePrinterProfile(BaseModel):
    id: str
    name: str


class AvailableConnector(BaseModel):
    connector: str
    name: str
    parameters: dict


class PreferredConnectorSettings(BaseModel):
    connector: str
    parameters: dict


class ConnectionOptions(BaseModel):
    connectors: list[AvailableConnector]
    profiles: list[AvailablePrinterProfile]

    preferredConnector: PreferredConnectorSettings | None
    preferredProfile: str | None
    autoconnect: bool = False


class ConnectionStateResponse(BaseModel):
    current: CurrentConnectionState
    options: ConnectionOptions


# pre 2.0.0


class CurrentConnectionState_pre_2_0_0(BaseModel):
    state: str
    printerProfile: str | None
    port: str | None
    baudrate: int | None


class ConnectionOptions_pre_2_0_0(BaseModel):
    ports: list[str]
    baudrates: list[int]
    printerProfiles: list[AvailablePrinterProfile]

    portPreference: str | None
    baudratePreference: int | None
    printerProfilePreference: str | None

    autoconnect: bool


class ConnectionStateResponse_pre_2_0_0(BaseModel):
    current: CurrentConnectionState_pre_2_0_0
    options: ConnectionOptions_pre_2_0_0


## API


@api.route("/connection", methods=["GET"])
@api_versioned
@Permissions.STATUS.require(403)
def connectionState():  # pre 2.0.0
    try:
        target, target_id, explicit = resolve_from_request(request)
    except UnknownPrinterError:
        return abort_unknown_printer()
    check_printer_permission(Permissions.STATUS, target_id)
    connection_state = target.connection_state
    connection_state.pop("printer_id", None)

    state = connection_state.pop("state")
    profile = connection_state.pop("profile", None)

    data = ConnectionStateResponse_pre_2_0_0(
        current=CurrentConnectionState_pre_2_0_0(
            state=state,
            printerProfile=profile.get("id", None) if profile else None,
            port=connection_state.get("port", None) or None,
            baudrate=connection_state.get("baudrate", None) or None,
        ),
        options=_get_options(target_id),
    )

    payload = data.model_dump()
    stamp_printer_id(payload["current"], target_id, explicit=explicit)
    return jsonify(payload)


@connectionState.version(">=2.0.0")
@Permissions.STATUS.require(403)
def connectionState_2_0_0():  # 2.0.0+
    try:
        target, target_id, explicit = resolve_from_request(request)
    except UnknownPrinterError:
        return abort_unknown_printer()
    check_printer_permission(Permissions.STATUS, target_id)
    connection_state = target.connection_state
    connection_state.pop("printer_id", None)

    connector = connection_state.pop("connector", None)
    profile = connection_state.pop("profile", None)
    capabilities = connection_state.pop("printer_capabilities", None)
    state = connection_state.pop("state", "Unknown")

    data = ConnectionStateResponse(
        current=CurrentConnectionState(
            state=state,
            connector=connector,
            parameters=connection_state if Permissions.CONNECTION.can() else {},
            capabilities=capabilities,
            profile=profile.get("id") if profile else None,
        ),
        options=_get_options_2_0_0(target_id),
    )

    payload = data.model_dump()
    stamp_printer_id(payload["current"], target_id, explicit=explicit)
    return jsonify(payload)


@api.route("/connection", methods=["POST"])
@no_firstrun_access
@Permissions.CONNECTION.require(403)
def connectionCommand():
    valid_commands = {"connect": [], "disconnect": [], "repair": [], "fake_ack": []}

    command, data, response = get_json_command_from_request(request, valid_commands)
    if response is not None:
        return response

    try:
        target, target_id, _explicit = resolve_from_request(request, data=data)
    except UnknownPrinterError:
        return abort_unknown_printer()
    check_printer_permission(Permissions.CONNECTION, target_id)

    if command == "connect":
        parameters = {}
        printerProfile = None

        if api_version_matches(">=2.0.0"):  # 2.0.0
            if "connector" not in data:
                abort(400, description='required parameter "connector" is missing')

            connector_name = data["connector"]
            connector = ConnectedPrinter.find(connector_name)
            if not connector:
                abort(400, description=f'unknown connector: "{connector_name}"')

            if "parameters" in data:
                parameters = data["parameters"]
                if not isinstance(parameters, dict):
                    abort(400, description='"parameters" must be a dictionary')

        else:  # pre 2.0.0
            connector_name = "serial"
            connector = ConnectedPrinter.find(connector_name)
            if connector is None:
                abort(400, description=f'unknown connector: "{connector_name}"')

            connection_options = connector.connection_options()

            valid_ports = set(connection_options.get("port", []))
            # stable identifiers (e.g. usb:VID:PID) are valid ports too
            valid_ports.update(
                descriptor["id"]
                for descriptor in connection_options.get("portDescriptors", [])
                if descriptor.get("id")
            )

            if "port" in data:
                port = data["port"]
                if port not in valid_ports and port != "AUTO":
                    abort(400, description="port is invalid")
                parameters["port"] = port

            if "baudrate" in data:
                baudrate = data["baudrate"]
                if baudrate not in connection_options["baudrate"] and baudrate != 0:
                    abort(400, description="baudrate is invalid")
                parameters["baudrate"] = baudrate

        if "printerProfile" in data:
            printerProfile = data["printerProfile"]
            if not printerProfileManager.exists(printerProfile):
                abort(400, description="printerProfile is invalid")

        # check if our connection preconditions are met
        if not connector.connection_preconditions_met(parameters):
            abort(
                412,
                description=f"Preconditions for connecting to {connector_name} weren't met by provided parameters",
            )

        # check if we also need to update the settings
        settings_dirty = False

        if "save" in data and data["save"] in valid_boolean_trues:
            if target_id == "default":
                settings().set(
                    ["printerConnection", "preferred", "connector"], connector_name
                )
                settings().set(
                    ["printerConnection", "preferred", "parameters"], parameters
                )
                printerProfileManager.set_default(printerProfile)

                if "autoconnect" in data:
                    settings().setBoolean(
                        ["printerConnection", "autoconnect"], data["autoconnect"]
                    )
            else:
                # force=True: nested paths under the empty-defaults printers
                # dict do not exist in the defaults, and Settings.set would
                # otherwise silently skip creating them
                settings().set(
                    ["printers", target_id, "connection", "preferred", "connector"],
                    connector_name,
                    force=True,
                )
                settings().set(
                    ["printers", target_id, "connection", "preferred", "parameters"],
                    parameters,
                    force=True,
                )
                if printerProfile is not None:
                    settings().set(
                        ["printers", target_id, "printerProfile"],
                        printerProfile,
                        force=True,
                    )
                if "autoconnect" in data:
                    settings().setBoolean(
                        ["printers", target_id, "autoconnect"],
                        data["autoconnect"],
                        force=True,
                    )
                    settings().setBoolean(
                        ["printers", target_id, "connection", "autoconnect"],
                        data["autoconnect"],
                        force=True,
                    )

            settings_dirty = True

        if settings_dirty:
            settings().save()

        # connect
        target.connect(
            connector=connector_name, parameters=parameters, profile=printerProfile
        )

    elif command == "disconnect":
        target.disconnect()

    elif command == "repair" or command == "fake_ack":
        target.repair_communication()

    return NO_CONTENT


def _preferred_for(target_id):
    if target_id and target_id != "default":
        config = settings().get(["printers", target_id]) or {}
        connection = config.get("connection") or {}
        preferred = connection.get("preferred") or {}
        return preferred.get("connector") or "serial", preferred.get("parameters") or {}
    return (
        settings().get(["printerConnection", "preferred", "connector"]),
        settings().get(["printerConnection", "preferred", "parameters"]),
    )


def _autoconnect_for(target_id):
    if target_id and target_id != "default":
        config = settings().get(["printers", target_id]) or {}
        autoconnect = config.get("autoconnect")
        if autoconnect is None:
            autoconnect = (config.get("connection") or {}).get("autoconnect", False)
        return bool(autoconnect)
    return settings().getBoolean(["printerConnection", "autoconnect"])


def _preferred_profile_for(target_id, default_profile):
    if target_id and target_id != "default":
        config = settings().get(["printers", target_id]) or {}
        assigned = config.get("printerProfile")
        if assigned:
            return assigned
    return default_profile["id"] if "id" in default_profile else None


def _get_options_2_0_0(target_id="default") -> ConnectionOptions:  # 2.0.0+
    connector_options = ConnectedPrinter.all()
    profile_options = printerProfileManager.get_all()
    default_profile = printerProfileManager.get_default()

    preferred_connection_connector, preferred_connection_params = _preferred_for(
        target_id
    )

    return ConnectionOptions(
        connectors=[
            AvailableConnector(
                connector=connector.connector,
                name=connector.name,
                parameters=connector.connection_options()
                if Permissions.CONNECTION.can()
                else {},
            )
            for connector in connector_options
        ],
        profiles=[
            AvailablePrinterProfile(
                id=printer_profile["id"],
                name=printer_profile.get("name", printer_profile["id"]),
            )
            for printer_profile in profile_options.values()
            if "id" in printer_profile
        ],
        preferredConnector=PreferredConnectorSettings(
            connector=preferred_connection_connector,
            parameters=preferred_connection_params
            if Permissions.CONNECTION.can()
            else {},
        ),
        preferredProfile=_preferred_profile_for(target_id, default_profile),
        autoconnect=_autoconnect_for(target_id),
    )


def _get_options(target_id="default") -> ConnectionOptions_pre_2_0_0:  # pre 2.0.0
    profile_options = printerProfileManager.get_all()
    default_profile = printerProfileManager.get_default()

    # we only support the serial connector here
    serial_connector = ConnectedPrinter.find("serial")
    if serial_connector:
        connection_options = serial_connector.connection_options()
    else:
        connection_options = {}

    # preferred
    preferred_connection_connector, preferred_connection_params = _preferred_for(
        target_id
    )
    if preferred_connection_connector != "serial":
        preferred_connection_params = {}

    # autoconnect
    autoconnect = _autoconnect_for(target_id)

    return ConnectionOptions_pre_2_0_0(
        ports=connection_options.get("port", []),
        baudrates=connection_options.get("baudrate", []),
        printerProfiles=[
            AvailablePrinterProfile(
                id=printer_profile["id"],
                name=printer_profile.get("name", printer_profile["id"]),
            )
            for printer_profile in profile_options.values()
            if "id" in printer_profile
        ],
        portPreference=preferred_connection_params.get("port") or None,
        baudratePreference=preferred_connection_params.get("baudrate") or None,
        printerProfilePreference=_preferred_profile_for(target_id, default_profile),
        autoconnect=bool(autoconnect),
    )
