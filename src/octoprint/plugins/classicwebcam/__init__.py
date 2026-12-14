__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

import threading

import requests
import requests.auth
from flask_babel import gettext

import octoprint.access
import octoprint.access.permissions
import octoprint.plugin
from octoprint.schema.webcam import RatioEnum, Webcam, WebcamCompatibility
from octoprint.webcams import WebcamNotAbleToTakeSnapshotException


class ClassicWebcamPlugin(
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.WebcamProviderPlugin,
    octoprint.plugin.WizardPlugin,
):
    def __init__(self):
        self._capture_mutex = threading.Lock()
        self._webcam_name = "classic"

    # ~~ TemplatePlugin API

    def get_assets(self):
        return {
            "js": [
                "js/classicwebcam.js",
                "js/classicwebcam_settings.js",
                "js/classicwebcam_wizard.js",
            ],
            "less": ["less/classicwebcam.less"],
            "css": ["css/classicwebcam.css"],
        }

    def get_template_configs(self):
        return [
            {
                "type": "settings",
                "template": "classicwebcam_settings.jinja2",
                "custom_bindings": True,
            },
            {
                "type": "webcam",
                "name": "Classic Webcam",
                "template": "classicwebcam_webcam.jinja2",
                "custom_bindings": True,
                "suffix": "_real",
            },
            {
                "type": "wizard",
                "name": "Classic Webcam Wizard",
                "template": "classicwebcam_wizard.jinja2",
                "suffix": "_wizard",
            },
        ]

    # ~~ WebcamProviderPlugin API

    def _effective_settings(self, overlay=None):
        values = {}
        for key, default in self.get_settings_defaults().items():
            value = self._settings.get([key])
            values[key] = default if value is None else value
        if overlay:
            for key, value in overlay.items():
                if key in values and value is not None:
                    values[key] = value
        return values

    def _printer_overlays(self):
        global_get = getattr(self._settings, "global_get", None)
        if not callable(global_get):
            return {}
        configured = global_get(["printers"]) or {}
        overlays = {}
        if isinstance(configured, dict):
            for printer_id, printer_config in configured.items():
                if printer_id == "default" or not isinstance(printer_config, dict):
                    continue
                plugins = printer_config.get("plugins") or {}
                overlay = (
                    plugins.get("classicwebcam") if isinstance(plugins, dict) else None
                )
                if overlay:
                    overlays[printer_id] = (
                        printer_config.get("name") or printer_id,
                        overlay,
                    )
        return overlays

    def _build_webcam(self, name, display_name, values):
        streamRatio = values.get("streamRatio")
        if streamRatio == "4:3":
            streamRatio = RatioEnum.four_three
        else:
            streamRatio = RatioEnum.sixteen_nine
        webRtcServers = values.get("streamWebrtcIceServers")
        cacheBuster = bool(values.get("cacheBuster"))
        stream = values.get("stream") or ""
        snapshot = values.get("snapshot") or ""
        try:
            streamTimeout = int(values.get("streamTimeout"))
        except Exception:
            streamTimeout = 5
        try:
            snapshotTimeout = int(values.get("snapshotTimeout"))
        except Exception:
            snapshotTimeout = 5

        return Webcam(
            name=name,
            displayName=display_name,
            flipH=bool(values.get("flipH")),
            flipV=bool(values.get("flipV")),
            rotate90=bool(values.get("rotate90")),
            snapshotDisplay=snapshot,
            canSnapshot=bool(snapshot and snapshot.strip() != ""),
            compat=WebcamCompatibility(
                stream=stream,
                streamTimeout=streamTimeout,
                streamRatio=streamRatio,
                cacheBuster=cacheBuster,
                streamWebrtcIceServers=webRtcServers,
                snapshot=snapshot,
                snapshotTimeout=snapshotTimeout,
                snapshotSslValidation=bool(values.get("snapshotSslValidation")),
            ),
            extras={
                "stream": stream,
                "streamTimeout": streamTimeout,
                "streamRatio": streamRatio,
                "streamWebrtcIceServers": webRtcServers,
                "cacheBuster": cacheBuster,
            },
        )

    def get_webcam_configurations(self):
        configurations = [
            self._build_webcam("classic", "Classic Webcam", self._effective_settings())
        ]
        # Additional per-printer configurations from printers.<id>.plugins.classicwebcam
        # overlays; assign them via printers.<id>.webcam.defaultWebcam/snapshotWebcam.
        for printer_id, (display, overlay) in self._printer_overlays().items():
            configurations.append(
                self._build_webcam(
                    f"classic_{printer_id}",
                    f"Classic Webcam ({display})",
                    self._effective_settings(overlay),
                )
            )
        return configurations

    def _values_for_webcam(self, webcam=None):
        name = getattr(webcam, "name", None) or (
            webcam if isinstance(webcam, str) else None
        )
        if name and name.startswith("classic_"):
            printer_id = name[len("classic_") :]
            overlay = self._printer_overlays().get(printer_id)
            if overlay is not None:
                return self._effective_settings(overlay[1])
        return self._effective_settings()

    def _get_snapshot_url(self, webcam=None):
        return self._values_for_webcam(webcam).get("snapshot")

    def _get_stream_url(self):
        return self._settings.get(["stream"])

    def _can_snapshot(self, webcam=None):
        snapshot = self._get_snapshot_url(webcam)
        return snapshot is not None and snapshot.strip() != ""

    def take_webcam_snapshot(self, webcam=None):
        values = self._values_for_webcam(webcam)
        snapshot_url = values.get("snapshot")
        webcam_name = getattr(webcam, "name", None) or self._webcam_name
        if not snapshot_url or snapshot_url.strip() == "":
            raise WebcamNotAbleToTakeSnapshotException(webcam_name)

        with self._capture_mutex:
            self._logger.debug(f"Capturing image from {snapshot_url}")

            auth = values.get("snapshotAuth")

            try:
                snapshot_timeout = int(values.get("snapshotTimeout"))
            except Exception:
                snapshot_timeout = 5
            params = {
                "stream": True,
                "timeout": snapshot_timeout,
                "verify": bool(values.get("snapshotSslValidation")),
            }
            if auth in ["basic", "digest"]:
                username = values.get("snapshotUsername")
                password = values.get("snapshotPassword")

                if auth == "basic":
                    params["auth"] = requests.auth.HTTPBasicAuth(username, password)
                elif auth == "digest":
                    params["auth"] = requests.auth.HTTPDigestAuth(username, password)
            elif auth == "bearer":
                token = values.get("snapshotBearerToken")
                params["headers"] = {"Authorization": f"Bearer {token}"}

            r = requests.get(snapshot_url, **params)
            r.raise_for_status()
            return r.iter_content(chunk_size=1024)

    # ~~ SettingsPlugin API

    def get_settings_defaults(self):
        return {
            "flipH": False,
            "flipV": False,
            "rotate90": False,
            "stream": "",
            "streamTimeout": 5,
            "streamRatio": "16:9",
            "streamWebrtcIceServers": ["stun:stun.l.google.com:19302"],
            "snapshot": "",
            "cacheBuster": False,
            "snapshotSslValidation": True,
            "snapshotAuth": "none",
            "snapshotUsername": "",
            "snapshotPassword": "",
            "snapshotBearerToken": "",
            "snapshotTimeout": 5,
        }

    def get_settings_restricted_paths(self):
        return {
            octoprint.access.permissions.Permissions.SETTINGS: [
                ["snapshotAuth"],
                ["snapshotUsername"],
                ["snapshotPassword"],
                ["snapshotBearerToken"],
            ]
        }

    def get_settings_version(self):
        return 1

    def on_settings_save(self, data):
        dirty = False
        if "streamTimeout" in data:
            self._settings.set_int(["streamTimeout"], data.pop("streamTimeout"))
            dirty = True
        if "snapshotTimeout" in data:
            self._settings.set_int(["snapshotTimeout"], data.pop("snapshotTimeout"))
            dirty = True
        if dirty:
            self._settings.save()

        return super().on_settings_save(data)

    def on_settings_migrate(self, target, current):
        if current is None:
            config = self._settings.global_get(["webcam"])
            if config:
                self._logger.info(
                    "Migrating settings from webcam to plugins.classicwebcam..."
                )

                # flipH
                self._settings.set_boolean(["flipH"], config.get("flipH", False))
                self._settings.global_remove(["webcam", "flipH"])

                # flipV
                self._settings.set_boolean(["flipV"], config.get("flipV", False))
                self._settings.global_remove(["webcam", "flipV"])

                # rotate90
                self._settings.set_boolean(["rotate90"], config.get("rotate90", False))
                self._settings.global_remove(["webcam", "rotate90"])

                # stream
                self._settings.set(["stream"], config.get("stream", ""))
                self._settings.global_remove(["webcam", "stream"])

                # streamTimeout
                self._settings.set_int(["streamTimeout"], config.get("streamTimeout", 5))
                self._settings.global_remove(["webcam", "streamTimeout"])

                # streamRatio
                self._settings.set(["streamRatio"], config.get("streamRatio", "16:9"))
                self._settings.global_remove(["webcam", "streamRatio"])

                # streamWebrtcIceServers
                self._settings.set(
                    ["streamWebrtcIceServers"],
                    config.get(
                        "streamWebrtcIceServers", ["stun:stun.l.google.com:19302"]
                    ),
                )
                self._settings.global_remove(["webcam", "streamWebrtcIceServers"])

                # snapshot
                self._settings.set(["snapshot"], config.get("snapshot", ""))
                self._settings.global_remove(["webcam", "snapshot"])

                # cacheBuster
                self._settings.set_boolean(
                    ["cacheBuster"], config.get("cacheBuster", False)
                )
                self._settings.global_remove(["webcam", "cacheBuster"])

                # snapshotTimeout
                self._settings.set_int(
                    ["snapshotTimeout"], config.get("snapshotTimeout", 5)
                )
                self._settings.global_remove(["webcam", "snapshotTimeout"])

                # snapshotSslValidation
                self._settings.set_boolean(
                    ["snapshotSslValidation"], config.get("snapshotSslValidation", True)
                )
                self._settings.global_remove(["webcam", "snapshotSslValidation"])

    # ~~ WizardPlugin API

    def is_wizard_required(self):
        required = (
            not self._get_stream_url()
            or not self._get_snapshot_url()
            or not self._settings.global_get(["webcam", "ffmpegPath"])
        )
        firstrun = self._settings.global_get(["server", "firstRun"])
        return required and firstrun

    def get_wizard_version(self):
        return 1


__plugin_name__ = gettext("Classic Webcam")
__plugin_author__ = "Christian Würthner"
__plugin_description__ = "Provides a simple webcam viewer in OctoPrint's UI, images provided by an MJPEG webcam."
__plugin_disabling_discouraged__ = gettext(
    "This plugin provides the standard webcam in OctoPrint. If you do not have any other plugin providing a webcam set up, the webcam section in the control tab will no longer be visible."
)
__plugin_license__ = "AGPLv3"
__plugin_pythoncompat__ = ">=3.10,<4"
__plugin_implementation__ = ClassicWebcamPlugin()
