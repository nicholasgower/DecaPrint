__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

import datetime
import hashlib
import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Iterable
from urllib.parse import quote as urlquote

from flask import abort, jsonify, make_response, request, url_for
from werkzeug.exceptions import HTTPException

import octoprint.filemanager
import octoprint.filemanager.storage
import octoprint.filemanager.util
import octoprint.slicing
from octoprint import diskspace
from octoprint.access.permissions import Permissions
from octoprint.events import Events
from octoprint.filemanager.storage import (
    AnalysisDimensions,
    AnalysisFilamentUse,
    AnalysisVolume,
    StorageEntry,
    StorageError,
    StorageFile,
    StorageFolder,
)
from octoprint.printer import IncompleteGcodeFileError
from octoprint.printer.job import JobValidation
from octoprint.schema.api import files as apischema
from octoprint.server import (
    NO_CONTENT,
    current_user,
    eventManager,
    fileManager,
    printer,
    slicingManager,
)
from octoprint.server.api import api
from octoprint.server.upload import (
    ChunkedUploadStore,
    UploadProcessingError,
    decompress_upload,
    is_compressed_upload,
)
from octoprint.server.util.flask import (
    InsufficientStorage,
    api_version_matches,
    api_versioned,
    get_json_command_from_request,
    no_firstrun_access,
    with_revalidation_checking,
)
from octoprint.settings import settings, valid_boolean_trues
from octoprint.util import time_this
from octoprint.util.files import sanitize_filename, sanitize_pathnames

# ~~ GCODE file handling

_file_cache = {}
_file_cache_mutex = threading.RLock()

_DATA_FORMAT_VERSION = "v3"

_logger = logging.getLogger(__name__)


def _is_recursive():
    return request.values.get("recursive", "false") in valid_boolean_trues


def _subpath():
    """The optional ``path`` query parameter, scoping a listing to a sub folder."""
    return request.values.get("path") or None


def _create_lastmodified(path, recursive, subpath=None):
    path = path[len("/api/files") :]
    if path.startswith("/"):
        path = path[1:]

    if path == "":
        # all storages involved
        lms = [0]
        for storage in fileManager.registered_storages:
            try:
                lms.append(
                    fileManager.last_modified(storage, path=subpath, recursive=recursive)
                )
            except octoprint.filemanager.NoSuchStorage:
                pass
            except Exception:
                _logger.exception(
                    "There was an error retrieving the last modified data from storage {}".format(
                        storage
                    )
                )

        lms = filter(lambda x: x is not None, lms)
        if not lms:
            return None

        # return the maximum of all dates
        return max(lms)

    else:
        if "/" in path:
            storage, _, path_in_storage = path.partition("/")
        else:
            storage = path
            path_in_storage = None

        if subpath:
            path_in_storage = subpath

        try:
            return fileManager.last_modified(
                storage, path=path_in_storage, recursive=recursive
            )
        except octoprint.filemanager.NoSuchStorage:
            pass
        except FileNotFoundError:
            pass
        except Exception:
            _logger.exception(
                "There was an error retrieving the last modified data from storage {} and path {}".format(
                    storage, path_in_storage
                )
            )
        return None


def _create_etag(path, filter=None, recursive=False, lm=None, subpath=None):
    if lm is None:
        lm = _create_lastmodified(path, recursive, subpath=subpath)

    if lm is None:
        return None

    path = path[len("/api/files") :]
    if path.startswith("/"):
        path = path[1:]

    storage_hashes = []
    if path == "":
        # all storages involved
        for storage in sorted(fileManager.registered_storages):
            try:
                storage_hashes.append(
                    fileManager.hash(storage, path=subpath, recursive=recursive)
                )
            except octoprint.filemanager.NoSuchStorage:
                pass
            except Exception:
                _logger.exception(
                    f"There was an error retrieving the hash from storage {storage}"
                )

    else:
        if "/" in path:
            storage, _, path_in_storage = path.partition("/")
        else:
            storage = path
            path_in_storage = None

        if subpath:
            path_in_storage = subpath

        try:
            storage_hashes.append(
                fileManager.hash(storage, path=path_in_storage, recursive=recursive)
            )
        except octoprint.filemanager.NoSuchStorage:
            pass
        except Exception:
            _logger.exception(
                f"There was an error retrieving the hash from storage {storage} and path {path}"
            )

    hash = hashlib.sha1(usedforsecurity=False)

    def hash_update(value):
        value = value.encode("utf-8")
        hash.update(value)

    hash_update(str(lm))
    hash_update(",".join(storage_hashes))
    hash_update(str(filter))
    hash_update(str(recursive))
    hash_update(str(subpath))

    hash_update(_DATA_FORMAT_VERSION)  # increment version if we change the API format

    return hash.hexdigest()


@api.route("/files", methods=["GET"])
@api_versioned
@Permissions.FILES_LIST.require(403)
@with_revalidation_checking(
    etag_factory=lambda lm=None: _create_etag(
        request.path,
        request.values.get("filter", False),
        _is_recursive(),
        lm=lm,
    ),
    lastmodified_factory=lambda: _create_lastmodified(request.path, _is_recursive()),
    unless=lambda: request.values.get("force", "false") in valid_boolean_trues
    or request.values.get("_refresh", "false") in valid_boolean_trues,
)
def readGcodeFiles():  # pre 2.0.0
    filter = request.values.get("filter", False)
    recursive = _is_recursive()
    force = request.values.get("force", "false") in valid_boolean_trues

    files = []
    for storage in fileManager.registered_storages:
        try:
            files.extend(
                _getFileList(
                    storage,
                    filter=filter,
                    recursive=recursive,
                    allow_from_cache=not force,
                )
            )
        except octoprint.filemanager.NoSuchStorage:
            pass

    usage = shutil.disk_usage(settings().getBaseFolder("uploads", check_writable=False))

    data = apischema.ReadGcodeFilesResponse_pre_2_0_0(
        files=files,
        free=usage.free,
        total=usage.total,
    )
    return jsonify(**data.model_dump(by_alias=True, exclude_none=True))


@readGcodeFiles.version(">=2.0.0")
@Permissions.FILES_LIST.require(403)
@with_revalidation_checking(
    etag_factory=lambda lm=None: _create_etag(
        request.path,
        request.values.get("filter", False),
        _is_recursive(),
        lm=lm,
    ),
    lastmodified_factory=lambda: _create_lastmodified(request.path, _is_recursive()),
    unless=lambda: request.values.get("force", "false") in valid_boolean_trues
    or request.values.get("_refresh", "false") in valid_boolean_trues,
)
def readGcodeFiles_post_2_0_0():  # 2.0.0+
    filter = request.values.get("filter", False)
    recursive = _is_recursive()
    force = request.values.get("force", "false") in valid_boolean_trues

    storages: dict[str, apischema.ApiStorageData] = {}
    for storage, meta in fileManager.registered_storage_meta.items():
        try:
            files = _getFileList(
                storage,
                filter=filter,
                recursive=recursive,
                allow_from_cache=not force,
            )

            usage = fileManager.get_usage(storage)

            storage_data = apischema.ApiStorageData(
                key=meta.key,
                name=meta.name,
                capabilities=meta.capabilities.model_dump(by_alias=True),
                files=files,
            )

            if usage:
                storage_data.usage = apischema.ApiStorageUsage(
                    free=usage.total - usage.used, total=usage.total
                )

            storages[meta.key] = storage_data
        except octoprint.filemanager.NoSuchStorage:
            pass

    return jsonify(**{k: v.model_dump(by_alias=True) for k, v in storages.items()})


