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

import logging
import threading

_logger = logging.getLogger(__name__)
_sync_lock = threading.RLock()
_command_triggers = {}
_command_triggers_lock = threading.RLock()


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


def can_access_storage(user, storage, permission):
    """
    Returns whether ``user`` may access ``storage`` for ``permission``. Storages
    that are not printer SD storages are always allowed (their global route
    permission is enforced by the route decorator); ``printer`` and
    ``printer_<id>`` storages are checked against the per-printer restriction
    for the owning printer.
    """
    from octoprint.access.permissions import can_for_printer
    from octoprint.printer.registry import printer_id_from_storage_key

    printer_id = printer_id_from_storage_key(storage)
    if printer_id is None:
        return True
    return can_for_printer(user, permission, printer_id)


def check_storage_permission(permission, storage):
    """Aborts with 403 when the current user may not access a printer SD storage."""
    from flask import abort
    from flask_login import current_user

    if can_access_storage(current_user, storage, permission):
        return
    abort(403)


def printer_config_metadata(printer_id, printer_config):
    """
    Returns ``(metadata, webcam_assignment)`` derived from one printers.<id>
    configuration entry. Shared by startup, runtime reconciliation and API
    metadata display.
    """
    if not isinstance(printer_config, dict):
        printer_config = {}
    connection_config = printer_config.get("connection") or {}
    if not isinstance(connection_config, dict):
        connection_config = {}
    preferred = connection_config.get("preferred") or {}
    if not isinstance(preferred, dict):
        preferred = {}
    webcam_config = printer_config.get("webcam") or {}
    if not isinstance(webcam_config, dict):
        webcam_config = {}
    webcam_assignment = {
        key: value for key, value in webcam_config.items() if value is not None
    }
    default_name = "Default printer" if printer_id == "default" else printer_id
    metadata = {
        "name": printer_config.get("name") or default_name,
        "printerProfile": printer_config.get("printerProfile"),
        "connector": preferred.get("connector"),
        "webcam": webcam_assignment,
    }
    return metadata, webcam_assignment


def _default_printer_factory(printer_id, printer_config):
    import octoprint.server as server_module
    from octoprint.printer.standard import Printer, _AnalysisPauseCoordinator

    coordinator = getattr(
        getattr(server_module, "printer", None), "_analysis_coordinator", None
    )
    if coordinator is None:
        coordinator = _AnalysisPauseCoordinator(server_module.analysisQueue)

    _metadata, webcam_assignment = printer_config_metadata(printer_id, printer_config)
    return Printer(
        server_module.fileManager,
        server_module.analysisQueue,
        server_module.printerProfileManager,
        printer_id=printer_id,
        printer_name=printer_config.get("name"),
        printer_profile_id=printer_config.get("printerProfile"),
        webcam_assignment=webcam_assignment,
        plugin_settings_overlays=printer_config.get("plugins") or {},
        analysis_coordinator=coordinator,
    )


def _default_trigger_factory(target):
    from octoprint.events import CommandTrigger

    return CommandTrigger(target)


def _close_command_trigger(trigger):
    close = getattr(trigger, "close", None)
    if callable(close):
        close()


def install_command_trigger(target, trigger_factory=None):
    """Creates and records a command trigger for a printer."""
    from octoprint.printer.registry import normalize_printer_id

    printer_id = normalize_printer_id(getattr(target, "printer_id", None))
    factory = trigger_factory or _default_trigger_factory
    trigger = factory(target)
    if trigger is not None:
        with _command_triggers_lock:
            old = _command_triggers.get(printer_id)
            _command_triggers[printer_id] = trigger
        if old is not None and old is not trigger:
            try:
                _close_command_trigger(old)
            except Exception:
                _logger.exception(
                    "Error while closing replaced command trigger for printer %r",
                    printer_id,
                )
    return trigger


def remove_command_trigger(printer_id):
    """Closes and drops the command trigger bound to a removed printer."""
    with _command_triggers_lock:
        trigger = _command_triggers.pop(printer_id, None)
    if trigger is None:
        return
    try:
        _close_command_trigger(trigger)
    except Exception:
        _logger.exception(
            "Error while closing command trigger for removed printer %r", printer_id
        )


def _dispose_printer(target):
    shutdown = getattr(target, "shutdown", None)
    if callable(shutdown):
        try:
            shutdown()
            return
        except Exception:
            _logger.exception("Error while shutting down printer instance")
    disconnect = getattr(target, "disconnect", None)
    if callable(disconnect):
        try:
            disconnect()
        except Exception:
            _logger.exception("Error while disconnecting printer instance")


def _remove_printer_storage(printer_id):
    try:
        import octoprint.server as server_module
        from octoprint.printer.registry import printer_storage_key

        file_manager = getattr(server_module, "fileManager", None)
        if file_manager is not None and hasattr(file_manager, "remove_storage"):
            file_manager.remove_storage(printer_storage_key(printer_id))
    except Exception:
        _logger.exception("Error while removing storage of printer %r", printer_id)


def _notify_sockets_of_printer_change():
    try:
        from octoprint.server.util.sockjs import notify_printer_targets_changed

        notify_printer_targets_changed()
    except Exception:
        _logger.exception("Error while notifying sockets about printer registry changes")


