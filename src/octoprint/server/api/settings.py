__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

import logging
import os
import re
import threading
from typing import Any

from flask import Response, abort, jsonify, request
from flask_login import current_user
from pydantic import TypeAdapter, ValidationError

import octoprint.plugin
import octoprint.util
from octoprint import diskspace
from octoprint.access.permissions import Permissions
from octoprint.schema.config import Config
from octoprint.schema.config.controls import CustomControl, CustomControlContainer
from octoprint.schema.config.events import EventsConfig
from octoprint.server import pluginManager, userManager
from octoprint.server.api import api
from octoprint.server.util.flask import (
    InsufficientStorage,
    api_version_matches,
    apply_path_restrictions,
    credentials_checked_recently,
    ensure_credentials_checked_recently,
    get_api_version_from_request,
    no_firstrun_access,
    with_revalidation_checking,
)
from octoprint.settings import _validate_folder, settings, valid_boolean_trues
from octoprint.settings.secrets import redacted
from octoprint.timelapse import configure_timelapse
from octoprint.webcams import (
    get_default_webcam,
    get_snapshot_webcam,
    get_webcams_as_dicts,
)

# ~~ settings

FOLDER_TYPES = ("uploads", "timelapse", "watched")
TIMELAPSE_BITRATE_PATTERN = re.compile(r"\d+[KMGTPEZY]?i?B?", flags=re.IGNORECASE)
DEPRECATED_WEBCAM_KEYS = (
    "streamUrl",
    "streamRatio",
    "streamTimeout",
    "streamWebrtcIceServers",
    "snapshotUrl",
    "snapshotTimeout",
    "snapshotSslValidation",
    "cacheBuster",
    "flipH",
    "flipV",
    "rotate90",
)

REAUTHED_SETTINGS = {
    "accessControl": {"defaultReauthenticationTimeout": True},
    "server": {"commands": True},
    "webcam": {
        "ffmpegPath": True,
        "ffmpegCommandline": True,
        "ffmpegThumbnailCommandline": True,
    },
    "system": {"actions": True},
}

PATH_RESTRICTIONS = {
    Permissions.ADMIN: [
        ["accessControl"],
        ["api"],
    ],
    Permissions.SETTINGS: [
        ["devel"],
        ["feature", "pollWatched"],
        ["folder"],
        ["gcodeAnalysis", "runAt"],
        ["server"],
        ["system"],
        ["scripts"],
        ["webcam", "bitrate"],
        ["webcam", "ffmpegPath"],
        ["webcam", "ffmpegCommandline"],
        ["webcam", "ffmpegVideoCodec"],
        ["webcam", "ffmpegThreads"],
        ["webcam", "watermark"],
    ],
    Permissions.CONTROL: [["controls"]],
    Permissions.TIMELAPSE_ADMIN: [["webcam", "ffmpegPathConfigured"]],
}

SETTINGS_API_VERSION = 1


def _lastmodified():
    return settings().last_modified


# ~~ settings response cache
#
# Building the settings payload is expensive: it walks every plugin's
# ``on_settings_load``, reads and lists the gcode scripts, scans the
# available serial ports for the legacy API shape and redacts restricted
# paths for the requesting user. On slow hardware (Raspberry Pi) that adds
# up to a large fraction of page load time, and it was paid twice per
# request because the ETag factory rebuilt the plugin settings (and hashed
# a repr of the whole effective config) before the handler rebuilt them
# again.
#
# The serialized payload is therefore cached and keyed on everything the
# payload varies by:
#
# * the settings generation, which changes on every settings mutation
#   (including plugin settings stored in the core map);
# * the SettingsPlugin implementations serving plugin settings, by
#   identifier, version and instance identity, so enabling, disabling or
#   reloading a plugin cannot serve a stale payload;
# * the requesting user's needs set, because path restrictions (core and
#   per-plugin) are evaluated through ``has_permission``, which is a
#   function of that set - two users with the same needs set always
#   receive the same redaction, and users whose needs differ never share
#   an entry;
# * the legacy (< 2.0.0) API shape flag, which swaps in the ``serial``
#   section and renames blocklist keys;
# * whether the webcam section is included at all;
# * the gcode script files on disk (name, size, mtime), which the settings
#   generation does not cover because ``saveScript`` writes files instead
#   of mutating the settings map.
#
# Values a plugin computes in ``on_settings_load`` from outside the
# settings map, and the legacy serial port list, are consequently frozen
# until one of the key components changes. Authorization is still checked
# on every request before the cache is consulted, so a cached payload can
# never widen a user's access (CWE-524; OWASP Web Cache Security cheat
# sheet, "Protect application-level caches").

_SETTINGS_CACHE_MAX_ENTRIES = 64
_settings_cache: dict[tuple, bytes] = {}
_settings_cache_lock = threading.Lock()


def _settings_cache_get(key):
    with _settings_cache_lock:
        return _settings_cache.get(key)


def _settings_cache_put(key, payload):
    with _settings_cache_lock:
        if len(_settings_cache) >= _SETTINGS_CACHE_MAX_ENTRIES:
            _settings_cache.clear()
        _settings_cache[key] = payload


def _firstrun_access(s):
    """Whether first-run access applies: ``firstRun`` set or no user customized yet."""
    return bool(
        s.getBoolean(["server", "firstRun"]) or not userManager.has_been_customized()
    )


def _user_needs():
    """The requesting user's needs set, which determines every permission check.

    ``has_permission`` (and therefore every path restriction and
    ``Permissions.X.can()``) is a subset test against this set, so it is
    the correct cache dimension for per-user variance.
    """
    if current_user is None or current_user.is_anonymous:
        return frozenset()
    return frozenset(current_user.needs)


def _settings_plugin_fingerprint():
    """Identifies the SettingsPlugin implementations serving plugin settings."""
    implementations = octoprint.plugin.plugin_manager().get_implementations(
        octoprint.plugin.SettingsPlugin
    )
    return tuple(
        sorted(
            (
                str(getattr(impl, "_identifier", None)),
                getattr(impl, "_plugin_version", None) or "",
                id(impl),
            )
            for impl in implementations
        )
    )


def _gcode_scripts_signature(s):
    """Change signature of the gcode script files on disk.

    ``listScripts``/``loadScript`` read these files on every build; the
    settings generation does not change when a script file is written, so
    their (name, size, mtime) tuples are part of the cache key.
    """
    try:
        base = s.getBaseFolder(
            "scripts", create=False, allow_fallback=False, check_writable=False
        )
    except Exception:
        return ()

    folder = os.path.join(base, "gcode")
    if not os.path.isdir(folder):
        return ()

    entries = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            entries.append(
                (os.path.relpath(path, folder), stat.st_size, stat.st_mtime_ns)
            )
    return tuple(sorted(entries))


def _settings_cache_key(s, legacy_api, webcam_included):
    return (
        s.generation,
        _settings_plugin_fingerprint(),
        _user_needs(),
        legacy_api,
        webcam_included,
        _gcode_scripts_signature(s),
    )


def _etag(lm=None):
    if lm is None:
        lm = _lastmodified()

    s = settings()

    import hashlib

    hash = hashlib.sha1(usedforsecurity=False)

    def hash_update(value):
        hash.update(str(value).encode("utf-8"))
        hash.update(b"\x00")

    # last modified timestamp of config.yaml
    hash_update(lm)

    # settings generation: changes on every settings mutation, replacing
    # the repr of the whole effective config hashed here previously
    hash_update(s.generation)

    # gcode script files on disk (not covered by the generation)
    hash_update(repr(_gcode_scripts_signature(s)))

    # if the serving plugins change, the settings structure changes too;
    # plugin settings values themselves are covered by the generation
    # because plugins persist them through the settings map
    hash_update(repr(_settings_plugin_fingerprint()))

    # and likewise if the permissions of the user change: restrictions are
    # a function of the needs set
    hash_update(repr(sorted(_user_needs())))

    # or if the user reauthenticates
    hash_update(repr(credentials_checked_recently()))

    # first-run access changes which sections are visible
    hash_update(repr(_firstrun_access(s)))

    # the requested API version selects the legacy or current payload shape
    hash_update(get_api_version_from_request() or "")

    # also if the settings api version changes
    hash_update(SETTINGS_API_VERSION)

    return hash.hexdigest()