@api.route("/files/test", methods=["POST"])
@Permissions.FILES_LIST.require(403)
def runFilesTest():
    valid_commands = {
        "sanitize": ["storage", "path", "filename"],
        "exists": ["storage", "path", "filename"],
    }

    command, data, response = get_json_command_from_request(request, valid_commands)
    if response is not None:
        return response

    def sanitize(storage: str, path: str, filename: str) -> tuple[str, str, str]:
        sanitized_path = fileManager.sanitize_path(storage, path)
        sanitized_name = fileManager.sanitize_name(storage, filename)
        joined = fileManager.join_path(storage, sanitized_path, sanitized_name)
        return sanitized_path, sanitized_name, joined

    def run_sanitize(storage: str, path: str, filename: str) -> dict:
        sanitized_path, sanitized_name, sanitized = sanitize(storage, path, filename)
        return {
            "sanitized": sanitized,
            "sanitized_path": sanitized_path,
            "sanitized_name": sanitized_name,
        }

    def run_exists(storage: str, path: str, filename: str) -> dict:
        sanitized_path, sanitized_name, sanitized = sanitize(storage, path, filename)
        result = {
            "exists": False,
            "sanitized": sanitized,
            "sanitized_path": sanitized_path,
            "sanitized_name": sanitized_name,
        }

        exists = _getFileDetails(storage, sanitized)
        if exists:
            result.update({"exists": True, "size": exists.size, "date": exists.date})

            try:
                suggestion = fileManager.available_name(storage, path, filename)
                result.update({"suggestion": suggestion})
            except ValueError:
                # could not find a suggestion
                pass

        return result

    try:
        if command == "sanitize":
            return jsonify(
                **run_sanitize(data["storage"], data["path"], data["filename"])
            )

        elif command == "exists":
            return jsonify(**run_exists(data["storage"], data["path"], data["filename"]))

    except octoprint.filemanager.NoSuchStorage:
        abort(400)
    except ValueError:
        # a path-like name or a traversing path is a bad request, not a server error
        abort(400)


@api.route("/files/<string:origin>", methods=["GET"])
@Permissions.FILES_LIST.require(403)
@with_revalidation_checking(
    etag_factory=lambda lm=None: _create_etag(
        request.path,
        request.values.get("filter", False),
        _is_recursive(),
        lm=lm,
        subpath=_subpath(),
    ),
    lastmodified_factory=lambda: _create_lastmodified(
        request.path, _is_recursive(), subpath=_subpath()
    ),
    unless=lambda: request.values.get("force", "false") in valid_boolean_trues
    or request.values.get("_refresh", "false") in valid_boolean_trues,
)
def readGcodeFilesForOrigin(origin):
    try:
        filter = request.values.get("filter", False)
        recursive = _is_recursive()
        force = request.values.get("force", "false") in valid_boolean_trues
        subpath = _subpath()

        storage_meta = fileManager.registered_storage_meta.get(origin)
        if storage_meta is None:
            abort(404)

        files = _getFileList(
            origin,
            path=subpath,
            filter=filter,
            recursive=recursive,
            allow_from_cache=not force,
        )
        usage = fileManager.get_usage(origin)

        if api_version_matches(">=2.0.0"):  # 2.0.0+
            response = apischema.ApiStorageData(
                key=storage_meta.key,
                name=storage_meta.name,
                capabilities=storage_meta.capabilities.model_dump(by_alias=True),
                files=files,
            )

            if usage:
                response.usage = apischema.ApiStorageUsage(
                    free=usage.total - usage.used, total=usage.total
                )

        else:  # pre 2.0.0
            response = apischema.ReadGcodeFilesForOriginResponse_pre_2_0_0(files=files)

            if usage:
                response.free = usage.total - usage.used
                response.total = usage.total

        return jsonify(**response.model_dump(by_alias=True))

    except octoprint.filemanager.NoSuchStorage:
        abort(404)


@api.route("/files/<string:target>/<path:filename>", methods=["GET"])
@Permissions.FILES_LIST.require(403)
@with_revalidation_checking(
    etag_factory=lambda lm=None: _create_etag(
        request.path,
        recursive=request.values.get("recursive", "false") in valid_boolean_trues,
        lm=lm,
    ),
    lastmodified_factory=lambda: _create_lastmodified(
        request.path, request.values.get("recursive", "false") in valid_boolean_trues
    ),
    unless=lambda: request.values.get("force", "false") in valid_boolean_trues
    or request.values.get("_refresh", "false") in valid_boolean_trues,
)
def readGcodeFile(target, filename):
    try:
        if not _validate_filename(target, filename):
            abort(404)

        recursive = _is_recursive()

        file = _getFileDetails(target, filename, recursive=recursive)
        if not file:
            abort(404)

        return jsonify(file.model_dump(by_alias=True, exclude_none=True))

    except octoprint.filemanager.NoSuchStorage:
        abort(404)
    except ValueError:
        # a traversing path is not a file we can serve (and must not leak the target)
        abort(404)


def _getFileDetails(origin, path, recursive=True):
    if "/" in path:
        parent, _, name = path.rpartition("/")
    else:
        parent, name = None, path

    if not recursive and fileManager.folder_exists(origin, path):
        # A shallow folder view needs the folder's immediate children, which
        # the storage can only assemble while listing the parent. Files take
        # the direct path below: scanning their siblings was the expensive part.
        entries = fileManager.list_storage_entries(
            locations=[origin], path=parent, recursive=False, level=1
        ).get(origin, {})

        data = entries.get(name)
        if data is None:
            for entry in entries.values():
                if entry.path == path:
                    data = entry
                    break
    else:
        data = fileManager.get_storage_entry(origin, path)

    if not data:
        return None

    return _analyse_and_convert_recursively(origin, [data], path=parent)[0]


@time_this(
    logtarget=__name__ + ".timings",
    message="{func}({func_args},{func_kwargs}) took {timing:.2f}ms",
    incl_func_args=True,
    log_enter=True,
    message_enter="Entering {func}({func_args},{func_kwargs})...",
)
def _getFileList(
    origin, path=None, filter=None, recursive=False, level=0, allow_from_cache=True
) -> list[apischema.ApiStorageEntry]:
    # PERF: Only retrieve the extension tree once
    extension_tree = octoprint.filemanager.full_extension_tree()

    filter_func = None
    if filter:
        filter_func = lambda entry: octoprint.filemanager.valid_file_type(
            entry.name, type=filter, tree=extension_tree
        )

    if recursive:
        # Only fully recursive listings are cached, and only they need a hash
        # and last modified check over the whole subtree. A shallow listing is
        # cheap enough to generate on every request and validating a cache for
        # it would require the very recursive scan we are trying to avoid.
        with _file_cache_mutex:
            cache_key = f"{origin}:{path}:{level}:{filter}"
            files, storage_hash = _file_cache.get(cache_key, ([], None))

            # The hash already covers the recursive last modified value and the
            # storage's activity marker, so a second last_modified pass would be
            # redundant.
            current_hash = fileManager.hash(origin, path=path, recursive=True)

            if not allow_from_cache or storage_hash != current_hash:
                files = list(
                    fileManager.list_storage_entries(
                        locations=[origin],
                        path=path,
                        filter=filter_func,
                        recursive=True,
                        level=level,
                        force_refresh=not allow_from_cache,
                    )
                    .get(origin, {})
                    .values()
                )
                _file_cache[cache_key] = (files, current_hash)

    else:
        files = list(
            fileManager.list_storage_entries(
                locations=[origin],
                path=path,
                filter=filter_func,
                recursive=False,
                level=level,
                force_refresh=not allow_from_cache,
            )
            .get(origin, {})
            .values()
        )

    return _analyse_and_convert_recursively(origin, files, extension_tree=extension_tree)


