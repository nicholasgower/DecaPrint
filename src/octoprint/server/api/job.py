__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

from flask import abort, jsonify, request

from octoprint.access.permissions import Permissions, can_for_printer
from octoprint.printer.resume import (
    ResumeError,
    ResumeUnsafeError,
    ResumeValidationError,
    is_safe_line,
    validate_request,
)
from octoprint.schema.api import job as apischema
from octoprint.server import NO_CONTENT, current_user, printer
from octoprint.server.api import api
from octoprint.server.util.flask import (
    api_versioned,
    get_json_command_from_request,
    no_firstrun_access,
)
from octoprint.server.util.printer_resolution import (
    UnknownPrinterError,
    abort_unknown_printer,
    check_printer_permission,
    multi_printer_enabled,
    printer_id_from_request,
    registry,
    resolve_from_request,
    resolve_printer,
)
from octoprint.settings import ScriptRenderError, settings


class _JobCommandError(Exception):
    def __init__(self, status, description):
        super().__init__(description)
        self.status = status
        self.description = description


def _execute_job_command(target, command, data, tags, user, params):
    if not target.is_operational():
        raise _JobCommandError(409, "Printer is not operational")

    active_printjob = target.is_printing() or target.is_paused()

    if command == "start":
        if active_printjob:
            raise _JobCommandError(
                409,
                "Printer already has an active print job, did you mean 'restart'?",
            )
        try:
            target.start_print(tags=tags, user=user, params=params)
        except ScriptRenderError as exc:
            raise _JobCommandError(400, str(exc)) from exc
    elif command == "restart":
        if not target.is_paused():
            raise _JobCommandError(
                409,
                "Printer does not have an active print job or is not paused",
            )
        try:
            target.start_print(tags=tags, user=user, params=params)
        except ScriptRenderError as exc:
            raise _JobCommandError(400, str(exc)) from exc
    elif command == "pause":
        if not active_printjob:
            raise _JobCommandError(
                409,
                "Printer is neither printing nor paused, 'pause' command cannot be performed",
            )
        action = data.get("action", "toggle")
        if action == "toggle":
            target.toggle_pause_print(tags=tags, user=user, params=params)
        elif action == "pause":
            target.pause_print(tags=tags, user=user, params=params)
        elif action == "resume":
            target.resume_print(tags=tags, user=user, params=params)
        else:
            raise _JobCommandError(400, "Unknown action")
    elif command == "cancel":
        if not active_printjob:
            raise _JobCommandError(
                409,
                "Printer is neither printing nor paused, 'cancel' command cannot be performed",
            )
        target.cancel_print(tags=tags, user=user, params=params)


def _resolve_job_targets(data):
    """Returns (targets, bulk) where targets is a list of (printer_id, printer)."""
    reg = registry()
    printer_ids = data.get("printer_ids") if isinstance(data, dict) else None
    single_id = printer_id_from_request(request, data=data)

    if printer_ids == "all" or single_id == "all":
        if not settings().getBoolean(["feature", "printOnAllPrinters"]):
            abort(
                403,
                description="Printing on all printers is disabled in the feature settings",
            )
        if reg is None:
            abort_unknown_printer()
        return [(pid, reg.resolve(pid)) for pid in reg.ids()], True

    if printer_ids is not None:
        if not isinstance(printer_ids, (list, tuple)):
            abort(400, description='"printer_ids" must be a list')
        if not printer_ids:
            abort(400, description='"printer_ids" must not be empty')
        targets = []
        seen = set()
        for printer_id in printer_ids:
            if not isinstance(printer_id, str) or not printer_id:
                abort(400, description="printer_ids contains an invalid printer id")
            if printer_id in seen:
                continue
            seen.add(printer_id)
            try:
                target, resolved_id = resolve_printer(printer_id)
            except UnknownPrinterError:
                abort_unknown_printer()
            targets.append((resolved_id, target))
        return targets, len(targets) > 1

    try:
        target, resolved_id = resolve_printer(single_id)
    except UnknownPrinterError:
        abort_unknown_printer()
    return [(resolved_id, target)], False


@api.route("/job", methods=["POST"])
@no_firstrun_access
def controlJob():
    # check the permission before the printer state so an unauthorized caller
    # cannot learn whether the printer is operational from a 409
    if not current_user.has_permission(Permissions.PRINT):
        abort(403)

    valid_commands = {"start": [], "restart": [], "pause": [], "cancel": []}

    # Peek at the JSON body (silently) only to resolve the target printer(s);
    # the strict parse below still validates the command. For a single target
    # we check operationality before the strict parse, preserving the historic
    # ordering (409 before 415/400 for the default printer).
    peeked_data = request.get_json(silent=True) or {}
    targets, bulk = _resolve_job_targets(peeked_data)
    if not bulk:
        printer_id, target = targets[0]
        if not can_for_printer(current_user, Permissions.PRINT, printer_id):
            abort(403)
        if not target.is_operational():
            abort(409, description="Printer is not operational")

    command, data, response = get_json_command_from_request(request, valid_commands)
    if response is not None:
        return response

    targets, bulk = _resolve_job_targets(data)

    tags = {"source:api", "api:job"}
    user = current_user.get_name()
    params = data.get("params")

    with Permissions.PRINT.require(403):
        if not bulk:
            printer_id, target = targets[0]
            if not can_for_printer(current_user, Permissions.PRINT, printer_id):
                abort(403)
            try:
                _execute_job_command(target, command, data, tags, user, params)
            except _JobCommandError as exc:
                abort(exc.status, description=exc.description)
            return NO_CONTENT

        results = {}
        for printer_id, target in targets:
            if not can_for_printer(current_user, Permissions.PRINT, printer_id):
                results[printer_id] = {"status": "skipped", "reason": "forbidden"}
                continue
            try:
                _execute_job_command(target, command, data, tags, user, params)
                results[printer_id] = {"status": "ok"}
            except _JobCommandError as exc:
                results[printer_id] = {
                    "status": "skipped",
                    "reason": exc.description,
                    "http_status": exc.status,
                }
        return jsonify(command=command, results=results)


