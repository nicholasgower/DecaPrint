__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Helpers for addressing a specific printer in API requests.

A printer is addressed by an optional ``printer_id`` (path segment of the
``/printers/<id>/...`` alias routes, JSON body field, ``?printer_id=`` query
parameter, or ``X-Printer-Id`` header, in that precedence order). When absent,
the legacy default printer is used and behaviour is identical to a
single-printer DecaPrint. Unknown ids raise :class:`UnknownPrinterError`,
which handlers translate to ``404``.
"""


class UnknownPrinterError(LookupError):
    pass


def registry():
    from octoprint.server import printers

    return printers


def multi_printer_enabled():
    reg = registry()
    return reg is not None and len(reg) > 1


def resolve_printer(printer_id=None):
    """Returns ``(printer, printer_id)`` for the requested id (default when omitted)."""
    from octoprint.server import printer as default_printer

    if printer_id is None:
        printer_id = "default"
    printer_id = str(printer_id)

    reg = registry()
    if reg is not None:
        try:
            return reg.resolve(printer_id), printer_id
        except KeyError:
            raise UnknownPrinterError(printer_id) from None
    if printer_id == "default":
        return default_printer, printer_id
    raise UnknownPrinterError(printer_id)


def printer_id_from_data(data):
    if isinstance(data, dict):
        value = data.get("printer_id")
        if value:
            return str(value)
    return None


def printer_id_from_request(flask_request=None, data=None, path_printer_id=None):
    if path_printer_id:
        return str(path_printer_id)
    from_data = printer_id_from_data(data)
    if from_data:
        return from_data
    if flask_request is not None:
        from_args = flask_request.args.get("printer_id")
        if from_args:
            return str(from_args)
        from_header = flask_request.headers.get("X-Printer-Id")
        if from_header:
            return str(from_header)
        # form-encoded requests (e.g. multipart uploads)
        try:
            from_form = flask_request.form.get("printer_id")
        except Exception:
            from_form = None
        if from_form:
            return str(from_form)
    return None


def resolve_from_request(flask_request=None, data=None, path_printer_id=None):
    printer_id = printer_id_from_request(
        flask_request=flask_request, data=data, path_printer_id=path_printer_id
    )
    target, resolved_id = resolve_printer(printer_id)
    return target, resolved_id, printer_id is not None


def abort_unknown_printer():
    from flask import abort

    abort(404, description="Unknown printer")


def has_printer_restriction(user, printer_id):
    if user is None or printer_id is None:
        return False
    sources = [user]
    sources.extend(getattr(user, "groups", None) or [])
    for source in sources:
        pp = getattr(source, "printer_permissions", None) or {}
        if isinstance(pp, dict) and printer_id in pp:
            return True
    return False


def check_printer_permission(permission, printer_id):
    """
    Enforces an optional per-printer restriction (hybrid model C) on top of the
    global permission already enforced by route decorators. No-op when no
    restriction is configured for this user/printer, so default behaviour is
    unchanged; aborts with 403 when a restriction exists and does not grant
    the permission for this printer.
    """
    from flask import abort
    from flask_login import current_user

    from octoprint.access.permissions import can_for_printer

    if printer_id is None:
        return
    try:
        user = current_user
    except Exception:
        return
    if user is None:
        return
    if not has_printer_restriction(user, printer_id):
        return
    if not can_for_printer(user, permission, printer_id):
        abort(403)


def stamp_printer_id(payload, printer_id, explicit=False):
    """
    Adds ``printer_id`` to a response payload when the request explicitly
    addressed a printer or when more than one printer is configured (and the
    target is not the default printer). Keeps single-printer responses
    byte-identical to the historic shape.
    """
    if isinstance(payload, dict) and printer_id and printer_id != "default":
        if explicit or multi_printer_enabled():
            payload["printer_id"] = printer_id
    return payload