def _analyse_and_convert_recursively(
    origin: str,
    files: Iterable[StorageEntry],
    path: str | None = None,
    extension_tree=None,
) -> list[apischema.ApiStorageEntry]:
    if path is None:
        path = ""

    if extension_tree is None:
        extension_tree = octoprint.filemanager.full_extension_tree()

    result = []
    for entry in files:
        if isinstance(entry, StorageFolder):
            children = []
            prints = None
            last_printed = None

            if entry.children:
                children = _analyse_and_convert_recursively(
                    origin,
                    entry.children.values(),
                    path=path + entry.name + "/",
                )

                latest_print: apischema.ApiEntryLastPrint = None
                success = 0
                failure = 0
                for child in children:
                    if child.lastPrinted is not None and (
                        last_printed is None or child.lastPrinted > last_printed
                    ):
                        last_printed = child.lastPrinted

                    if not child.prints or not child.prints.last:
                        continue
                    success += child.prints.success
                    failure += child.prints.failure

                    if latest_print is None or child.prints.last.date > latest_print.date:
                        latest_print = child.prints.last

                prints = apischema.ApiEntryPrints(
                    success=success, failure=failure, last=latest_print
                )

            result.append(
                apischema.ApiStorageFolder(
                    name=entry.name,
                    display=entry.display,
                    origin=entry.origin,
                    path=entry.path,
                    user=entry.user,
                    date=_to_api_timestamp(entry.date),
                    size=entry.size,
                    children=children,
                    prints=prints,
                    lastPrinted=last_printed,
                    refs={
                        "resource": url_for(
                            ".readGcodeFile",
                            target=origin,
                            filename=path + entry.name,
                            _external=True,
                        )
                    },
                )
            )

        elif isinstance(entry, StorageFile):
            analysis: apischema.ApiEntryAnalysis = None
            prints: apischema.ApiEntryPrints = None
            metadata: apischema.ApiEntryStatistics = None
            last_printed = None
            favourite = bool(entry.metadata and entry.metadata.favourite)

            if entry.metadata and entry.metadata.history:
                for h in entry.metadata.history:
                    if not h.success:
                        continue
                    timestamp = _to_api_timestamp(h.timestamp)
                    if timestamp is not None and (
                        last_printed is None or timestamp > last_printed
                    ):
                        last_printed = timestamp

            additional = {}

            if entry.metadata and octoprint.filemanager.valid_file_type(
                entry.name, type="gcode", tree=extension_tree
            ):
                # convert metadata
                metadata = apischema.ApiEntryStatistics()

                if entry.metadata.statistics:
                    metadata.averagePrintTime = entry.metadata.statistics.averagePrintTime
                    metadata.lastPrintTime = entry.metadata.statistics.lastPrintTime

                # convert analysis
                if entry.metadata.analysis:

                    def _to_volume(val: AnalysisVolume) -> apischema.ApiAnalysisVolume:
                        if val is None:
                            return None
                        return apischema.ApiAnalysisVolume(
                            minX=val.minX,
                            minY=val.minY,
                            minZ=val.minZ,
                            maxX=val.maxX,
                            maxY=val.maxY,
                            maxZ=val.maxZ,
                        )

                    def _to_dimensions(
                        val: AnalysisDimensions,
                    ) -> apischema.ApiAnalysisDimensions:
                        if val is None:
                            return None
                        return apischema.ApiAnalysisDimensions(
                            width=val.width, height=val.height, depth=val.depth
                        )

                    def _to_filament_use(
                        val: dict[str, AnalysisFilamentUse],
                    ) -> dict[str, apischema.ApiAnalysisFilamentUse]:
                        if val is None:
                            return None
                        result = {}
                        for t, d in val.items():
                            result[t] = apischema.ApiAnalysisFilamentUse(
                                length=d.length, volume=d.volume, weight=d.weight
                            )
                        return result

                    analysis_additional = dict(entry.metadata.analysis.additional or {})
                    peak_feedrate = _to_peak_feedrate(
                        analysis_additional.pop("peakFeedrate", None)
                    )

                    analysis = apischema.ApiEntryAnalysis(
                        printingArea=_to_volume(entry.metadata.analysis.printingArea),
                        dimensions=_to_dimensions(entry.metadata.analysis.dimensions),
                        travelArea=_to_volume(entry.metadata.analysis.travelArea),
                        travelDimensions=_to_dimensions(
                            entry.metadata.analysis.travelDimensions
                        ),
                        estimatedPrintTime=entry.metadata.analysis.estimatedPrintTime,
                        filament=_to_filament_use(entry.metadata.analysis.filament),
                        peakFeedrate=peak_feedrate,
                        **analysis_additional,
                    )

                # convert history
                if entry.metadata.history:
                    success = 0
                    failure = 0
                    last = None

                    for h in entry.metadata.history:
                        if h.success:
                            success += 1
                        else:
                            failure += 1

                        if not last or h.timestamp.timestamp() > last.date:
                            last = apischema.ApiEntryLastPrint(
                                success=h.success,
                                date=_to_api_timestamp(h.timestamp),
                                printerProfile=h.printerProfile,
                                printTime=h.printTime,
                            )

                    prints = apischema.ApiEntryPrints(
                        success=success, failure=failure, last=last
                    )

                # fetch additional data
                additional = entry.metadata.additional

            # create refs
            refs = {
                "resource": url_for(
                    ".readGcodeFile",
                    target=origin,
                    filename=entry.path,
                    _external=True,
                )
            }

            if fileManager.capabilities(origin).read_file:
                quoted_path = urlquote(entry.path)
                url = (
                    url_for("index", _external=True)
                    + f"downloads/files/{origin}/{quoted_path}"
                )
                refs["download"] = url

            if fileManager.capabilities(origin).thumbnails and len(entry.thumbnails):
                quoted_path = urlquote(entry.path)
                url = (
                    url_for("index", _external=True)
                    + f"downloads/thumbs/{origin}/{quoted_path}"
                )

                def cache_buster(origin: str, path: str, size: str | None = None) -> str:
                    meta = fileManager.get_thumbnail(origin, path, sizehint=size)
                    lm = time.time()
                    if meta and meta.last_modified:
                        lm = meta.last_modified.timestamp()
                    return str(int(lm))

                for size in entry.thumbnails:
                    cb = cache_buster(origin, entry.path, size=size)
                    refs[f"thumbnail_{size}"] = f"{url}?size={size}&_cb={cb}"

                cb = cache_buster(origin, entry.path)
                refs["thumbnail"] = f"{url}?_cb={cb}"

            result.append(
                apischema.ApiStorageFile(
                    name=entry.name,
                    display=entry.display,
                    origin=entry.origin,
                    path=entry.path,
                    user=entry.user,
                    date=_to_api_timestamp(entry.date),
                    size=entry.size,
                    type_=entry.entry_type,
                    typePath=entry.type_path,
                    prints=prints,
                    lastPrinted=last_printed,
                    favourite=favourite,
                    refs=refs,
                    gcodeAnalysis=analysis,
                    statistics=metadata,
                    **additional,
                )
            )

    return result


def _to_api_timestamp(timestamp: datetime.datetime | None) -> int | None:
    if timestamp is None:
        return None
    return int(timestamp.astimezone(None).timestamp())


def _to_peak_feedrate(val) -> apischema.ApiAnalysisFeedrate | None:
    """
    Converts stored peak feedrate data, tolerating old or malformed values.

    The analysis is metadata of a user-supplied file, so a corrupt sidecar must
    cost the advisory, never the file listing.
    """

    if not isinstance(val, dict):
        return None

    def _float(value):
        value = float(value)
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("not a finite number")
        return value

    if not all(key in val for key in ("x", "y", "z", "e")):
        return None

    try:
        reference = val.get("reference")
        return apischema.ApiAnalysisFeedrate(
            x=_float(val["x"]),
            y=_float(val["y"]),
            z=_float(val["z"]),
            e=_float(val["e"]),
            movesAboveReference=int(val.get("movesAboveReference", 0)),
            reference=apischema.ApiAnalysisReferenceSpeeds(
                x=_float(reference.get("x", 0.0)),
                y=_float(reference.get("y", 0.0)),
                z=_float(reference.get("z", 0.0)),
            )
            if isinstance(reference, dict)
            else None,
        )
    except (TypeError, ValueError):
        return None


def _verifyFileExists(origin, filename):
    return fileManager.file_exists(origin, filename)


def _verifyFolderExists(origin, foldername):
    return fileManager.folder_exists(origin, foldername)


def _verifyPathExists(origin, name):
    return fileManager.file_exists(origin, name) or fileManager.folder_exists(
        origin, name
    )


def _isBusy(target, path):
    currentOrigin, currentPath = _getCurrentFile()
    if (
        currentPath is not None
        and currentOrigin == target
        and fileManager.file_in_path(target, path, currentPath)
        and (printer.is_printing() or printer.is_paused())
    ):
        return True

    return any(
        target == busy_storage and fileManager.file_in_path(target, path, busy_path)
        for busy_storage, busy_path in fileManager.get_busy_files()
    )