@api.route("/settings", methods=["GET"])
@with_revalidation_checking(
    etag_factory=_etag,
    lastmodified_factory=_lastmodified,
    unless=lambda: request.values.get("force", "false") in valid_boolean_trues
    or settings().getBoolean(["server", "firstRun"])
    or not userManager.has_been_customized(),
)
def getSettings():
    s = settings()

    # The permission gate runs on every request, before the cache is
    # consulted, so a cached payload can never be served to a user who is
    # not allowed to see settings at all.
    if not Permissions.SETTINGS_READ.can() and not _firstrun_access(s):
        abort(403)

    legacy_api = not api_version_matches(">=2.0.0")
    webcam_included = Permissions.WEBCAM.can() or (
        s.getBoolean(["server", "firstRun"]) and not userManager.has_been_customized()
    )

    key = _settings_cache_key(s, legacy_api, webcam_included)
    payload = _settings_cache_get(key)
    if payload is None:
        # Every value that resolves from a secret reference is handed out as the
        # placeholder: the resolved secret never leaves the process through this
        # endpoint, and neither does it reach the payload cache.
        with redacted():
            data = _build_settings_data(s, legacy_api, webcam_included)
        payload = jsonify(data).get_data()
        _settings_cache_put(key, payload)

    return Response(payload, mimetype="application/json")


def _build_settings_data(s, legacy_api, webcam_included):
    # NOTE: Remember to adjust the docs of the data model on the Settings API if anything
    # is changed, added or removed here

    data = {
        "accessControl": {
            "autologinLocal": s.getBoolean(["accessControl", "autologinLocal"]),
            "autologinHeadsupAcknowledged": s.getBoolean(
                ["accessControl", "autologinHeadsupAcknowledged"]
            ),
            "defaultReauthenticationTimeout": s.getInt(
                ["accessControl", "defaultReauthenticationTimeout"]
            ),
        },
        "api": {
            "allowCrossOrigin": s.get(["api", "allowCrossOrigin"]),
        },
        "appearance": {
            "name": s.get(["appearance", "name"]),
            "color": s.get(["appearance", "color"]),
            "colorTransparent": s.getBoolean(["appearance", "colorTransparent"]),
            "colorIcon": s.getBoolean(["appearance", "colorIcon"]),
            "defaultLanguage": s.get(["appearance", "defaultLanguage"]),
            "showFahrenheitAlso": s.getBoolean(["appearance", "showFahrenheitAlso"]),
            "fuzzyTimes": s.getBoolean(["appearance", "fuzzyTimes"]),
            "closeModalsWithClick": s.getBoolean(["appearance", "closeModalsWithClick"]),
            "showInternalFilename": s.getBoolean(["appearance", "showInternalFilename"]),
            "desktopNotifications": s.getBoolean(["appearance", "desktopNotifications"]),
            "thumbnails": {
                "filelistEnabled": s.getBoolean(
                    ["appearance", "thumbnails", "filelistEnabled"]
                ),
                "filelistScale": s.getInt(["appearance", "thumbnails", "filelistScale"]),
                "filelistAlignment": s.get(
                    ["appearance", "thumbnails", "filelistAlignment"]
                ),
                "filelistPreview": s.getBoolean(
                    ["appearance", "thumbnails", "filelistPreview"]
                ),
                "stateEnabled": s.getBoolean(
                    ["appearance", "thumbnails", "stateEnabled"]
                ),
                "stateScale": s.getInt(["appearance", "thumbnails", "stateScale"]),
            },
        },
        "controls": s.get(["controls"]),
        "feature": {
            "temperatureGraph": s.getBoolean(["feature", "temperatureGraph"]),
            "fanSpeed": s.getBoolean(["feature", "fanSpeed"]),
            "sdSupport": s.getBoolean(["feature", "sdSupport"]),
            "keyboardControl": s.getBoolean(["feature", "keyboardControl"]),
            "pollWatched": s.getBoolean(["feature", "pollWatched"]),
            "modelSizeDetection": s.getBoolean(["feature", "modelSizeDetection"]),
            "rememberFileFolder": s.getBoolean(["feature", "rememberFileFolder"]),
            "printStartConfirmation": s.getBoolean(["feature", "printStartConfirmation"]),
            "printCancelConfirmation": s.getBoolean(
                ["feature", "printCancelConfirmation"]
            ),
            "printCancelConfirmationAfterMinutes": s.getFloat(
                ["feature", "printCancelConfirmationAfterMinutes"]
            ),
            "printCancelConfirmationAfterLayers": s.getInt(
                ["feature", "printCancelConfirmationAfterLayers"]
            ),
            "uploadOverwriteConfirmation": s.getBoolean(
                ["feature", "uploadOverwriteConfirmation"]
            ),
            "fileDeleteConfirmation": s.getBoolean(["feature", "fileDeleteConfirmation"]),
            "g90InfluencesExtruder": s.getBoolean(["feature", "g90InfluencesExtruder"]),
            "autoUppercaseBlocklist": s.get(["feature", "autoUppercaseBlocklist"]),
            "enableDragDropUpload": s.getBoolean(["feature", "enableDragDropUpload"]),
            "notifySuppressedCommands": s.get(["feature", "notifySuppressedCommands"]),
        },
        "gcodeAnalysis": {
            "runAt": s.get(["gcodeAnalysis", "runAt"]),
            "bedZ": s.getFloat(["gcodeAnalysis", "bedZ"]),
        },
        "files": {
            "completenessCheck": s.getBoolean(["files", "completenessCheck"]),
            "endOfFileMarkers": s.get(["files", "endOfFileMarkers"]),
            "tailWindowBytes": s.getInt(["files", "tailWindowBytes"]),
        },
        "folder": {
            "uploads": s.getBaseFolder("uploads"),
            "timelapse": s.getBaseFolder("timelapse"),
            "watched": s.getBaseFolder("watched"),
        },
        "temperature": {
            "profiles": s.get(["temperature", "profiles"]),
            "cutoff": s.getInt(["temperature", "cutoff"]),
            "sendAutomatically": s.getBoolean(["temperature", "sendAutomatically"]),
            "sendAutomaticallyAfter": s.getInt(
                ["temperature", "sendAutomaticallyAfter"], min=0, max=30
            ),
        },
        "system": {
            "actions": s.get(["system", "actions"]),
        },
        "terminalFilters": s.get(["terminalFilters"]),
        "terminal": {
            "showTimestamps": s.getBoolean(["terminal", "showTimestamps"]),
        },
        "scripts": {
            "gcode": {
                "afterPrinterConnected": None,
                "beforePrinterDisconnected": None,
                "beforePrintStarted": None,
                "afterPrintCancelled": None,
                "afterPrintDone": None,
                "beforePrintPaused": None,
                "afterPrintResumed": None,
                "beforeToolChange": None,
                "afterToolChange": None,
                "snippets": {},
            },
            "failOnBrokenBeforePrintStarted": s.getBoolean(
                ["scripts", "failOnBrokenBeforePrintStarted"]
            ),
            "validation": {"gcode": {}},
        },
        "server": {
            "commands": {
                "systemShutdownCommand": s.get(
                    ["server", "commands", "systemShutdownCommand"]
                ),
                "systemRestartCommand": s.get(
                    ["server", "commands", "systemRestartCommand"]
                ),
                "serverRestartCommand": s.get(
                    ["server", "commands", "serverRestartCommand"]
                ),
            },
            "diskspace": {
                "warning": s.getInt(["server", "diskspace", "warning"]),
                "critical": s.getInt(["server", "diskspace", "critical"]),
                "hysteresis": s.getInt(["server", "diskspace", "hysteresis"]),
                "checkInterval": s.getInt(["server", "diskspace", "checkInterval"]),
            },
            "onlineCheck": {
                "enabled": s.getBoolean(["server", "onlineCheck", "enabled"]),
                "interval": int(s.getInt(["server", "onlineCheck", "interval"]) / 60),
                "host": s.get(["server", "onlineCheck", "host"]),
                "port": s.getInt(["server", "onlineCheck", "port"]),
                "name": s.get(["server", "onlineCheck", "name"]),
            },
            "pluginBlocklist": {
                "enabled": s.getBoolean(["server", "pluginBlocklist", "enabled"]),
                "url": s.get(["server", "pluginBlocklist", "url"]),
                "ttl": int(s.getInt(["server", "pluginBlocklist", "ttl"]) / 60),
            },
            "allowFraming": s.getBoolean(["server", "allowFraming"]),
        },
        "devel": {"pluginTimings": s.getBoolean(["devel", "pluginTimings"])},
        "slicing": {"defaultSlicer": s.get(["slicing", "defaultSlicer"])},
    }

    gcode_scripts = s.listScripts("gcode")
    if gcode_scripts:
        data["scripts"]["gcode"] = {}
        for name in gcode_scripts:
            data["scripts"]["gcode"][name] = s.loadScript("gcode", name, source=True)
            data["scripts"]["validation"]["gcode"][name] = s.validateScript("gcode", name)

    plugin_settings = _get_plugin_settings()
    if len(plugin_settings):
        data["plugins"] = plugin_settings

    if not legacy_api:
        data["printerConnection"] = {
            "autoconnect": s.getBoolean(["printerConnection", "autoconnect"])
        }
    else:
        data["serial"] = _get_serial_settings()
        data["feature"]["autoUppercaseBlacklist"] = data["feature"].pop(
            "autoUppercaseBlocklist"
        )
        data["server"]["pluginBlacklist"] = data["server"].pop("pluginBlocklist")
        data["system"]["events"] = s.get(["events"])

    if webcam_included:
        webcamsDict = get_webcams_as_dicts()
        data["webcam"] = {
            "webcamEnabled": s.getBoolean(["webcam", "webcamEnabled"]),
            "timelapseEnabled": s.getBoolean(["webcam", "timelapseEnabled"]),
            "ffmpegPath": s.get(["webcam", "ffmpeg"]),
            "ffmpegPathConfigured": bool(s.get(["webcam", "ffmpeg"])),
            "ffmpegCommandline": s.get(["webcam", "ffmpegCommandline"]),
            "bitrate": s.get(["webcam", "bitrate"]),
            "ffmpegThreads": s.get(["webcam", "ffmpegThreads"]),
            "ffmpegVideoCodec": s.get(["webcam", "ffmpegVideoCodec"]),
            "watermark": s.getBoolean(["webcam", "watermark"]),
            "renderAfterPrintDelay": s.getInt(["webcam", "renderAfterPrintDelay"]),
            # webcams & defaults
            "webcams": webcamsDict,
            "defaultWebcam": None,
            "snapshotWebcam": None,
        }

        for key in DEPRECATED_WEBCAM_KEYS:
            data["webcam"][key] = None

        defaultWebcam = get_default_webcam()
        if defaultWebcam:
            data["webcam"].update(
                {
                    "flipH": defaultWebcam.config.flipH,
                    "flipV": defaultWebcam.config.flipV,
                    "rotate90": defaultWebcam.config.rotate90,
                    "defaultWebcam": defaultWebcam.config.name,
                }
            )

        compatWebcam = defaultWebcam.config.compat if defaultWebcam is not None else None
        if compatWebcam:
            data["webcam"].update(
                {
                    "streamUrl": compatWebcam.stream,
                    "streamRatio": compatWebcam.streamRatio,
                    "streamTimeout": compatWebcam.streamTimeout,
                    "streamWebrtcIceServers": compatWebcam.streamWebrtcIceServers,
                    "snapshotUrl": compatWebcam.snapshot,
                    "snapshotTimeout": compatWebcam.snapshotTimeout,
                    "snapshotSslValidation": compatWebcam.snapshotSslValidation,
                    "cacheBuster": compatWebcam.cacheBuster,
                }
            )

        snapshotWebcam = get_snapshot_webcam()
        if snapshotWebcam:
            data["webcam"].update(
                {
                    "snapshotWebcam": snapshotWebcam.config.name,
                }
            )
    else:
        data["webcam"] = {}

    data = apply_path_restrictions(
        data, PATH_RESTRICTIONS, current_user, keep_leaves=True
    )  # redact all restricted leaves

    return data


