__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

from flask import jsonify

from octoprint.access.permissions import Permissions, can_for_printer
from octoprint.server import current_user
from octoprint.server.api import api
from octoprint.server.util.printer_resolution import (
    UnknownPrinterError,
    abort_unknown_printer,
    registry,
    resolve_printer,
)


def _printer_entry(printer_id, target):
    reg = registry()
    metadata = reg.metadata(printer_id) if reg is not None else {}
    name = (
        metadata.get("name")
        or getattr(target, "printer_name", None)
        or printer_id
    )
    profile = metadata.get("printerProfile") or getattr(
        target, "printer_profile_id", None
    )

    try:
        current_data = target.get_current_data()
    except Exception:
        current_data = {}
    state = current_data.get("state") if isinstance(current_data, dict) else None

    entry = {
        "id": printer_id,
        "name": name,
        "default": printer_id == "default",
        "printerProfile": profile,
        "connector": metadata.get("connector"),
        "state": state,
        "webcam": getattr(target, "webcam_assignment", None)
        or metadata.get("webcam")
        or {},
    }
    if printer_id != "default":
        entry["printer_id"] = printer_id
    return entry


@api.route("/printers", methods=["GET"])
@Permissions.STATUS.require(403)
def listPrinters():
    reg = registry()
    if reg is None:
        return jsonify(printers=[])
    entries = [
        _printer_entry(printer_id, target)
        for printer_id, target in reg.items()
        if can_for_printer(current_user, Permissions.STATUS, printer_id)
    ]
    return jsonify(printers=entries)


@api.route("/printers/<printer_id>", methods=["GET"])
@Permissions.STATUS.require(403)
def getPrinter(printer_id):
    try:
        target, resolved_id = resolve_printer(printer_id)
    except UnknownPrinterError:
        return abort_unknown_printer()

    if not can_for_printer(current_user, Permissions.STATUS, resolved_id):
        from flask import abort

        abort(403)

    entry = _printer_entry(resolved_id, target)
    try:
        current_data = target.get_current_data()
    except Exception:
        current_data = {}
    if isinstance(current_data, dict):
        current_data = dict(current_data)
        current_data.pop("printer_id", None)
        entry["current"] = current_data
    return jsonify(entry)
