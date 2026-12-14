__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Registry of all printers known to this DecaPrint instance.

The printer registered under :data:`DEFAULT_PRINTER_ID` is the legacy printer: it owns the
historic ``printerConnection`` settings, the ``"printer"`` file storage destination and the
historic print-recovery file. Additional printers are configured under the ``printers``
settings section (see ``octoprint.schema.config.printers``).

This registry is an additive internal component. The historic module global
``octoprint.server.printer`` keeps referencing the default printer instance for the whole
process lifetime, so existing plugins and core modules importing it are unaffected.
"""

import re
import threading

DEFAULT_PRINTER_ID = "default"

_PRINTER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def validate_printer_id(printer_id):
    """
    Validates a printer id. Ids must be URL- and storage-safe slugs; they appear in URL
    path segments and in file storage keys, so ``/``, ``:`` and whitespace are not allowed.
    """
    if not isinstance(printer_id, str) or not _PRINTER_ID_PATTERN.match(printer_id):
        raise ValueError(
            "Invalid printer id {!r}: ids must match {}".format(
                printer_id, _PRINTER_ID_PATTERN.pattern
            )
        )
    return printer_id


def printer_storage_key(printer_id) -> str:
    """Returns the file manager storage key for a printer's SD card storage."""
    if printer_id is None or printer_id == DEFAULT_PRINTER_ID:
        return "printer"
    return f"printer_{printer_id}"


def printer_id_from_storage_key(storage) -> str | None:
    """
    Returns the printer id a file manager storage key belongs to, or ``None`` if
    the storage is not a printer SD card storage. The default printer keeps the
    historic ``printer`` key; additional printers use ``printer_<id>``.
    """
    if storage == "printer":
        return DEFAULT_PRINTER_ID
    if isinstance(storage, str) and storage.startswith("printer_"):
        printer_id = storage[len("printer_") :]
        if printer_id:
            return printer_id
    return None


def normalize_printer_id(printer_id) -> str:
    """Returns a usable printer id, falling back to the default printer."""
    if isinstance(printer_id, str) and printer_id:
        return printer_id
    return DEFAULT_PRINTER_ID


def stamp_event_payload(payload, printer_id):
    """
    Stamps ``printer_id`` onto an event payload for non-default printers. The
    default printer keeps the historic payload shape (no ``printer_id`` key),
    and a missing payload becomes a minimal dict for non-default events so
    subscriptions can still route the event.
    """
    printer_id = normalize_printer_id(printer_id)
    if printer_id == DEFAULT_PRINTER_ID:
        return payload
    if payload is None:
        payload = {}
    if isinstance(payload, dict):
        payload["printer_id"] = printer_id
    return payload


class PrinterRegistry:
    """Maps printer ids to printer instances plus their static metadata."""

    def __init__(self):
        self._lock = threading.RLock()
        self._printers = {}
        self._metadata = {}

    def register(self, printer_id, printer, metadata=None):
        validate_printer_id(printer_id)
        with self._lock:
            if printer_id in self._printers:
                raise ValueError(f"Duplicate printer id {printer_id!r}")
            self._printers[printer_id] = printer
            self._metadata[printer_id] = dict(metadata) if metadata else {}
            return printer

    def get(self, printer_id=None):
        """Returns the printer for ``printer_id`` (default printer when omitted)."""
        if printer_id is None:
            printer_id = DEFAULT_PRINTER_ID
        with self._lock:
            try:
                return self._printers[printer_id]
            except KeyError:
                raise KeyError(f"Unknown printer id {printer_id!r}") from None

    # ``resolve`` reads better at API call sites; it is the same operation as ``get``.
    resolve = get

    def unregister(self, printer_id):
        """Removes a printer from the registry. The default printer cannot be removed."""
        if printer_id == DEFAULT_PRINTER_ID:
            raise ValueError("The default printer cannot be unregistered")
        with self._lock:
            try:
                printer = self._printers.pop(printer_id)
            except KeyError:
                raise KeyError(f"Unknown printer id {printer_id!r}") from None
            self._metadata.pop(printer_id, None)
            return printer

    def metadata(self, printer_id=None):
        if printer_id is None:
            printer_id = DEFAULT_PRINTER_ID
        with self._lock:
            return dict(self._metadata.get(printer_id, {}))

    def update_metadata(self, printer_id, metadata, merge=True):
        """Updates the metadata of a registered printer and returns the new copy."""
        with self._lock:
            if printer_id not in self._printers:
                raise KeyError(f"Unknown printer id {printer_id!r}")
            if merge:
                updated = dict(self._metadata.get(printer_id, {}))
                updated.update(metadata or {})
            else:
                updated = dict(metadata or {})
            self._metadata[printer_id] = updated
            return dict(updated)

    def ids(self):
        with self._lock:
            return list(self._printers.keys())

    def items(self):
        with self._lock:
            return list(self._printers.items())

    def all(self):
        with self._lock:
            return list(self._printers.values())

    def __contains__(self, printer_id):
        with self._lock:
            return printer_id in self._printers

    def __len__(self):
        with self._lock:
            return len(self._printers)

    @property
    def default(self):
        return self.get(DEFAULT_PRINTER_ID)

    @property
    def default_id(self):
        return DEFAULT_PRINTER_ID