def _get_plugin_settings():
    logger = logging.getLogger(__name__)

    data = {}

    def process_plugin_result(name, result):
        if result:
            try:
                jsonify(test=result)
            except Exception:
                logger.exception(
                    "Error while jsonifying settings from plugin {}, please contact the plugin author about this".format(
                        name
                    )
                )
                raise
            else:
                if "__enabled" in result:
                    del result["__enabled"]
                data[name] = result

    for plugin in octoprint.plugin.plugin_manager().get_implementations(
        octoprint.plugin.SettingsPlugin
    ):
        try:
            result = plugin.on_settings_load()
            process_plugin_result(plugin._identifier, result)
        except Exception:
            logger.exception(
                "Could not load settings for plugin {name} ({version})".format(
                    version=plugin._plugin_version, name=plugin._plugin_name
                ),
                extra={"plugin": plugin._identifier},
            )

    return data


@api.route("/settings", methods=["POST"])
@no_firstrun_access
@Permissions.SETTINGS.require(403)
def setSettings():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, description="Malformed JSON body in request")

    response = _saveSettings(data)
    if response:
        return response
    return getSettings()


@api.route("/settings/templates", methods=["GET"])
@no_firstrun_access
@Permissions.SETTINGS.require(403)
def fetchTemplateData():
    from octoprint.server.views import fetch_template_data

    refresh = request.values.get("refresh", "false") in valid_boolean_trues
    templates, _, _ = fetch_template_data(refresh=refresh)

    result = {}
    for tt in templates:
        result[tt] = []
        for key in templates[tt]["order"]:
            entry = templates[tt]["entries"].get(key)
            if not entry:
                continue

            if isinstance(entry, dict):
                name = key
            else:
                name, entry = entry

            data = {"id": key, "name": name}

            if entry and "_plugin" in entry:
                plugin = pluginManager.get_plugin_info(
                    entry["_plugin"], require_enabled=False
                )
                data["plugin_id"] = plugin.key
                data["plugin_name"] = plugin.name

            result[tt].append(data)

    return jsonify(order=result)


@api.route("/settings/reauthReq", methods=["GET"])
@no_firstrun_access
@Permissions.SETTINGS.require(403)
def fetchReauthRequirements():
    return jsonify({"requirements": _reauth_requirements()})


def _reauth_requirements():
    logger = logging.getLogger(__name__)
    require_reauth = {}
    for plugin in octoprint.plugin.plugin_manager().get_implementations(
        octoprint.plugin.SettingsPlugin
    ):
        plugin_id = plugin._identifier
        try:
            additional = plugin.get_settings_reauth_requirements()
            if additional:
                octoprint.util.dict_merge(
                    require_reauth,
                    {"plugins": {plugin_id: additional}},
                    in_place=True,
                )
        except Exception:
            logger.exception(
                f"Could not determine reauth information for plugin {plugin._plugin_name}",
                extra={"plugin": plugin_id},
            )
            # One broken plugin must not take down the settings API for all others.
            continue

    octoprint.util.dict_merge(require_reauth, REAUTHED_SETTINGS, in_place=True)
    return require_reauth


def _validate_value(path, value, annotation):
    """Validate one request value against its section model field annotation."""
    try:
        TypeAdapter(annotation).validate_python(value)
    except ValidationError as exc:
        errors = []
        for error in exc.errors():
            field = path
            for part in error["loc"]:
                field = f"{field}.{part}"
            errors.append((field, error["msg"]))
        return errors
    return []


def _validate_model_fields(values, model, path):
    """Validate only the fields present in ``values`` against ``model``.

    Validating the whole model would also validate values the client did not send,
    including legacy values already stored in the same section, and would reject a
    request for an unrelated reason. The request is the unit under validation here.
    """
    if not isinstance(values, dict):
        return [(path, "must be an object")]

    fields = getattr(model, "model_fields", None)
    if fields is None:
        return [(path, "must be an object")]

    errors = []
    for key, value in values.items():
        if key not in fields:
            continue
        field = fields[key]
        annotation = (
            field.rebuild_annotation()
            if hasattr(field, "rebuild_annotation")
            else field.annotation
        )
        errors.extend(_validate_value(f"{path}.{key}", value, annotation))
    return errors


def _validate_controls(values):
    # The union of CustomControl and CustomControlContainer cannot pick a branch:
    # a container has no required fields, so every dict would validate as one. Use
    # the same rule as the settings preprocessor: an item with children is a
    # container, everything else must be a control.
    if not isinstance(values, list):
        return [("controls", "must be a list")]

    errors = []
    for index, item in enumerate(values):
        control_type = (
            CustomControlContainer
            if isinstance(item, dict) and "children" in item
            else CustomControl
        )
        errors.extend(_validate_value(f"controls.{index}", item, control_type))
    return errors


def _validate_section(section, values):
    if section == "controls":
        return _validate_controls(values)

    annotation = Config.model_fields[section].annotation
    if getattr(annotation, "model_fields", None) is None:
        # A top level list (terminalFilters) is validated as a whole.
        return _validate_value(section, values, annotation)
    return _validate_model_fields(values, annotation, section)


def _validate_folder_data(data):
    if "folder" not in data or not isinstance(data["folder"], dict):
        return []

    s = settings()
    folders = data["folder"]
    future = {folder: s.getBaseFolder(folder) for folder in FOLDER_TYPES}
    for folder in folders:
        if folder in FOLDER_TYPES:
            future[folder] = folders[folder]

    errors = []
    for folder in folders:
        if folder not in FOLDER_TYPES:
            continue
        for other_folder in FOLDER_TYPES:
            if folder == other_folder:
                continue
            if future[folder] == future[other_folder]:
                errors.append(
                    (
                        f"folder.{folder}",
                        f"duplicate folder path with {other_folder}",
                    )
                )
                break

    for folder in folders:
        if folder not in FOLDER_TYPES:
            continue
        path = future[folder]
        if path is None:
            # None removes the override and falls back to the default folder.
            continue
        try:
            _validate_folder(path, check_writable=True, deep_check_writable=True)
        except Exception as exc:
            errors.append((f"folder.{folder}", str(exc)))

    return errors