def _resolve_single_target(data=None):
    try:
        target, target_id, explicit = resolve_from_request(request, data=data)
    except UnknownPrinterError:
        abort_unknown_printer()
    if target_id == "default" and printer is not None:
        target = printer
    return target, target_id, explicit


@api.route("/job/resume", methods=["GET"])
@no_firstrun_access
@Permissions.STATUS.require(403)
def jobResumeInfo():
    target, target_id, _explicit = _resolve_single_target(request.values)
    check_printer_permission(Permissions.STATUS, target_id)

    line = request.values.get("line")
    if line is not None:
        try:
            line = int(line)
        except (TypeError, ValueError):
            abort(400, description="line must be an integer >= 1")
        if not is_safe_line(line):
            abort(400, description="line must be an integer >= 1")

    try:
        info = target.get_resume_info(line=line)
    except ResumeError as exc:
        abort(409, description=str(exc))

    return jsonify(**info)


@api.route("/job/resume", methods=["POST"])
@no_firstrun_access
@Permissions.PRINT.require(403)
@Permissions.CONTROL.require(403)
def jobResumeStart():
    data = request.get_json(silent=True)
    target, target_id, _explicit = _resolve_single_target(data)
    check_printer_permission(Permissions.PRINT, target_id)
    check_printer_permission(Permissions.CONTROL, target_id)

    if not target.is_operational():
        abort(409, description="Printer is not operational")

    try:
        payload = validate_request(data)
    except ResumeValidationError as exc:
        abort(400, description=str(exc))

    try:
        result = target.resume_print_from_line(
            line=payload["line"],
            preamble=payload["preamble"],
            user=current_user.get_name(),
            tags={"source:api", "api:job.resume"},
        )
    except ResumeUnsafeError as exc:
        abort(409, description=str(exc))
    except ResumeError as exc:
        abort(400, description=str(exc))

    return jsonify(**result)


@api.route("/job", methods=["GET"])
@api_versioned
@Permissions.STATUS.require(403)
def jobState():
    target, target_id, explicit = _resolve_single_target()
    check_printer_permission(Permissions.STATUS, target_id)
    response = _get_api_job_response(target)

    job_info = response.job
    job_info_pre_2_0_0 = apischema.ApiJobInfo_pre_2_0_0(
        file=job_info.file,
        estimatedPrintTime=job_info.estimatedPrintTime,
        lastPrintTime=None,
        filament=job_info.filament,
        user=job_info.user,
    )

    response_pre_2_0_0 = apischema.ApiJobResponse_pre_2_0_0(
        job=job_info_pre_2_0_0,
        progress=response.progress,
        state=response.state,
        error=response.error,
    )

    payload = response_pre_2_0_0.model_dump(by_alias=True)
    if target_id != "default" and explicit:
        payload["printer_id"] = target_id
    return jsonify(**payload)


@jobState.version(">=2.0.0")
@Permissions.STATUS.require(403)
def jobState_post_2_0_0():
    target, target_id, explicit = _resolve_single_target()
    check_printer_permission(Permissions.STATUS, target_id)
    payload = _get_api_job_response(target).model_dump(by_alias=True, exclude_none=True)

    if target_id != "default" and (explicit or multi_printer_enabled()):
        payload["printer_id"] = target_id
    return jsonify(**payload)


def _get_api_job_response(target=None) -> apischema.ApiJobResponse:
    if target is None:
        target = printer if printer is not None else resolve_printer()[0]
    current_data = target.get_current_data()
    current_data.pop("printer_id", None)

    job_data = current_data.get("job")
    if job_data:
        file_data = job_data.get("file", {})

        file = apischema.ApiJobFile(
            name=file_data.get("name"),
            path=file_data.get("path"),
            display=file_data.get("display"),
            origin=file_data.get("origin"),
            size=file_data.get("size"),
            date=file_data.get("date"),
            upload=file_data.get("upload"),
        )

        job = apischema.ApiJobInfo(
            file=file,
            estimatedPrintTime=job_data.get("estimatedPrintTime"),
            filament=job_data.get("filament"),
            user=job_data.get("user"),
        )
    else:
        file = apischema.ApiJobFile()
        job = apischema.ApiJobInfo(file=file)

    progress_data = current_data.get("progress")
    if progress_data:
        # get_current_data of a non-default printer carries a top-level
        # printer_id which is not part of the progress schema; it was popped above
        progress = apischema.ApiProgressInfo(**progress_data)
    else:
        progress = apischema.ApiProgressInfo()

    response = apischema.ApiJobResponse(
        job=job, progress=progress, state=current_data["state"]["text"]
    )
    if current_data.get("state", {}).get("error"):
        response.error = current_data["state"]["error"]

    return response