def _register_printer_from_config(
    reg,
    printer_id,
    printer_config,
    printer_factory,
    trigger_factory,
    auto_connect,
):
    from octoprint.printer.registry import validate_printer_id

    try:
        validate_printer_id(printer_id)
    except ValueError as exc:
        _logger.warning("Invalid printer id %r, skipping: %s", printer_id, exc)
        return None
    if not isinstance(printer_config, dict):
        _logger.warning(
            "Invalid configuration for printer %r, not a dict, skipping",
            printer_id,
        )
        return None

    try:
        target = printer_factory(printer_id, printer_config)
    except Exception:
        _logger.exception(
            "Could not create additional printer instance %r, skipping it",
            printer_id,
        )
        return None

    metadata, _webcam_assignment = printer_config_metadata(printer_id, printer_config)
    registered = False
    try:
        reg.register(printer_id, target, metadata=metadata)
        registered = True
        if trigger_factory is not None:
            install_command_trigger(target, trigger_factory=trigger_factory)
    except Exception:
        _logger.exception("Could not register printer %r, skipping it", printer_id)
        if registered:
            try:
                reg.unregister(printer_id)
            except Exception:
                pass
        _dispose_printer(target)
        return None

    _logger.info(
        "Created additional printer instance %r (%s)",
        printer_id,
        printer_config.get("name") or printer_id,
    )

    if auto_connect:
        connection_config = printer_config.get("connection") or {}
        if not isinstance(connection_config, dict):
            connection_config = {}
        preferred = connection_config.get("preferred") or {}
        if not isinstance(preferred, dict):
            preferred = {}
        autoconnect = printer_config.get("autoconnect")
        if autoconnect is None:
            autoconnect = connection_config.get("autoconnect", False)
        if autoconnect:
            try:
                target.connect(
                    connector=preferred.get("connector") or "serial",
                    parameters=preferred.get("parameters") or {},
                )
            except Exception:
                _logger.exception(
                    "Auto-connect failed for newly added printer %r", printer_id
                )

    return target


def sync_printers_from_config(
    printer_factory=None,
    trigger_factory=None,
    auto_connect=True,
    configure_triggers=True,
):
    """
    Reconciles the live printer registry with the ``printers`` settings
    section: creates Printer instances for newly configured printers
    (registering command triggers and auto-connecting them when configured),
    applies changed metadata/settings to existing printers, and cleans up
    printers that are no longer configured (command trigger, SockJS adapters,
    disconnect and storage removal). Returns the registry.
    """
    import octoprint.server as server_module
    from octoprint.settings import settings as get_settings

    printer_factory = printer_factory or _default_printer_factory
    if configure_triggers:
        trigger_factory = trigger_factory or _default_trigger_factory
    else:
        trigger_factory = None

    reg = server_module.printers
    if reg is None:
        from octoprint.printer.registry import PrinterRegistry

        reg = PrinterRegistry()
        server_module.printers = reg

    with _sync_lock:
        if "default" not in reg and server_module.printer is not None:
            reg.register("default", server_module.printer)

        desired = get_settings().get(["printers"]) or {}
        if not isinstance(desired, dict):
            desired = {}

        changed = False

        # removals first so ids can be reused cleanly
        for printer_id in list(reg.ids()):
            if printer_id == "default" or printer_id in desired:
                continue
            target = reg.unregister(printer_id)
            changed = True
            _logger.info("Unregistered printer %r (no longer configured)", printer_id)
            remove_command_trigger(printer_id)
            _dispose_printer(target)
            _remove_printer_storage(printer_id)

        # updates and additions
        for printer_id, printer_config in desired.items():
            if not isinstance(printer_config, dict):
                _logger.warning(
                    "Invalid configuration for printer %r, not a dict, skipping",
                    printer_id,
                )
                continue
            try:
                from octoprint.printer.registry import validate_printer_id

                validate_printer_id(printer_id)
            except ValueError as exc:
                _logger.warning("Invalid printer id %r, skipping: %s", printer_id, exc)
                continue

            if printer_id in reg:
                target = reg.get(printer_id)
                metadata, webcam_assignment = printer_config_metadata(
                    printer_id, printer_config
                )
                try:
                    reg.update_metadata(printer_id, metadata, merge=True)
                except Exception:
                    _logger.exception(
                        "Could not update metadata of printer %r", printer_id
                    )
                updater = getattr(target, "update_config", None)
                if callable(updater):
                    try:
                        updater(
                            printer_name=printer_config.get("name"),
                            printer_profile_id=printer_config.get("printerProfile"),
                            webcam_assignment=webcam_assignment,
                            plugin_settings_overlays=printer_config.get("plugins") or {},
                        )
                    except Exception:
                        _logger.exception(
                            "Could not apply configuration update to printer %r",
                            printer_id,
                        )
                continue

            if printer_id == "default":
                continue

            target = _register_printer_from_config(
                reg,
                printer_id,
                printer_config,
                printer_factory,
                trigger_factory,
                auto_connect,
            )
            if target is not None:
                changed = True

        if changed:
            _notify_sockets_of_printer_change()

    return reg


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