def _validate_webcam_data(data):
    if "webcam" not in data or not isinstance(data["webcam"], dict):
        return []

    webcam = data["webcam"]
    errors = []

    if "ffmpegCommandline" in webcam:
        commandline = webcam["ffmpegCommandline"]
        if not isinstance(commandline, str) or not all(
            "{" + x + "}" in commandline for x in ("ffmpeg", "input", "output")
        ):
            errors.append(
                (
                    "webcam.ffmpegCommandline",
                    "lacks mandatory {ffmpeg}, {input} or {output}",
                )
            )
        else:
            try:
                commandline.format(
                    ffmpeg="ffmpeg",
                    fps="fps",
                    bitrate="bitrate",
                    threads="threads",
                    input="input",
                    output="output",
                    videocodec="videocodec",
                    containerformat="containerformat",
                    filters="filters",
                )
            except Exception:
                errors.append(("webcam.ffmpegCommandline", "invalid format string"))

    if "bitrate" in webcam and webcam["bitrate"]:
        bitrate = str(webcam["bitrate"])
        if not TIMELAPSE_BITRATE_PATTERN.match(bitrate):
            errors.append(("webcam.bitrate", "needs to be a valid ffmpeg bitrate"))

    return errors


def _validate_script_data(data):
    if "scripts" not in data or not isinstance(data["scripts"], dict):
        return []

    gcode = data["scripts"].get("gcode")
    if not isinstance(gcode, dict):
        return []

    s = settings()
    errors = []
    for name, script in gcode.items():
        if name == "snippets" or not isinstance(script, str):
            # Snippets are not written through this endpoint and non-string
            # values are rejected by the section model if the field is known.
            continue

        script = script.replace("\r\n", "\n").replace("\r", "\n")
        current = s.loadScript("gcode", name, source=True)
        if isinstance(current, str) and current == script:
            # Already stored and already reported by the read payload. Do not
            # reject an unrelated settings save because of a pre-existing broken
            # script; the UI keeps showing its validation warning.
            continue

        result = s.validateScript("gcode", name, script=script)
        if result["valid"]:
            continue

        if result["line"] is not None:
            message = f"template error at line {result['line']}: {result['error']}"
        else:
            message = f"template error: {result['error']}"
        errors.append((f"scripts.gcode.{name}", message))

    return errors


def _validate_settings_data(data):
    """Collect every validation error before the live settings tree is touched."""
    errors = []

    for section, values in data.items():
        if section == "plugins":
            # Plugin settings are owned and validated by the plugin itself.
            continue
        if section not in Config.model_fields:
            # "serial" and "printer" are legacy compatibility layers without a
            # Config model; unknown top level keys are ignored as before.
            continue

        errors.extend(_validate_section(section, values))

        if (
            section == "system"
            and not api_version_matches(">=2.0.0")
            and isinstance(values, dict)
            and "events" in values
        ):
            # The pre 2.0 API exposes the top level events model as system.events.
            errors.extend(
                _validate_model_fields(values["events"], EventsConfig, "system.events")
            )

    errors.extend(_validate_folder_data(data))
    errors.extend(_validate_webcam_data(data))
    errors.extend(_validate_script_data(data))
    return errors


def _format_validation_errors(errors):
    return "Invalid configuration: " + "; ".join(
        f"{field}: {message}" for field, message in errors
    )


def _saveSettings(data):
    logger = logging.getLogger(__name__)

    s = settings()

    # A client posts the placeholder back for every value it received in redacted
    # form; turn each one into the reference it stands for before validating, so the
    # save cannot inline a resolved secret into config.yaml.
    data = s.apply_secret_placeholders(data)

    errors = _validate_settings_data(data)
    if errors:
        abort(400, description=_format_validation_errors(errors))

    if octoprint.util.dict_contains_any_keys(_reauth_requirements(), data):
        ensure_credentials_checked_recently()

    try:
        _apply_settings(s, data)
        s.save(trigger_event=True)
    except diskspace.LowDiskSpaceError as exc:
        s.load()
        raise InsufficientStorage(description=str(exc)) from exc
    except Exception:
        # Validation passed, so this is an unexpected failure. Discard every
        # partial write so a later save cannot persist a rejected body.
        logger.exception("Something went wrong while saving settings, rolling back")
        s.load()
        abort(500, description="Error while saving settings")