def _ensure_upload_disk_space():
    """Refuses an upload with 507 when upload storage is critically full."""
    s = settings()
    try:
        uploads = s.getBaseFolder("uploads", check_writable=False)
    except Exception:
        _logger.debug("Could not determine upload folder for disk space check")
        return
    try:
        diskspace.ensure_free_space(
            diskspace.PURPOSE_UPLOADS,
            uploads,
            settings_obj=s,
            action="upload files",
        )
    except diskspace.LowDiskSpaceError as exc:
        raise InsufficientStorage(description=str(exc)) from exc


def _parse_upload_int(name, required=False):
    """Parse a non-negative integer upload form parameter, aborting on bad input."""
    value = request.values.get(name)
    if value is None or value == "":
        if required:
            abort(400, description=f"{name} is missing")
        return None

    try:
        result = int(value)
    except (TypeError, ValueError):
        abort(400, description=f"{name} must be an integer")

    if result < 0:
        abort(400, description=f"{name} must not be negative")
    return result


_PATH_DOT_SEGMENTS = (".", "..")


def _normalize_upload_path(value):
    """Validate and normalize a client supplied relative folder path.

    Returns the slash separated sanitized path, or an empty string for the
    storage root. Absolute paths, drive prefixes, backslashes, NUL bytes and
    dot segments are rejected instead of being silently collapsed so a crafted
    upload cannot climb out of the selected destination.
    """
    if not isinstance(value, str):
        raise ValueError("path must be a string")
    if "\x00" in value:
        raise ValueError("path contains a NUL byte")
    if "\\" in value:
        raise ValueError("path contains a backslash")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ValueError("path must be relative")

    stripped = value.rstrip("/")
    if not stripped:
        return ""

    result = []
    for segment in stripped.split("/"):
        if not segment or segment in _PATH_DOT_SEGMENTS:
            raise ValueError("path contains an invalid segment")
        sanitized = sanitize_filename(segment)
        if not sanitized or sanitized in _PATH_DOT_SEGMENTS:
            raise ValueError("path contains an invalid segment")
        result.append(sanitized)
    return "/".join(result)


def _sanitize_upload_filename(value):
    """Validate and sanitize a client supplied file or folder name."""
    if not isinstance(value, str) or not value:
        raise ValueError("name is empty")
    if "\x00" in value:
        raise ValueError("name contains a NUL byte")
    if "/" in value or "\\" in value:
        raise ValueError("name must not contain a path separator")
    if value in _PATH_DOT_SEGMENTS:
        raise ValueError("name must not be . or ..")
    sanitized = sanitize_filename(value)
    if not sanitized or sanitized in _PATH_DOT_SEGMENTS:
        raise ValueError("name is invalid")
    return sanitized


