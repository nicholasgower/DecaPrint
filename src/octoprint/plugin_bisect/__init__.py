"""Diagnostic plugin bisect mode.

The package holds the shared session engine used by the CLI (``octoprint
plugin-bisect``), the startup integration and the bundled ``pluginbisect``
web plugin.  It lives outside :mod:`octoprint.plugins` on purpose: it is not
a plugin and must be importable without initializing the plugin system.
"""

from .engine import (  # noqa: F401
    BisectEngine,
    BisectError,
    CorruptStateError,
    InvalidStateError,
    NoSessionError,
    SessionExistsError,
    abort_session,
    detect_safe_mode_evidence,
    get_status,
    mark_server_startup_complete,
    prepare_server_startup,
    record_result,
    restore_original_disabled,
    start_session,
)
from .lock import (  # noqa: F401
    ServerLock,
    acquire_server_lock,
    is_server_locked,
    probe_server_address,
    release_server_lock,
)
from .storage import (  # noqa: F401
    latest_report,
    report_summary,
    reports_dir,
    session_path,
)

__all__ = [
    "BisectEngine",
    "BisectError",
    "CorruptStateError",
    "InvalidStateError",
    "NoSessionError",
    "ServerLock",
    "SessionExistsError",
    "abort_session",
    "acquire_server_lock",
    "detect_safe_mode_evidence",
    "get_status",
    "is_server_locked",
    "latest_report",
    "mark_server_startup_complete",
    "prepare_server_startup",
    "probe_server_address",
    "record_result",
    "release_server_lock",
    "report_summary",
    "reports_dir",
    "restore_original_disabled",
    "session_path",
    "start_session",
]