def _apply_settings(s, data):
    logger = logging.getLogger(__name__)

    # NOTE: Remember to adjust the docs of the data model on the Settings API if anything
    # is changed, added or removed here
    #
    # Every check lives in _validate_settings_data. This function must not abort or
    # otherwise fail for input that passed validation, so that it cannot leave the
    # settings tree half applied.

    if "folder" in data:
        folders = data["folder"]
        future = {}
        for folder in FOLDER_TYPES:
            future[folder] = s.getBaseFolder(folder)
            if folder in folders:
                future[folder] = folders[folder]

        for folder in folders:
            if folder not in FOLDER_TYPES:
                continue
            # The path was validated and created before any write happened.
            s.setBaseFolder(folder, future[folder], validate=False)

    if "api" in data:
        if "allowCrossOrigin" in data["api"]:
            s.setBoolean(["api", "allowCrossOrigin"], data["api"]["allowCrossOrigin"])

    if "accessControl" in data:
        if "autologinHeadsupAcknowledged" in data["accessControl"]:
            s.setBoolean(
                ["accessControl", "autologinHeadsupAcknowledged"],
                data["accessControl"]["autologinHeadsupAcknowledged"],
            )
        if "defaultReauthenticationTimeout" in data["accessControl"]:
            s.setInt(
                ["accessControl", "defaultReauthenticationTimeout"],
                data["accessControl"]["defaultReauthenticationTimeout"],
                min=0,
            )

    if "appearance" in data:
        if "name" in data["appearance"]:
            s.set(["appearance", "name"], data["appearance"]["name"])
        if "color" in data["appearance"]:
            s.set(["appearance", "color"], data["appearance"]["color"])
        if "colorTransparent" in data["appearance"]:
            s.setBoolean(
                ["appearance", "colorTransparent"],
                data["appearance"]["colorTransparent"],
            )
        if "colorIcon" in data["appearance"]:
            s.setBoolean(["appearance", "colorIcon"], data["appearance"]["colorIcon"])
        if "defaultLanguage" in data["appearance"]:
            s.set(
                ["appearance", "defaultLanguage"], data["appearance"]["defaultLanguage"]
            )
        if "showFahrenheitAlso" in data["appearance"]:
            s.setBoolean(
                ["appearance", "showFahrenheitAlso"],
                data["appearance"]["showFahrenheitAlso"],
            )
        if "fuzzyTimes" in data["appearance"]:
            s.setBoolean(["appearance", "fuzzyTimes"], data["appearance"]["fuzzyTimes"])
        if "closeModalsWithClick" in data["appearance"]:
            s.setBoolean(
                ["appearance", "closeModalsWithClick"],
                data["appearance"]["closeModalsWithClick"],
            )
        if "showInternalFilename" in data["appearance"]:
            s.setBoolean(
                ["appearance", "showInternalFilename"],
                data["appearance"]["showInternalFilename"],
            )
        if "desktopNotifications" in data["appearance"]:
            s.setBoolean(
                ["appearance", "desktopNotifications"],
                data["appearance"]["desktopNotifications"],
            )

        if "thumbnails" in data["appearance"]:
            thumbnails = data["appearance"]["thumbnails"]
            if "filelistEnabled" in thumbnails:
                s.setBoolean(
                    ["appearance", "thumbnails", "filelistEnabled"],
                    thumbnails["filelistEnabled"],
                )
            if "filelistScale" in thumbnails:
                s.setInt(
                    ["appearance", "thumbnails", "filelistScale"],
                    thumbnails["filelistScale"],
                )
            if "filelistAlignment" in thumbnails and thumbnails["filelistAlignment"] in (
                "left",
                "right",
                "center",
            ):
                s.set(
                    ["appearance", "thumbnails", "filelistAlignment"],
                    thumbnails["filelistAlignment"],
                )
            if "filelistPreview" in thumbnails:
                s.setBoolean(
                    ["appearance", "thumbnails", "filelistPreview"],
                    thumbnails["filelistPreview"],
                )
            if "stateEnabled" in thumbnails:
                s.setBoolean(
                    ["appearance", "thumbnails", "stateEnabled"],
                    thumbnails["stateEnabled"],
                )
            if "stateScale" in thumbnails:
                s.setInt(
                    ["appearance", "thumbnails", "stateScale"], thumbnails["stateScale"]
                )

    if "printer" in data:
        if "defaultExtrusionLength" in data["printer"]:
            s.setInt(
                ["printerParameters", "defaultExtrusionLength"],
                data["printer"]["defaultExtrusionLength"],
            )

    if "printerConnection" in data:
        if "autoconnect" in data["printerConnection"]:
            s.setBoolean(
                ["printerConnection", "autoconnect"],
                data["printerConnection"]["autoconnect"],
            )

    if "webcam" in data:
        for key in DEPRECATED_WEBCAM_KEYS:
            if key in data["webcam"]:
                logger.warning(
                    f"Setting webcam.{key} via the API is no longer supported, please use the individual settings of the default webcam instead."
                )

        if "webcamEnabled" in data["webcam"]:
            s.setBoolean(["webcam", "webcamEnabled"], data["webcam"]["webcamEnabled"])
        if "timelapseEnabled" in data["webcam"]:
            s.setBoolean(
                ["webcam", "timelapseEnabled"], data["webcam"]["timelapseEnabled"]
            )
        if "snapshotTimeout" in data["webcam"]:
            s.setInt(["webcam", "snapshotTimeout"], data["webcam"]["snapshotTimeout"])
        if "snapshotSslValidation" in data["webcam"]:
            s.setBoolean(
                ["webcam", "snapshotSslValidation"],
                data["webcam"]["snapshotSslValidation"],
            )
        if "ffmpegPath" in data["webcam"]:
            s.set(["webcam", "ffmpeg"], data["webcam"]["ffmpegPath"])
        if "ffmpegCommandline" in data["webcam"]:
            # Already checked by _validate_webcam_data.
            s.set(["webcam", "ffmpegCommandline"], data["webcam"]["ffmpegCommandline"])
        if "bitrate" in data["webcam"] and data["webcam"]["bitrate"]:
            # Already checked by _validate_webcam_data.
            s.set(["webcam", "bitrate"], str(data["webcam"]["bitrate"]))
        if "ffmpegThreads" in data["webcam"]:
            s.setInt(["webcam", "ffmpegThreads"], data["webcam"]["ffmpegThreads"])
        if "ffmpegVideoCodec" in data["webcam"] and data["webcam"][
            "ffmpegVideoCodec"
        ] in ("mpeg2video", "libx264"):
            s.set(["webcam", "ffmpegVideoCodec"], data["webcam"]["ffmpegVideoCodec"])
        if "watermark" in data["webcam"]:
            s.setBoolean(["webcam", "watermark"], data["webcam"]["watermark"])
        if "renderAfterPrintDelay" in data["webcam"]:
            s.setInt(
                ["webcam", "renderAfterPrintDelay"],
                data["webcam"]["renderAfterPrintDelay"],
            )
        if "defaultWebcam" in data["webcam"]:
            s.set(["webcam", "defaultWebcam"], data["webcam"]["defaultWebcam"])
        if "snapshotWebcam" in data["webcam"]:
            s.set(["webcam", "snapshotWebcam"], data["webcam"]["snapshotWebcam"])

            # timelapse needs to be reconfigured now since it depends on the current snapshot webcam
            configure_timelapse()

    if "feature" in data:
        if "temperatureGraph" in data["feature"]:
            s.setBoolean(
                ["feature", "temperatureGraph"], data["feature"]["temperatureGraph"]
            )
        if "fanSpeed" in data["feature"]:
            s.setBoolean(["feature", "fanSpeed"], data["feature"]["fanSpeed"])
        if "sdSupport" in data["feature"]:
            s.setBoolean(["feature", "sdSupport"], data["feature"]["sdSupport"])
        if "keyboardControl" in data["feature"]:
            s.setBoolean(
                ["feature", "keyboardControl"], data["feature"]["keyboardControl"]
            )
        if "pollWatched" in data["feature"]:
            s.setBoolean(["feature", "pollWatched"], data["feature"]["pollWatched"])
        if "modelSizeDetection" in data["feature"]:
            s.setBoolean(
                ["feature", "modelSizeDetection"], data["feature"]["modelSizeDetection"]
            )
        if "rememberFileFolder" in data["feature"]:
            s.setBoolean(
                ["feature", "rememberFileFolder"],
                data["feature"]["rememberFileFolder"],
            )
        if "printStartConfirmation" in data["feature"]:
            s.setBoolean(
                ["feature", "printStartConfirmation"],
                data["feature"]["printStartConfirmation"],
            )
        if "printCancelConfirmation" in data["feature"]:
            s.setBoolean(
                ["feature", "printCancelConfirmation"],
                data["feature"]["printCancelConfirmation"],
            )
        if "printCancelConfirmationAfterMinutes" in data["feature"]:
            s.setFloat(
                ["feature", "printCancelConfirmationAfterMinutes"],
                data["feature"]["printCancelConfirmationAfterMinutes"],
                min=0,
            )
        if "printCancelConfirmationAfterLayers" in data["feature"]:
            s.setInt(
                ["feature", "printCancelConfirmationAfterLayers"],
                data["feature"]["printCancelConfirmationAfterLayers"],
                min=0,
            )
        if "uploadOverwriteConfirmation" in data["feature"]:
            s.setBoolean(
                ["feature", "uploadOverwriteConfirmation"],
                data["feature"]["uploadOverwriteConfirmation"],
            )
        if "fileDeleteConfirmation" in data["feature"]:
            s.setBoolean(
                ["feature", "fileDeleteConfirmation"],
                data["feature"]["fileDeleteConfirmation"],
            )
        if "g90InfluencesExtruder" in data["feature"]:
            s.setBoolean(
                ["feature", "g90InfluencesExtruder"],
                data["feature"]["g90InfluencesExtruder"],
            )

        if api_version_matches(">=2.0.0"):
            if "autoUppercaseBlocklist" in data["feature"] and isinstance(
                data["feature"]["autoUppercaseBlocklist"], (list, tuple)
            ):
                s.set(
                    ["feature", "autoUppercaseBlocklist"],
                    data["feature"]["autoUppercaseBlocklist"],
                )
        elif "autoUppercaseBlacklist" in data["feature"] and isinstance(
            data["feature"]["autoUppercaseBlacklist"], (list, tuple)
        ):
            s.set(
                ["feature", "autoUppercaseBlocklist"],
                data["feature"]["autoUppercaseBlacklist"],
            )

        if "notifySuppressedCommands" in data["feature"]:
            value = data["feature"]["notifySuppressedCommands"]
            if value in ("info", "warn", "never"):
                s.set(["feature", "notifySuppressedCommands"], value)

        if "enableDragDropUpload" in data["feature"]:
            s.setBoolean(
                ["feature", "enableDragDropUpload"],
                data["feature"]["enableDragDropUpload"],
            )

    if "files" in data:
        if "completenessCheck" in data["files"]:
            s.setBoolean(
                ["files", "completenessCheck"], data["files"]["completenessCheck"]
            )
        if "endOfFileMarkers" in data["files"]:
            s.set(["files", "endOfFileMarkers"], data["files"]["endOfFileMarkers"])
        if "tailWindowBytes" in data["files"]:
            s.setInt(["files", "tailWindowBytes"], data["files"]["tailWindowBytes"])

    if "gcodeAnalysis" in data:
        if "runAt" in data["gcodeAnalysis"]:
            s.set(["gcodeAnalysis", "runAt"], data["gcodeAnalysis"]["runAt"])
        if "bedZ" in data["gcodeAnalysis"]:
            s.setFloat(["gcodeAnalysis", "bedZ"], data["gcodeAnalysis"]["bedZ"])

    if "serial" in data and not api_version_matches(">=2.0.0"):
        _set_serial_settings(data["serial"])

        # forward log toggle to the plugin settings path so it gets
        # persisted through on_settings_save
        if "log" in data["serial"]:
            if "plugins" not in data:
                data["plugins"] = {}
            if "serial_connector" not in data["plugins"]:
                data["plugins"]["serial_connector"] = {}
            data["plugins"]["serial_connector"]["log"] = data["serial"]["log"]

    if "temperature" in data:
        if "profiles" in data["temperature"]:
            result = []
            for profile in data["temperature"]["profiles"]:
                # The list shape is validated by _validate_settings_data.
                try:
                    profile["bed"] = int(profile["bed"])
                    profile["extruder"] = int(profile["extruder"])
                except (KeyError, TypeError, ValueError):
                    pass
                result.append(profile)
            s.set(["temperature", "profiles"], result)
        if "cutoff" in data["temperature"]:
            # Kept leniency: a cutoff below 2 is meaningless for the graph, so it
            # is ignored rather than rejected. Pinned by
            # test_temperature_cutoff_below_two_is_ignored.
            try:
                cutoff = int(data["temperature"]["cutoff"])
                if cutoff > 1:
                    s.setInt(["temperature", "cutoff"], cutoff)
            except ValueError:
                pass
        if "sendAutomatically" in data["temperature"]:
            s.setBoolean(
                ["temperature", "sendAutomatically"],
                data["temperature"]["sendAutomatically"],
            )
        if "sendAutomaticallyAfter" in data["temperature"]:
            s.setInt(
                ["temperature", "sendAutomaticallyAfter"],
                data["temperature"]["sendAutomaticallyAfter"],
                min=0,
                max=30,
            )

    if "terminalFilters" in data:
        s.set(["terminalFilters"], data["terminalFilters"])

    if "terminal" in data:
        if "showTimestamps" in data["terminal"]:
            s.setBoolean(
                ["terminal", "showTimestamps"],
                data["terminal"]["showTimestamps"],
            )

    if "system" in data:
        if "actions" in data["system"]:
            s.set(["system", "actions"], data["system"]["actions"])
        if "events" in data["system"] and not api_version_matches(">=2.0.0"):
            # Keep this! Backwards compatibility for <2.0.0, see data model docs!
            s.set(["events"], data["system"]["events"])

    if "scripts" in data:
        if "failOnBrokenBeforePrintStarted" in data["scripts"]:
            s.setBoolean(
                ["scripts", "failOnBrokenBeforePrintStarted"],
                data["scripts"]["failOnBrokenBeforePrintStarted"],
            )
        if "gcode" in data["scripts"] and isinstance(data["scripts"]["gcode"], dict):
            for name, script in data["scripts"]["gcode"].items():
                if name == "snippets":
                    continue
                if not isinstance(script, str):
                    continue
                s.saveScript(
                    "gcode", name, script.replace("\r\n", "\n").replace("\r", "\n")
                )

    if "controls" in data and isinstance(data["controls"], list):
        # Shape and required fields are validated by _validate_settings_data.
        s.set(["controls"], data["controls"])

    if "server" in data:
        if "commands" in data["server"]:
            if "systemShutdownCommand" in data["server"]["commands"]:
                s.set(
                    ["server", "commands", "systemShutdownCommand"],
                    data["server"]["commands"]["systemShutdownCommand"],
                )
            if "systemRestartCommand" in data["server"]["commands"]:
                s.set(
                    ["server", "commands", "systemRestartCommand"],
                    data["server"]["commands"]["systemRestartCommand"],
                )
            if "serverRestartCommand" in data["server"]["commands"]:
                s.set(
                    ["server", "commands", "serverRestartCommand"],
                    data["server"]["commands"]["serverRestartCommand"],
                )
        if "diskspace" in data["server"]:
            if "warning" in data["server"]["diskspace"]:
                s.setInt(
                    ["server", "diskspace", "warning"],
                    data["server"]["diskspace"]["warning"],
                )
            if "critical" in data["server"]["diskspace"]:
                s.setInt(
                    ["server", "diskspace", "critical"],
                    data["server"]["diskspace"]["critical"],
                )
            if "hysteresis" in data["server"]["diskspace"]:
                s.setInt(
                    ["server", "diskspace", "hysteresis"],
                    data["server"]["diskspace"]["hysteresis"],
                )
            if "checkInterval" in data["server"]["diskspace"]:
                s.setInt(
                    ["server", "diskspace", "checkInterval"],
                    data["server"]["diskspace"]["checkInterval"],
                )
        if "onlineCheck" in data["server"]:
            if "enabled" in data["server"]["onlineCheck"]:
                s.setBoolean(
                    ["server", "onlineCheck", "enabled"],
                    data["server"]["onlineCheck"]["enabled"],
                )
            if "interval" in data["server"]["onlineCheck"]:
                try:
                    interval = int(data["server"]["onlineCheck"]["interval"])
                    s.setInt(["server", "onlineCheck", "interval"], interval * 60)
                except ValueError:
                    pass
            if "host" in data["server"]["onlineCheck"]:
                s.set(
                    ["server", "onlineCheck", "host"],
                    data["server"]["onlineCheck"]["host"],
                )
            if "port" in data["server"]["onlineCheck"]:
                s.setInt(
                    ["server", "onlineCheck", "port"],
                    data["server"]["onlineCheck"]["port"],
                )
            if "name" in data["server"]["onlineCheck"]:
                s.set(
                    ["server", "onlineCheck", "name"],
                    data["server"]["onlineCheck"]["name"],
                )

        def processPluginBlocklistSettings(key):
            if "enabled" in data["server"][key]:
                s.setBoolean(
                    ["server", "pluginBlocklist", "enabled"],
                    data["server"][key]["enabled"],
                )
            if "url" in data["server"][key]:
                s.set(
                    ["server", "pluginBlocklist", "url"],
                    data["server"][key]["url"],
                )
            if "ttl" in data["server"][key]:
                try:
                    ttl = int(data["server"][key]["ttl"])
                    s.setInt(["server", "pluginBlocklist", "ttl"], ttl * 60)
                except ValueError:
                    pass

        if api_version_matches(">=2.0.0"):
            if "pluginBlocklist" in data["server"]:
                processPluginBlocklistSettings("pluginBlocklist")
        elif "pluginBlacklist" in data["server"]:  # legacy
            processPluginBlocklistSettings("pluginBlacklist")

        if "allowFraming" in data["server"]:
            s.setBoolean(["server", "allowFraming"], data["server"]["allowFraming"])

    if "devel" in data:
        oldLog = s.getBoolean(["devel", "pluginTimings"])
        if "pluginTimings" in data["devel"]:
            s.setBoolean(["devel", "pluginTimings"], data["devel"]["pluginTimings"])
        if oldLog and not s.getBoolean(["devel", "pluginTimings"]):
            # disable plugin timing logging to plugintimings.log
            logging.getLogger("PLUGIN_TIMINGS").debug("Disabling plugin timings logging")
            logging.getLogger("PLUGIN_TIMINGS").setLevel(logging.INFO)
        elif not oldLog and s.getBoolean(["devel", "pluginTimings"]):
            # enable plugin timing logging to plugintimings.log
            logging.getLogger("PLUGIN_TIMINGS").setLevel(logging.DEBUG)
            logging.getLogger("PLUGIN_TIMINGS").debug("Enabling plugin timings logging")

    _apply_slicing_settings(s, data)

    if "plugins" in data:
        for plugin in octoprint.plugin.plugin_manager().get_implementations(
            octoprint.plugin.SettingsPlugin
        ):
            plugin_id = plugin._identifier
            if plugin_id in data["plugins"]:
                try:
                    plugin.on_settings_save(data["plugins"][plugin_id])
                except TypeError:
                    logger.warning(
                        "Could not save settings for plugin {name} ({version}). It may have called super(...)".format(
                            name=plugin._plugin_name, version=plugin._plugin_version
                        )
                    )
                    logger.warning(
                        "in a way which has issues due to OctoPrint's dynamic reloading after plugin operations."
                    )
                    logger.warning(
                        "Please contact the plugin's author and ask to update the plugin to use a direct call like"
                    )
                    logger.warning(
                        "octoprint.plugin.SettingsPlugin.on_settings_save(self, data) instead.",
                        exc_info=True,
                    )
                except Exception:
                    logger.exception(
                        "Could not save settings for plugin {name} ({version})".format(
                            version=plugin._plugin_version, name=plugin._plugin_name
                        ),
                        extra={"plugin": plugin._identifier},
                    )