@api.route("/files/<string:target>", methods=["POST"])
@no_firstrun_access
@Permissions.FILES_UPLOAD.require(403)
def uploadGcodeFile(target):
    input_name = "file"
    input_upload_name = (
        input_name + "." + settings().get(["server", "uploads", "nameSuffix"])
    )
    input_upload_path = (
        input_name + "." + settings().get(["server", "uploads", "pathSuffix"])
    )

    user = current_user.get_name()

    prepared_upload = None
    chunked_upload_store = None
    finalized_upload_id = None
    original_upload_name = None

    try:
        if input_upload_name in request.values and input_upload_path in request.values:
            upload_name = request.values[input_upload_name]
            upload_path = request.values[input_upload_path]

            if not fileManager.capabilities(target).write_file:
                abort(400, description="storage does not support adding new files")

            _ensure_upload_disk_space()

            # Chunked/resumable uploads (OctoPrint/OctoPrint#3145). Clients stage
            # individual chunks under an upload id and finalize the upload once
            # all chunks have been received. Without an upload_id this is a
            # regular single request upload and nothing below changes.
            upload_id = request.values.get("upload_id")
            if upload_id:
                if not settings().getBoolean(
                    ["server", "uploads", "chunkedUploads", "enabled"]
                ):
                    abort(400, description="Chunked uploads are disabled")

                chunked_upload_store = ChunkedUploadStore(
                    settings().getBaseFolder("uploadtemp"),
                    ttl=settings().getInt(["server", "uploads", "chunkedUploads", "ttl"]),
                    max_size=settings().getInt(["server", "uploads", "maxSize"]),
                )

                chunk_offset = _parse_upload_int("chunk_offset")
                chunk_index = _parse_upload_int("chunk_index")
                chunk_size = _parse_upload_int("chunk_size")
                upload_size = _parse_upload_int("upload_size")

                try:
                    if request.values.get("upload_finalize") in valid_boolean_trues:
                        # A chunked multipart client sends its last chunk and
                        # the finalize flag in one request (see
                        # UploadStorageFallbackHandler); append that chunk
                        # before validating the assembled upload. A finalize
                        # request without chunk data keeps working as before.
                        # A finalize request cannot create an upload, so a
                        # missing prefix is rejected instead of being stored as a
                        # truncated file.
                        if chunk_offset is not None or chunk_index is not None:
                            chunked_upload_store.add_chunk(
                                upload_id,
                                chunk_offset,
                                upload_path,
                                user=user,
                                target=target,
                                filename=upload_name,
                                chunk_size=chunk_size,
                                upload_size=upload_size,
                                chunk_index=chunk_index,
                                require_existing=True,
                            )

                        finalized = chunked_upload_store.finalize(
                            upload_id,
                            user=user,
                            expected_size=upload_size,
                        )
                        upload_path = finalized.path
                        finalized_upload_id = upload_id
                    else:
                        if chunk_offset is None and chunk_index is None:
                            raise UploadProcessingError(
                                400, "chunk_offset or chunk_index is required"
                            )

                        state = chunked_upload_store.add_chunk(
                            upload_id,
                            chunk_offset,
                            upload_path,
                            user=user,
                            target=target,
                            filename=upload_name,
                            chunk_size=chunk_size,
                            upload_size=upload_size,
                            chunk_index=chunk_index,
                        )
                        chunk_response = apischema.ChunkedUploadResponse(
                            uploadId=state.upload_id,
                            offset=state.offset,
                            done=False,
                        )
                        return make_response(
                            jsonify(**chunk_response.model_dump(by_alias=True)), 202
                        )
                except UploadProcessingError as e:
                    abort(e.status_code, description=str(e))

            # Decompress .gz, .xz and .zip uploads (OctoPrint/OctoPrint#969) so
            # that everything downstream sees a normal gcode file.
            if is_compressed_upload(upload_name):
                original_upload_name = upload_name
                try:
                    prepared_upload = decompress_upload(
                        upload_path,
                        upload_name,
                        settings().getBaseFolder("uploadtemp"),
                        settings().getInt(["server", "uploads", "decompressMaxSize"]),
                    )
                except UploadProcessingError as e:
                    if diskspace.is_no_space_error(e):
                        raise InsufficientStorage(
                            description=diskspace.low_space_message("upload files")
                        ) from e
                    abort(e.status_code, description=str(e))

                upload_name = prepared_upload.name
                upload_path = prepared_upload.path

            # Store any additional user data the caller may have passed.
            userdata = None
            if "userdata" in request.values and fileManager.capabilities(target).metadata:
                import json

                try:
                    userdata = json.loads(request.values["userdata"])
                except Exception:
                    abort(400, description="userdata contains invalid JSON")

                # make sure the target storage actually supports the provided userdata as additional metadata
                if not fileManager.validate_additional_metadata(target, userdata):
                    abort(400, description="userdata is invalid additional metadata")

            # evaluate select and print parameter and if set check permissions & preconditions
            # and adjust as necessary
            #
            # we do NOT abort(409) here since this would be a backwards incompatible behaviour change
            # on the API, but instead return the actually effective select and print flags in the response
            #
            # note that this behaviour might change in a future API version
            select_request = (
                "select" in request.values
                and request.values["select"] in valid_boolean_trues
                and Permissions.FILES_SELECT.can()
            )
            print_request = (
                "print" in request.values
                and request.values["print"] in valid_boolean_trues
                and Permissions.PRINT.can()
            )
            force_print = request.values.get("force") in valid_boolean_trues

            to_select = select_request
            to_print = print_request
            if (to_select or to_print) and not (
                printer.is_operational()
                and not (printer.is_printing() or printer.is_paused())
            ):
                # can't select or print files if not operational or ready
                to_select = to_print = False

            # determine future filename of file to be uploaded, abort if it can't be uploaded
            try:
                canonicalizedPath, canonicalizedFilename = fileManager.canonicalize(
                    target, upload_name
                )
            except Exception:
                _logger.exception(f"Error canonicalizing {upload_name} against {target}")
                abort(400, description="Can not upload file, invalid file name")

            recanonicalize = False
            provided_path = request.values.get("path")
            if provided_path:
                try:
                    canonicalizedPath = _normalize_upload_path(provided_path)
                    recanonicalize = True
                except ValueError:
                    _logger.warning("Rejecting invalid provided path %r", provided_path)
                    abort(400, description="Can not upload file, invalid provided path")

            provided_filename = request.values.get("filename")
            if provided_filename:
                try:
                    canonicalizedFilename = _sanitize_upload_filename(provided_filename)
                    recanonicalize = True
                except ValueError:
                    _logger.warning(
                        "Rejecting invalid provided filename %r", provided_filename
                    )
                    abort(
                        400, description="Can not upload file, invalid provided file name"
                    )

            try:
                if recanonicalize:
                    upload_name = f"{canonicalizedPath}/{canonicalizedFilename}"
                    canonicalizedPath, canonicalizedFilename = fileManager.canonicalize(
                        target, upload_name
                    )

                futurePath = fileManager.sanitize_path(target, canonicalizedPath)
                futureFilename = fileManager.sanitize_name(target, canonicalizedFilename)
            except Exception:
                _logger.exception(f"Error canonicalizing {upload_name} against {target}")
                abort(400, description="Can not upload file, invalid file name")

            if futureFilename is None:
                abort(400, description="Can not upload file, invalid file name")

            # prohibit overwriting currently selected file while it's being printed
            futureFullPath = fileManager.join_path(target, futurePath, futureFilename)
            futureFullPathInStorage = fileManager.path_in_storage(target, futureFullPath)

            if (
                str(printer.active_job) == f"{target}:{futureFullPathInStorage}"
            ):  # this should no longer require to be a full path in storage
                abort(
                    409,
                    description="Trying to overwrite file that is currently being printed",
                )

            if (
                fileManager.file_exists(target, futureFullPathInStorage)
                and request.values.get("noOverwrite") in valid_boolean_trues
            ):
                abort(409, description="File already exists and noOverwrite was set")

            if (
                fileManager.file_exists(target, futureFullPathInStorage)
                and not Permissions.FILES_DELETE.can()
            ):
                abort(
                    403,
                    description="File already exists, cannot overwrite due to a lack of permissions",
                )

            reselect = str(printer.current_job) == f"{target}:{futureFullPathInStorage}"

            upload_done = False

            def progress_callback(progress=None, done=False, failed=False):
                nonlocal upload_done
                upload_done = done or failed

            try:
                upload = octoprint.filemanager.util.DiskFileWrapper(
                    upload_name, upload_path
                )

                added_file = fileManager.add_file(
                    target,
                    futureFullPathInStorage,
                    upload,
                    allow_overwrite=True,
                    display=canonicalizedFilename,
                    user=user,
                    progress_callback=progress_callback,
                )
            except (OSError, StorageError) as e:
                if diskspace.is_no_space_error(e):
                    raise InsufficientStorage(
                        description=diskspace.low_space_message("upload files")
                    ) from e
                _abortWithException(e)

            if (
                original_upload_name is not None
                and fileManager.capabilities(target).metadata
            ):
                # The stored file carries the decompressed name; remember what
                # the client actually sent so the file list can show it later.
                source_name = os.path.basename(original_upload_name.replace("\\", "/"))
                try:
                    fileManager.set_additional_metadata(
                        target, added_file, "source", {"name": source_name}
                    )
                except (OSError, StorageError):
                    _logger.warning(
                        "Could not store the original upload name for %s",
                        added_file,
                        exc_info=True,
                    )

            validation = None
            if octoprint.filemanager.valid_file_type(added_file, "gcode") and (
                to_select or to_print or reselect
            ):
                job = fileManager.create_job(target, added_file, owner=user)
                try:
                    printer.set_job(job, print_after_select=to_print, force=force_print)
                except IncompleteGcodeFileError as exc:
                    # The file itself was uploaded successfully. Keep it
                    # selected so its validation is visible, but never claim
                    # that it was printed.
                    _logger.warning(
                        "Uploaded file %s:%s was not started: %s",
                        target,
                        added_file,
                        exc,
                    )
                    to_print = False
                    printer.set_job(job, print_after_select=False)
                if isinstance(job.validation, JobValidation):
                    validation = job.validation.model_dump()

            if userdata is not None:
                # upload included userdata, add this now to the metadata
                try:
                    fileManager.set_additional_metadata(
                        target, added_file, "userdata", userdata
                    )
                except StorageError:
                    # this should never happen as we already checked whether the storage
                    # supports metadata and whether the provided userdata is valid, but
                    # just in case...
                    pass

            payload = {
                "name": futureFilename,
                "path": added_file,
                "target": target,
                "select": select_request,
                "print": print_request,
                "effective_select": to_select,
                "effective_print": to_print,
            }
            if userdata is not None:
                payload["userdata"] = userdata
            eventManager.fire(Events.UPLOAD, payload)

            entry = apischema.ApiAddedEntry(
                name=futureFilename,
                display=futureFilename,
                path=added_file,
                origin=target,
                refs={
                    "resource": url_for(
                        ".readGcodeFile",
                        target=target,
                        filename=added_file,
                        _external=True,
                    )
                },
            )

            if fileManager.capabilities(target).read_file:
                quoted_name = urlquote(added_file)
                entry.refs["download"] = (
                    url_for("index", _external=True)
                    + f"downloads/files/{target}/{quoted_name}"
                )

            if api_version_matches(">=2.0.0"):
                resp = apischema.UploadResponse(
                    file=entry,
                    done=upload_done,
                    effectiveSelect=to_select,
                    effectivePrint=to_print,
                    validation=validation,
                )
            else:
                resp = apischema.UploadResponse_pre_2_0_0(
                    files={target: entry},
                    done=upload_done,
                    effectiveSelect=to_select,
                    effectivePrint=to_print,
                    validation=validation,
                )

            payload_data = resp.model_dump(by_alias=True)
            if payload_data.get("validation") is None:
                payload_data.pop("validation", None)
            r = make_response(
                jsonify(**payload_data),
                201,
            )
            r.headers["Location"] = entry.refs["resource"]
            return r

        elif "foldername" in request.values:
            if (
                target not in fileManager.registered_storages
                or not fileManager.capabilities(target).add_folder
            ):
                abort(400, description="target is invalid")

            _ensure_upload_disk_space()

            try:
                foldername = _sanitize_upload_filename(request.values["foldername"])
                canonicalizedPath, canonicalizedName = fileManager.canonicalize(
                    target, foldername
                )
                futurePath = fileManager.sanitize_path(target, canonicalizedPath)
                futureName = fileManager.sanitize_name(target, canonicalizedName)
            except ValueError:
                _logger.warning(
                    "Rejecting invalid folder name %r", request.values.get("foldername")
                )
                abort(400, description="Can not create folder, invalid folder name")

            if not futureName or not futurePath:
                abort(400, description="folder name is empty")

            provided_path = request.values.get("path")
            if provided_path:
                try:
                    futurePath = fileManager.sanitize_path(
                        target, _normalize_upload_path(provided_path)
                    )
                except ValueError:
                    _logger.warning(
                        "Rejecting invalid folder parent path %r", provided_path
                    )
                    abort(400, description="Can not create folder, invalid provided path")

            futureFullPath = fileManager.join_path(target, futurePath, futureName)
            futureFullPathInStorage = fileManager.path_in_storage(target, futureFullPath)
            if octoprint.filemanager.valid_file_type(futureName):
                abort(409, description="Can't create folder, please try another name")
            if fileManager.file_exists(target, futureFullPathInStorage):
                abort(
                    409,
                    description="Can't create folder, a file with that name already exists",
                )

            try:
                added_folder = fileManager.add_folder(
                    target,
                    futureFullPath,
                    display=canonicalizedName,
                    user=user,
                )
            except (OSError, StorageError) as e:
                if diskspace.is_no_space_error(e):
                    raise InsufficientStorage(
                        description=diskspace.low_space_message("upload files")
                    ) from e
                _abortWithException(e)

            folder = apischema.ApiAddedEntry(
                name=futureName,
                display=futureName,
                path=added_folder,
                origin=target,
                refs={
                    "resource": url_for(
                        ".readGcodeFile",
                        target=target,
                        filename=added_folder,
                        _external=True,
                    )
                },
            )

            if api_version_matches(">=2.0.0"):
                resp = apischema.UploadResponse(folder=folder, done=True)
            else:
                resp = apischema.UploadResponse_pre_2_0_0(folder=folder, done=True)

            r = make_response(jsonify(**resp.model_dump(by_alias=True)), 201)
            r.headers["Location"] = folder.refs["resource"]
            return r

        else:
            abort(400, description="No file to upload and no folder to create")

    except octoprint.filemanager.NoSuchStorage:
        abort(404)
    except OSError as e:
        if diskspace.is_no_space_error(e):
            raise InsufficientStorage(
                description=diskspace.low_space_message("upload files")
            ) from e
        raise
    finally:
        # add_file moves the prepared file or raises; any abort before that has
        # to leave neither the decompressed file nor staged chunks behind.
        if prepared_upload is not None:
            prepared_upload.cleanup()
        if chunked_upload_store is not None and finalized_upload_id is not None:
            chunked_upload_store.discard(finalized_upload_id)