def _apply_slicing_settings(s, data):
    if "slicing" in data:
        if "defaultSlicer" in data["slicing"]:
            s.set(["slicing", "defaultSlicer"], data["slicing"]["defaultSlicer"])


# pre 2.0.0 settings API still contains serial settings, backwards compatibility layer starts here


def _get_serial_settings():
    from octoprint.printer.connection import ConnectedPrinter

    s = settings()

    serial_connector = ConnectedPrinter.find("serial")
    if serial_connector:
        connection_options = serial_connector.connection_options()
    else:
        connection_options = {}

    preferred_connection_connector = s.get(
        ["printerConnection", "preferred", "connector"]
    )
    preferred_connection_params = {}
    if preferred_connection_connector == "serial":
        preferred_connection_params = s.get(
            ["printerConnection", "preferred", "parameters"]
        )

    result = {
        "port": preferred_connection_params.get("port"),
        "baudrate": preferred_connection_params.get("baudrate"),
        "exclusive": s.getBoolean(["plugins", "serial_connector", "exclusive"]),
        "lowLatency": s.getBoolean(["plugins", "serial_connector", "lowLatency"]),
        "portOptions": connection_options.get("port", []),
        "baudrateOptions": connection_options.get("baudrate", []),
        "autoconnect": s.getBoolean(["printerConnection", "autoconnect"]),
        "timeoutConnection": s.getFloat(
            ["plugins", "serial_connector", "timeout", "connection"]
        ),
        "timeoutDetectionFirst": s.getFloat(
            ["plugins", "serial_connector", "timeout", "detectionFirst"]
        ),
        "timeoutDetectionConsecutive": s.getFloat(
            ["plugins", "serial_connector", "timeout", "detectionConsecutive"]
        ),
        "timeoutCommunication": s.getFloat(
            ["plugins", "serial_connector", "timeout", "communication"]
        ),
        "timeoutCommunicationBusy": s.getFloat(
            ["plugins", "serial_connector", "timeout", "communicationBusy"]
        ),
        "timeoutTemperature": s.getFloat(
            ["plugins", "serial_connector", "timeout", "temperature"]
        ),
        "timeoutTemperatureTargetSet": s.getFloat(
            ["plugins", "serial_connector", "timeout", "temperatureTargetSet"]
        ),
        "timeoutTemperatureAutoreport": s.getFloat(
            ["plugins", "serial_connector", "timeout", "temperatureAutoreport"]
        ),
        "timeoutSdStatus": s.getFloat(
            ["plugins", "serial_connector", "timeout", "sdStatus"]
        ),
        "timeoutSdStatusAutoreport": s.getFloat(
            ["plugins", "serial_connector", "timeout", "sdStatusAutoreport"]
        ),
        "timeoutPosAutoreport": s.getFloat(
            ["plugins", "serial_connector", "timeout", "posAutoreport"]
        ),
        "timeoutBaudrateDetectionPause": s.getFloat(
            ["plugins", "serial_connector", "timeout", "baudrateDetectionPause"]
        ),
        "timeoutPositionLogWait": s.getFloat(
            ["plugins", "serial_connector", "timeout", "positionLogWait"]
        ),
        "log": s.getBoolean(["plugins", "serial_connector", "log"]),
        "additionalPorts": s.get(["plugins", "serial_connector", "additionalPorts"]),
        "additionalBaudrates": s.get(
            ["plugins", "serial_connector", "additionalBaudrates"]
        ),
        "blacklistedPorts": s.get(["plugins", "serial_connector", "blocklistedPorts"]),
        "blacklistedBaudrates": s.get(
            ["plugins", "serial_connector", "blocklistedBaudrates"]
        ),
        "longRunningCommands": s.get(
            ["plugins", "serial_connector", "longRunningCommands"]
        ),
        "checksumRequiringCommands": s.get(
            ["plugins", "serial_connector", "checksumRequiringCommands"]
        ),
        "blockedCommands": s.get(["plugins", "serial_connector", "blockedCommands"]),
        "ignoredCommands": s.get(["plugins", "serial_connector", "ignoredCommands"]),
        "pausingCommands": s.get(["plugins", "serial_connector", "pausingCommands"]),
        "sdCancelCommand": s.get(["plugins", "serial_connector", "sdCancelCommand"]),
        "emergencyCommands": s.get(["plugins", "serial_connector", "emergencyCommands"]),
        "helloCommand": s.get(["plugins", "serial_connector", "helloCommand"]),
        "ignoreErrorsFromFirmware": s.get(
            ["plugins", "serial_connector", "errorHandling"]
        )
        == "ignore",
        "disconnectOnErrors": s.get(["plugins", "serial_connector", "errorHandling"])
        == "disconnect",
        "triggerOkForM29": s.getBoolean(
            ["plugins", "serial_connector", "triggerOkForM29"]
        ),
        "logPositionOnPause": s.getBoolean(
            ["plugins", "serial_connector", "logPositionOnPause"]
        ),
        "logPositionOnCancel": s.getBoolean(
            ["plugins", "serial_connector", "logPositionOnCancel"]
        ),
        "abortHeatupOnCancel": s.getBoolean(
            ["plugins", "serial_connector", "abortHeatupOnCancel"]
        ),
        "supportResendsWithoutOk": s.get(
            ["plugins", "serial_connector", "supportResendsWithoutOk"]
        ),
        "waitForStart": s.getBoolean(
            ["plugins", "serial_connector", "waitForStartOnConnect"]
        ),
        "waitToLoadSdFileList": s.getBoolean(
            ["plugins", "serial_connector", "waitToLoadSdFileList"]
        ),
        "alwaysSendChecksum": s.get(["plugins", "serial_connector", "sendChecksum"])
        == "always",
        "neverSendChecksum": s.get(["plugins", "serial_connector", "sendChecksum"])
        == "never",
        "sendChecksumWithUnknownCommands": s.getBoolean(
            ["plugins", "serial_connector", "sendChecksumWithUnknownCommands"]
        ),
        "unknownCommandsNeedAck": s.getBoolean(
            ["plugins", "serial_connector", "unknownCommandsNeedAck"]
        ),
        "sdRelativePath": s.getBoolean(["plugins", "serial_connector", "sdRelativePath"]),
        "sdAlwaysAvailable": s.getBoolean(
            ["plugins", "serial_connector", "sdAlwaysAvailable"]
        ),
        "sdLowerCase": s.getBoolean(["plugins", "serial_connector", "sdLowerCase"]),
        "repetierTargetTemp": s.getBoolean(
            ["plugins", "serial_connector", "repetierTargetTemp"]
        ),
        "externalHeatupDetection": s.getBoolean(
            ["plugins", "serial_connector", "externalHeatupDetection"]
        ),
        "firmwareDetection": s.getBoolean(
            ["plugins", "serial_connector", "firmwareDetection"]
        ),
        "blockWhileDwelling": s.getBoolean(
            ["plugins", "serial_connector", "blockWhileDwelling"]
        ),
        "useParityWorkaround": s.get(
            ["plugins", "serial_connector", "useParityWorkaround"]
        ),
        "sanityCheckTools": s.getBoolean(
            ["plugins", "serial_connector", "sanityCheckTools"]
        ),
        "notifySuppressedCommands": s.get(["feature", "notifySuppressedCommands"]),
        "sendM112OnError": s.getBoolean(
            ["plugins", "serial_connector", "sendM112OnError"]
        ),
        "disableSdPrintingDetection": s.getBoolean(
            ["plugins", "serial_connector", "disableSdPrintingDetection"]
        ),
        "ackMax": s.getInt(["plugins", "serial_connector", "ackMax"]),
        "maxTimeoutsIdle": s.getInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "idle"]
        ),
        "maxTimeoutsPrinting": s.getInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "printing"]
        ),
        "maxTimeoutsLong": s.getInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "long"]
        ),
        "capAutoreportTemp": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_temp"]
        ),
        "capAutoreportSdStatus": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_sdstatus"]
        ),
        "capAutoreportPos": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_pos"]
        ),
        "capBusyProtocol": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "busy_protocol"]
        ),
        "capEmergencyParser": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "emergency_parser"]
        ),
        "capExtendedM20": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "extended_m20"]
        ),
        "capLfnWrite": s.getBoolean(
            ["plugins", "serial_connector", "capabilities", "lfn_write"]
        ),
        "resendRatioThreshold": s.getInt(
            ["plugins", "serial_connector", "resendRatioThreshold"]
        ),
        "resendRatioStart": s.getInt(["plugins", "serial_connector", "resendRatioStart"]),
        "ignoreEmptyPorts": s.getBoolean(
            ["plugins", "serial_connector", "ignoreEmptyPorts"]
        ),
        "encoding": s.get(["plugins", "serial_connector", "encoding"]),
        "enableShutdownActionCommand": s.get(
            ["plugins", "serial_connector", "enableShutdownActionCommand"]
        ),
    }

    restricted_paths = {
        Permissions.SETTINGS: [
            [key] for key in result.keys() if key not in ("log", "ignoreEmptyPorts")
        ]
    }

    return apply_path_restrictions(
        result, restricted_paths, current_user, keep_leaves=True
    )