@api.route("/files/<string:storage>/", methods=["POST"])
@api.route("/files/<string:storage>/<path:path>", methods=["POST"])
@no_firstrun_access
def gcodeFileCommand(storage, path=""):
    try:
        try:
            _validate_filename(storage, path)
        except ValueError:
            abort(404)

        # valid file commands, dict mapping command name to mandatory parameters
        valid_commands = {
            "select": [],
            "unselect": [],
            "slice": [],
            "analyse": [],
            "refresh_thumbnails": [],
            "set_favourite": ["favourite"],
            "copy": ["destination"],
            "move": ["destination"],
            "uploadSd": [],
        }

        command, data, response = get_json_command_from_request(request, valid_commands)
        if response is not None:
            return response

        if command == "uploadSd":
            command = "copy"
            data["storage"] = "printer"
            data["destination"] = path
            _logger.warning(
                "File command 'uploadSD' is outdated, use 'copy' with storage 'printer' instead"
            )

        user = current_user.get_name()

        if command == "select":
            with Permissions.FILES_SELECT.require(403):
                if not _verifyFileExists(storage, path):
                    abort(404)

                # selects/loads a file
                if not octoprint.filemanager.valid_file_type(path, type="machinecode"):
                    abort(
                        415,
                        description="Cannot select file for printing, not a machinecode file",
                    )

                if not printer.is_ready():
                    abort(
                        409,
                        description="Printer is already printing, cannot select a new file",
                    )

                start_print = False
                if "print" in data and data["print"] in valid_boolean_trues:
                    with Permissions.PRINT.require(403):
                        if not printer.is_operational():
                            abort(
                                409,
                                description="Printer is not operational, cannot directly start printing",
                            )
                        start_print = True

                params = data.get("params", {})
                force = data.get("force", False) is True
                job = fileManager.create_job(storage, path, owner=user, params=params)
                try:
                    printer.set_job(job, print_after_select=start_print, force=force)
                except IncompleteGcodeFileError as exc:
                    validation = (
                        job.validation.model_dump()
                        if isinstance(job.validation, JobValidation)
                        else None
                    )
                    return make_response(
                        jsonify(error=str(exc), validation=validation), 409
                    )

        elif command == "unselect":
            with Permissions.FILES_SELECT.require(403):
                if not printer.is_ready():
                    return make_response(
                        "Printer is already printing, cannot unselect current file", 409
                    )

                _, currentFilename = _getCurrentFile()
                if currentFilename is None:
                    return make_response(
                        "Cannot unselect current file when there is no file selected", 409
                    )

                if path != currentFilename and path != "current":
                    return make_response(
                        "Only the currently selected file can be unselected", 400
                    )

                printer.set_job(None)

        elif command == "set_favourite":
            with Permissions.FILES_UPLOAD.require(403):
                if not _verifyFileExists(storage, path):
                    abort(404)

                favourite = data["favourite"]
                if not isinstance(favourite, bool):
                    abort(400, description="favourite must be a boolean")

                if not fileManager.capabilities(storage).metadata:
                    abort(
                        400,
                        description=f"Favourites are not supported on storage {storage}",
                    )

                try:
                    fileManager.set_favourite(storage, path, favourite)
                except (OSError, StorageError) as e:
                    _abortWithException(e)

        elif command == "slice":
            with Permissions.SLICE.require(403):
                if not fileManager.capabilities(storage).path_on_disk:
                    abort(
                        400, description=f"Slicing is not supported on storage {storage}"
                    )

                if not _verifyFileExists(storage, path):
                    abort(404)

                try:
                    if "slicer" in data:
                        slicer = data["slicer"]
                        del data["slicer"]
                        slicer_instance = slicingManager.get_slicer(slicer)

                    elif "cura" in slicingManager.registered_slicers:
                        slicer = "cura"
                        slicer_instance = slicingManager.get_slicer("cura")

                    else:
                        abort(415, description="Cannot slice file, no slicer available")
                except octoprint.slicing.UnknownSlicer:
                    abort(404)

                if not any(
                    octoprint.filemanager.valid_file_type(path, type=source_file_type)
                    for source_file_type in slicer_instance.get_slicer_properties().get(
                        "source_file_types", ["model"]
                    )
                ):
                    abort(415, description="Cannot slice file, not a model file")

                cores = os.cpu_count()
                if (
                    slicer_instance.get_slicer_properties().get("same_device", True)
                    and (printer.is_printing() or printer.is_paused())
                    and (cores is None or cores < 2)
                ):
                    # slicer runs on same device as OctoPrint, slicing while printing is hence disabled
                    abort(
                        409,
                        description="Cannot slice on this slicer while printing on single core systems or systems of unknown core count due to performance reasons",
                    )

                if "destination" in data and data["destination"]:
                    destination = data["destination"]
                    del data["destination"]
                elif "gcode" in data and data["gcode"]:
                    destination = data["gcode"]
                    del data["gcode"]
                else:
                    name, _ = os.path.splitext(path)
                    destination = (
                        name
                        + "."
                        + slicer_instance.get_slicer_properties().get(
                            "destination_extensions", ["gco", "gcode", "g"]
                        )[0]
                    )

                full_path = destination
                if "path" in data and data["path"]:
                    full_path = fileManager.join_path(storage, data["path"], destination)
                else:
                    path, _ = fileManager.split_path(storage, path)
                    if path:
                        full_path = fileManager.join_path(storage, path, destination)

                canon_path, canon_name = fileManager.canonicalize(storage, full_path)
                sanitized_name = fileManager.sanitize_name(storage, canon_name)

                if canon_path:
                    full_path = fileManager.join_path(storage, canon_path, sanitized_name)
                else:
                    full_path = sanitized_name

                # prohibit overwriting the file that is currently being printed
                currentOrigin, currentFilename = _getCurrentFile()
                if (
                    currentFilename == full_path
                    and currentOrigin == storage
                    and (printer.is_printing() or printer.is_paused())
                ):
                    abort(
                        409,
                        description="Trying to slice into file that is currently being printed",
                    )

                if "profile" in data and data["profile"]:
                    profile = data["profile"]
                    del data["profile"]
                else:
                    profile = None

                if "printerProfile" in data and data["printerProfile"]:
                    printerProfile = data["printerProfile"]
                    del data["printerProfile"]
                else:
                    printerProfile = None

                if (
                    "position" in data
                    and data["position"]
                    and isinstance(data["position"], dict)
                    and "x" in data["position"]
                    and "y" in data["position"]
                ):
                    position = data["position"]
                    del data["position"]
                else:
                    position = None

                select_after_slicing = False
                if "select" in data and data["select"] in valid_boolean_trues:
                    if not Permissions.FILES_SELECT.can():
                        abort(
                            403,
                            description="You do not have the permissions to select for printing",
                        )
                    if not printer.is_operational():
                        abort(
                            409,
                            description="Printer is not operational, cannot directly select for printing",
                        )
                    select_after_slicing = True

                print_after_slicing = False
                if "print" in data and data["print"] in valid_boolean_trues:
                    if not Permissions.PRINT.can():
                        abort(
                            403,
                            description="You don't have the permissions to start printing",
                        )
                    if not printer.is_operational():
                        abort(
                            409,
                            description="Printer is not operational, cannot directly start printing",
                        )
                    select_after_slicing = print_after_slicing = True

                override_keys = [
                    k for k in data if k.startswith("profile.") and data[k] is not None
                ]
                overrides = {}
                for key in override_keys:
                    overrides[key[len("profile.") :]] = data[key]

                force = data.get("force", False) is True

                def slicing_done(target, path, select_after_slicing, print_after_slicing):
                    if select_after_slicing or print_after_slicing:
                        job = fileManager.create_job(target, path, owner=user)
                        try:
                            printer.set_job(
                                job,
                                print_after_select=print_after_slicing,
                                force=force,
                            )
                        except IncompleteGcodeFileError as exc:
                            _logger.warning(
                                "Sliced file %s:%s was not started: %s",
                                target,
                                path,
                                exc,
                            )
                            printer.set_job(job, print_after_select=False)

                try:
                    fileManager.slice(
                        slicer,
                        storage,
                        path,
                        storage,
                        full_path,
                        profile=profile,
                        printer_profile_id=printerProfile,
                        position=position,
                        overrides=overrides,
                        display=canon_name,
                        callback=slicing_done,
                        callback_args=(
                            storage,
                            full_path,
                            select_after_slicing,
                            print_after_slicing,
                        ),
                    )
                except octoprint.slicing.UnknownProfile:
                    abort(404, description="Unknown profile")

                location = url_for(
                    ".readGcodeFile",
                    target=storage,
                    filename=full_path,
                    _external=True,
                )
                result = {
                    "name": destination,
                    "path": full_path,
                    "display": canon_name,
                    "origin": storage,
                    "refs": {
                        "resource": location,
                        "download": url_for("index", _external=True)
                        + "downloads/files/"
                        + storage
                        + "/"
                        + urlquote(full_path),
                    },
                }

                r = make_response(jsonify(result), 202)
                r.headers["Location"] = location
                return r

        elif command == "analyse":
            with Permissions.FILES_UPLOAD.require(403):
                if not _verifyFileExists(storage, path):
                    abort(404)

                printer_profile = None
                if "printerProfile" in data and data["printerProfile"]:
                    printer_profile = data["printerProfile"]

                if not fileManager.analyse(
                    storage, path, printer_profile_id=printer_profile
                ):
                    abort(400, description="No analysis possible")

        elif command == "refresh_thumbnails":
            with Permissions.FILES_UPLOAD.require(403):
                if not fileManager.capabilities(storage).thumbnails:
                    abort(
                        400,
                        description=f"Thumbnails are not supported on storage {storage}",
                    )

                if not _verifyFileExists(storage, path) and not _verifyFolderExists(
                    storage, path
                ):
                    abort(404)

                recursive = data.get("recursive") in valid_boolean_trues
                force = data.get("force") in valid_boolean_trues

                fileManager.refresh_thumbnails(
                    storage, path, force=force, recursive=recursive
                )

        elif command == "copy" or command == "move":
            with Permissions.FILES_UPLOAD.require(403):
                allow_overwrite = data.get("allow_overwrite") in valid_boolean_trues

                if not _verifyFileExists(storage, path) and not _verifyFolderExists(
                    storage, path
                ):
                    abort(404)

                is_file = fileManager.file_exists(storage, path)
                is_folder = fileManager.folder_exists(storage, path)

                if not (is_file or is_folder):
                    abort(400, description=f"Neither file nor folder, can't {command}")

                dst_storage = data.get(
                    "storage", storage
                )  # if this is not the same as storage, this is a cross-storage operation

                if storage == dst_storage:
                    # general in-storage checks
                    capability = getattr(
                        fileManager.capabilities(storage),
                        f"{command}_{'file' if is_file else 'folder'}",
                        False,
                    )
                    if not capability:
                        abort(
                            400,
                            description=f"Storage {storage} does not support this operation",
                        )
                else:
                    # general cross-storage checks
                    if dst_storage not in fileManager.registered_storages:
                        abort(400, f"Target storage {dst_storage} is not available")

                    if not is_file:
                        abort(
                            400,
                            description=f"cross-storage {command} is only supported for files",
                        )

                    if not fileManager.capabilities(storage).read_file or (
                        command == "move"
                        and not fileManager.capabilities(storage).remove_file
                    ):
                        abort(
                            400,
                            description=f"Source storage {storage} does not support this operation",
                        )

                    if not fileManager.capabilities(dst_storage).write_file:
                        abort(
                            400,
                            description=f"Target storage {dst_storage} does not support this operation",
                        )

                _, name = fileManager.split_path(storage, path)

                sanitized_source = fileManager.path_in_storage(storage, path)

                try:
                    destination = sanitize_pathnames(data["destination"])
                except (TypeError, ValueError):
                    abort(400, description="Invalid destination")
                if fileManager.folder_exists(
                    dst_storage, destination
                ) and not destination.endswith("/"):
                    destination += "/"  # ensure target folders end on /, see #5393

                dst_path, dst_name = fileManager.split_path(dst_storage, destination)
                if not dst_name:
                    dst_name = name
                sanitized_destination = fileManager.join_path(
                    dst_storage,
                    fileManager.sanitize_path(dst_storage, dst_path),
                    fileManager.sanitize_name(dst_storage, dst_name),
                )

                # Check for exception thrown by _verifyFolderExists, if outside the root directory
                try:
                    if (
                        _verifyFolderExists(dst_storage, sanitized_destination)
                        and sanitized_destination != sanitized_source
                    ):
                        # destination is an existing folder and not ourselves (= display rename), we'll assume we are supposed
                        # to move filename to this folder under the same name
                        sanitized_destination = fileManager.join_path(
                            dst_storage,
                            fileManager.sanitize_path(dst_storage, destination),
                            fileManager.sanitize_name(dst_storage, name),
                        )

                    if (
                        (
                            _verifyFileExists(dst_storage, sanitized_destination)
                            or _verifyFolderExists(dst_storage, sanitized_destination)
                        )
                        and (
                            (dst_storage != storage)
                            or (sanitized_destination != sanitized_source)
                        )  # allow rename, but only in-storage
                        and not allow_overwrite
                    ):
                        # destination exists and is not the same item as source,
                        # we don't support overwriting move/rename
                        abort(409, description="File or folder does already exist")

                    # if we get here, internal source and destination might still be identical, but we might want to
                    # do a display rename, which the storages should support...

                except HTTPException:
                    raise
                except Exception:
                    abort(
                        409,
                        description="Exception thrown by storage, bad folder/file name?",
                    )

                upload_done = False

                def progress_callback(progress=None, done=False, failed=False):
                    nonlocal upload_done
                    upload_done = done or failed

                try:
                    if command == "copy":
                        if _verifyPathExists(dst_storage, sanitized_destination):
                            # overwrite
                            if not Permissions.FILES_DELETE.can():
                                abort(
                                    403,
                                    description="File already exists, cannot overwrite due to a lack of permissions",
                                )

                            if _isBusy(dst_storage, sanitized_destination):
                                abort(
                                    409,
                                    description="Trying to overwrite a file or folder that is currently in use",
                                )

                        if dst_storage == storage:
                            if is_file:
                                fileManager.copy_file(
                                    storage,
                                    path,
                                    sanitized_destination,
                                    allow_overwrite=allow_overwrite,
                                )
                            else:
                                fileManager.copy_folder(
                                    storage,
                                    path,
                                    sanitized_destination,
                                    allow_overwrite=allow_overwrite,
                                )

                        else:
                            fileManager.copy_file_across_storage(
                                storage,
                                path,
                                dst_storage,
                                sanitized_destination,
                                allow_overwrite=allow_overwrite,
                                progress_callback=progress_callback,
                            )

                    elif command == "move":
                        with Permissions.FILES_DELETE.require(403):
                            if _isBusy(storage, path):
                                abort(
                                    409,
                                    description="Trying to move a file or folder that is currently in use",
                                )

                            if _verifyPathExists(
                                dst_storage, sanitized_destination
                            ) and _isBusy(dst_storage, sanitized_destination):
                                abort(
                                    409,
                                    description="Trying to overwrite a file or folder that is currently in use",
                                )

                            # deselect the file if it's currently selected
                            currentOrigin, currentFilename = _getCurrentFile()
                            if (
                                currentOrigin is not None
                                and currentOrigin == storage
                                and currentFilename is not None
                                and path == currentFilename
                            ):
                                printer.set_job(None)

                            if dst_storage == storage:
                                # we explicitly use new_path instead of sanitized_destination below, to make renaming work in same storage
                                new_path = fileManager.join_path(
                                    dst_storage,
                                    dst_path,
                                    dst_name,
                                )
                                if is_file:
                                    fileManager.move_file(
                                        storage,
                                        path,
                                        new_path,
                                        allow_overwrite=allow_overwrite,
                                    )
                                else:
                                    fileManager.move_folder(
                                        storage,
                                        path,
                                        new_path,
                                        allow_overwrite=allow_overwrite,
                                    )
                            else:
                                fileManager.move_file_across_storage(
                                    storage,
                                    path,
                                    dst_storage,
                                    sanitized_destination,
                                    allow_overwrite=allow_overwrite,
                                    progress_callback=progress_callback,
                                )

                except octoprint.filemanager.storage.StorageError as e:
                    _abortWithException(e)

                location = url_for(
                    ".readGcodeFile",
                    target=dst_storage,
                    filename=sanitized_destination,
                    _external=True,
                )
                result = {
                    "name": name,
                    "path": sanitized_destination,
                    "origin": dst_storage,
                    "done": upload_done,
                    "refs": {"resource": location},
                }
                if is_file and fileManager.capabilities(dst_storage).read_file:
                    result["refs"]["download"] = (
                        url_for("index", _external=True)
                        + "downloads/files/"
                        + dst_storage
                        + "/"
                        + urlquote(sanitized_destination)
                    )

                r = make_response(jsonify(result), 201)
                r.headers["Location"] = location
                return r

    except octoprint.filemanager.NoSuchStorage:
        abort(404)

    return NO_CONTENT


@api.route("/files/<string:target>/<path:filename>", methods=["DELETE"])
@no_firstrun_access
@Permissions.FILES_DELETE.require(403)
def deleteGcodeFile(filename, target):
    try:
        if not _validate_filename(target, filename):
            abort(404)
    except ValueError:
        abort(404)

    if not _verifyFileExists(target, filename) and not _verifyFolderExists(
        target, filename
    ):
        abort(404)

    if target not in fileManager.registered_storages:
        abort(404)

    if _verifyFileExists(target, filename):
        if not fileManager.capabilities(target).remove_file:
            abort(400, description=f"Files on {target} cannot be deleted")

        if _isBusy(target, filename):
            abort(409, description="Trying to delete a file that is currently in use")

        # deselect the file if it's currently selected
        currentOrigin, currentPath = _getCurrentFile()
        if (
            currentPath is not None
            and currentOrigin == target
            and filename == currentPath
        ):
            printer.set_job(None)

        # delete it
        try:
            fileManager.remove_file(target, filename)
        except (OSError, StorageError) as e:
            _abortWithException(e)

    elif _verifyFolderExists(target, filename):
        if not fileManager.capabilities(target).remove_folder:
            abort(400, description=f"Folders on {target} cannot be deleted")

        if _isBusy(target, filename):
            abort(
                409,
                description="Trying to delete a folder that contains a file that is currently in use",
            )

        # deselect the file if it's currently selected
        currentOrigin, currentPath = _getCurrentFile()
        if (
            currentPath is not None
            and currentOrigin == target
            and fileManager.file_in_path(target, filename, currentPath)
        ):
            printer.set_job(None)

        # delete it
        try:
            fileManager.remove_folder(target, filename, recursive=True)
        except (OSError, StorageError) as e:
            _abortWithException(e)

    return NO_CONTENT