def _set_serial_settings(data: dict[str, Any]):
    s = settings()

    # if we see autoconnect, port or baudrate coming in, set the related settings on
    # the printerConnection subtree
    if "autoconnect" in data:
        s.setBoolean(["printerConnection", "autoconnect"], data["autoconnect"])
    if "port" in data or "baudrate" in data:
        s.set(["printerConnection", "preferred", "connector"], "serial")
        s.set(
            ["printerConnection", "preferred", "parameters"],
            {"port": data.get("port", "AUTO"), "baudrate": data.get("baudrate")},
        )

    # handle the other serial settings
    if "exclusive" in data:
        s.setBoolean(["plugins", "serial_connector", "exclusive"], data["exclusive"])
    if "lowLatency" in data:
        s.setBoolean(["plugins", "serial_connector", "lowLatency"], data["lowLatency"])
    if "timeoutConnection" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "connection"],
            data["timeoutConnection"],
            min=1.0,
        )
    if "timeoutDetectionFirst" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "detectionFirst"],
            data["timeoutDetectionFirst"],
            min=1.0,
        )
    if "timeoutDetectionConsecutive" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "detectionConsecutive"],
            data["timeoutDetectionConsecutive"],
            min=1.0,
        )
    if "timeoutCommunication" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "communication"],
            data["timeoutCommunication"],
            min=1.0,
        )
    if "timeoutCommunicationBusy" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "communicationBusy"],
            data["timeoutCommunicationBusy"],
            min=1.0,
        )
    if "timeoutTemperature" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "temperature"],
            data["timeoutTemperature"],
            min=1.0,
        )
    if "timeoutTemperatureTargetSet" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "temperatureTargetSet"],
            data["timeoutTemperatureTargetSet"],
            min=1.0,
        )
    if "timeoutTemperatureAutoreport" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "temperatureAutoreport"],
            data["timeoutTemperatureAutoreport"],
            min=0.0,
        )
    if "timeoutSdStatus" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "sdStatus"],
            data["timeoutSdStatus"],
            min=1.0,
        )
    if "timeoutSdStatusAutoreport" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "sdStatusAutoreport"],
            data["timeoutSdStatusAutoreport"],
            min=0.0,
        )
    if "timeoutPosAutoreport" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "posAutoreport"],
            data["timeoutPosAutoreport"],
            min=0.0,
        )
    if "timeoutBaudrateDetectionPause" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "baudrateDetectionPause"],
            data["timeoutBaudrateDetectionPause"],
            min=0.0,
        )
    if "timeoutPositionLogWait" in data:
        s.setFloat(
            ["plugins", "serial_connector", "timeout", "positionLogWait"],
            data["timeoutPositionLogWait"],
            min=1.0,
        )
    if "additionalPorts" in data and isinstance(data["additionalPorts"], (list, tuple)):
        s.set(["plugins", "serial_connector", "additionalPorts"], data["additionalPorts"])
    if "additionalBaudrates" in data and isinstance(
        data["additionalBaudrates"], (list, tuple)
    ):
        s.set(
            ["plugins", "serial_connector", "additionalBaudrates"],
            data["additionalBaudrates"],
        )
    if "blacklistedPorts" in data and isinstance(data["blacklistedPorts"], (list, tuple)):
        s.set(
            ["plugins", "serial_connector", "blocklistedPorts"], data["blacklistedPorts"]
        )
    if "blacklistedBaudrates" in data and isinstance(
        data["blacklistedBaudrates"], (list, tuple)
    ):
        s.set(
            ["plugins", "serial_connector", "blocklistedBaudrates"],
            data["blacklistedBaudrates"],
        )
    if "longRunningCommands" in data and isinstance(
        data["longRunningCommands"], (list, tuple)
    ):
        s.set(
            ["plugins", "serial_connector", "longRunningCommands"],
            data["longRunningCommands"],
        )
    if "checksumRequiringCommands" in data and isinstance(
        data["checksumRequiringCommands"], (list, tuple)
    ):
        s.set(
            ["plugins", "serial_connector", "checksumRequiringCommands"],
            data["checksumRequiringCommands"],
        )
    if "blockedCommands" in data and isinstance(data["blockedCommands"], (list, tuple)):
        s.set(["plugins", "serial_connector", "blockedCommands"], data["blockedCommands"])
    if "ignoredCommands" in data and isinstance(data["ignoredCommands"], (list, tuple)):
        s.set(["plugins", "serial_connector", "ignoredCommands"], data["ignoredCommands"])
    if "pausingCommands" in data and isinstance(data["pausingCommands"], (list, tuple)):
        s.set(["plugins", "serial_connector", "pausingCommands"], data["pausingCommands"])
    if "sdCancelCommand" in data:
        s.set(["plugins", "serial_connector", "sdCancelCommand"], data["sdCancelCommand"])
    if "emergencyCommands" in data and isinstance(
        data["emergencyCommands"], (list, tuple)
    ):
        s.set(
            ["plugins", "serial_connector", "emergencyCommands"],
            data["emergencyCommands"],
        )
    if "helloCommand" in data:
        s.set(["plugins", "serial_connector", "helloCommand"], data["helloCommand"])
    if "disconnectOnErrors" in data or "ignoreErrorsFromFirmware" in data:
        if data.get("disconnectOnErrors", False):
            value = "disconnect"
        elif data.get("ignoreErrorsFromFirmware", False):
            value = "ignore"
        else:
            value = "cancel"
        s.set(["plugins", "serial_connector", "errorHandling"], value)
    if "triggerOkForM29" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "triggerOkForM29"], data["triggerOkForM29"]
        )
    if "supportResendsWithoutOk" in data:
        value = data["supportResendsWithoutOk"]
        if value in ("always", "detect", "never"):
            s.set(["plugins", "serial_connector", "supportResendsWithoutOk"], value)
    if "waitForStart" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "waitForStartOnConnect"], data["waitForStart"]
        )
    if "waitToLoadSdFileList" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "waitToLoadSdFileList"],
            data["waitToLoadSdFileList"],
        )
    if "alwaysSendChecksum" in data or "neverSendChecksum" in data:
        if data.get("alwaysSendChecksum", False):
            value = "always"
        elif data.get("neverSendChecksum", False):
            value = "never"
        else:
            value = "print"
        s.set(["plugins", "serial_connector", "sendChecksum"], value)
    if "sendChecksumWithUnknownCommands" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "sendChecksumWithUnknownCommands"],
            data["sendChecksumWithUnknownCommands"],
        )
    if "unknownCommandsNeedAck" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "unknownCommandsNeedAck"],
            data["unknownCommandsNeedAck"],
        )
    if "sdRelativePath" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "sdRelativePath"], data["sdRelativePath"]
        )
    if "sdAlwaysAvailable" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "sdAlwaysAvailable"],
            data["sdAlwaysAvailable"],
        )
    if "sdLowerCase" in data:
        s.setBoolean(["plugins", "serial_connector", "sdLowerCase"], data["sdLowerCase"])
    if "repetierTargetTemp" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "repetierTargetTemp"],
            data["repetierTargetTemp"],
        )
    if "externalHeatupDetection" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "externalHeatupDetection"],
            data["externalHeatupDetection"],
        )
    if "firmwareDetection" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "firmwareDetection"],
            data["firmwareDetection"],
        )
    if "blockWhileDwelling" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "blockWhileDwelling"],
            data["blockWhileDwelling"],
        )
    if "useParityWorkaround" in data:
        value = data["useParityWorkaround"]
        if value in ("always", "detect", "never"):
            s.set(["plugins", "serial_connector", "useParityWorkaround"], value)
    if "sanityCheckTools" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "sanityCheckTools"], data["sanityCheckTools"]
        )
    if "notifySuppressedCommands" in data:
        value = data["notifySuppressedCommands"]
        if value in ("info", "warn", "never"):
            s.set(["feature", "notifySuppressedCommands"], value)
    if "sendM112OnError" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "sendM112OnError"], data["sendM112OnError"]
        )
    if "disableSdPrintingDetection" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "disableSdPrintingDetection"],
            data["disableSdPrintingDetection"],
        )
    if "ackMax" in data:
        s.setInt(["plugins", "serial_connector", "ackMax"], data["ackMax"])
    if "logPositionOnPause" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "logPositionOnPause"],
            data["logPositionOnPause"],
        )
    if "logPositionOnCancel" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "logPositionOnCancel"],
            data["logPositionOnCancel"],
        )
    if "abortHeatupOnCancel" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "abortHeatupOnCancel"],
            data["abortHeatupOnCancel"],
        )
    if "maxTimeoutsIdle" in data:
        s.setInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "idle"],
            data["maxTimeoutsIdle"],
        )
    if "maxTimeoutsPrinting" in data:
        s.setInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "printing"],
            data["maxTimeoutsPrinting"],
        )
    if "maxTimeoutsLong" in data:
        s.setInt(
            ["plugins", "serial_connector", "maxCommunicationTimeouts", "long"],
            data["maxTimeoutsLong"],
        )
    if "capAutoreportTemp" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_temp"],
            data["capAutoreportTemp"],
        )
    if "capAutoreportSdStatus" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_sdstatus"],
            data["capAutoreportSdStatus"],
        )
    if "capAutoreportPos" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "autoreport_pos"],
            data["capAutoreportPos"],
        )
    if "capBusyProtocol" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "busy_protocol"],
            data["capBusyProtocol"],
        )
    if "capEmergencyParser" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "emergency_parser"],
            data["capEmergencyParser"],
        )
    if "capExtendedM20" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "extended_m20"],
            data["capExtendedM20"],
        )
    if "capLfnWrite" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "capabilities", "lfn_write"],
            data["capLfnWrite"],
        )
    if "resendRatioThreshold" in data:
        s.setInt(
            ["plugins", "serial_connector", "resendRatioThreshold"],
            data["resendRatioThreshold"],
        )
    if "resendRatioStart" in data:
        s.setInt(
            ["plugins", "serial_connector", "resendRatioStart"], data["resendRatioStart"]
        )
    if "ignoreEmptyPorts" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "ignoreEmptyPorts"], data["ignoreEmptyPorts"]
        )

    if "encoding" in data:
        s.set(["plugins", "serial_connector", "encoding"], data["encoding"])

    if "enableShutdownActionCommand" in data:
        s.setBoolean(
            ["plugins", "serial_connector", "enableShutdownActionCommand"],
            data["enableShutdownActionCommand"],
        )