@api.route("/files/statistics/<string:target>/<path:filename>", methods=["DELETE"])
@no_firstrun_access
@Permissions.FILES_DELETE.require(403)
def clearFileStatistics(target, filename):
    try:
        if not _validate_filename(target, filename):
            abort(404)
    except ValueError:
        abort(404)

    if target not in fileManager.registered_storages:
        abort(404)

    if not _verifyFileExists(target, filename):
        abort(404)

    unsupported_description = f"Print statistics on {target} cannot be cleared"
    if not fileManager.capabilities(target).history:
        abort(400, description=unsupported_description)

    if _isBusy(target, filename):
        abort(
            409,
            description="Trying to clear the statistics of a file that is currently in use",
        )

    try:
        fileManager.clear_history(target, filename)
    except StorageError as e:
        if e.code == StorageError.UNSUPPORTED:
            abort(400, description=unsupported_description)
        _abortWithException(e)
    except OSError as e:
        _abortWithException(e)

    file = _getFileDetails(target, filename, recursive=False)
    if not file:
        abort(404)

    return jsonify(file.model_dump(by_alias=True, exclude_none=True))


def _abortWithException(error):
    if type(error) is StorageError:
        _logger.error(f"{error}: {error.code}", exc_info=error.cause)
        if error.code == StorageError.INVALID_DIRECTORY:
            abort(400, description="Could not create folder, invalid directory")
        elif error.code == StorageError.INVALID_FILE:
            abort(415, description="Could not upload file, invalid type")
        elif error.code == StorageError.INVALID_SOURCE:
            abort(404, description="Source path does not exist, invalid source")
        elif error.code == StorageError.INVALID_DESTINATION:
            abort(400, description="Destination is invalid")
        elif error.code == StorageError.DOES_NOT_EXIST:
            abort(404, description="Does not exist")
        elif error.code == StorageError.ALREADY_EXISTS:
            abort(409, description="File or folder already exists")
        elif error.code == StorageError.SOURCE_EQUALS_DESTINATION:
            abort(400, description="Source and destination are the same folder")
        elif error.code == StorageError.NOT_EMPTY:
            abort(409, description="Folder is not empty")
        elif error.code == StorageError.UNSUPPORTED:
            abort(400, description="Operation is unsupported on this storage type")
        elif error.code == StorageError.UNKNOWN:
            _logger.exception(error)
            abort(500, description=str(error.cause).partition(":")[0])
        else:
            _logger.exception(error)
            abort(500, description=error)
    else:
        _logger.exception(error)
        abort(500, description=str(error).partition(":")[0])


def _getCurrentFile():
    currentJob = printer.get_current_job()
    if (
        currentJob is not None
        and "file" in currentJob
        and "path" in currentJob["file"]
        and "origin" in currentJob["file"]
    ):
        return currentJob["file"]["origin"], currentJob["file"]["path"]
    else:
        return None, None


def _validate_filename(target, filename):
    return fileManager.join_path(target, *fileManager.sanitize(target, filename))


class WerkzeugFileWrapper(octoprint.filemanager.util.AbstractFileWrapper):
    """
    A wrapper around a Werkzeug ``FileStorage`` object.

    Arguments:
        file_obj (werkzeug.datastructures.FileStorage): The Werkzeug ``FileStorage`` instance to wrap.

    .. seealso::

       `werkzeug.datastructures.FileStorage <http://werkzeug.pocoo.org/docs/0.10/datastructures/#werkzeug.datastructures.FileStorage>`_
            The documentation of Werkzeug's ``FileStorage`` class.
    """

    def __init__(self, file_obj):
        octoprint.filemanager.util.AbstractFileWrapper.__init__(self, file_obj.filename)
        self.file_obj = file_obj

    def save(self, path):
        """
        Delegates to ``werkzeug.datastructures.FileStorage.save``
        """
        self.file_obj.save(path)

    def stream(self):
        """
        Returns ``werkzeug.datastructures.FileStorage.stream``
        """
        return self.file_obj.stream
