"""Server runtime lock and offline server detection."""

from __future__ import annotations

import os
import socket
from urllib.parse import urlparse

from .storage import bisect_dir, ensure_dir, lock_path

_LOCK_BYTE_COUNT = 1


class ServerLock:
    """Cross-platform exclusive OS file lock held for the server lifetime."""

    def __init__(self, path):
        self.path = os.fspath(path)
        self._handle = None

    @property
    def acquired(self):
        return self._handle is not None

    def acquire(self):
        if self._handle is not None:
            return True

        directory = os.path.dirname(os.path.abspath(self.path))
        ensure_dir(directory)
        handle = open(self.path, "a+b")  # noqa: SIM115 - handle is held
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)

            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, _LOCK_BYTE_COUNT)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                handle.close()
            except OSError:
                pass
            return False

        self._handle = handle
        return True

    def release(self):
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, _LOCK_BYTE_COUNT)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                handle.close()
            except OSError:
                pass

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError("Server runtime lock is already held")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


# Process-wide lock handle for the running server.
_HELD_LOCK = None


def acquire_server_lock(settings, data_dir=None):
    """Acquire the runtime lock for this process (idempotent).

    Returns the :class:`ServerLock` if acquired or already held by this
    process, ``None`` if another process holds it.
    """

    global _HELD_LOCK
    if _HELD_LOCK is not None and _HELD_LOCK.acquired:
        return _HELD_LOCK
    lock = ServerLock(lock_path(settings, data_dir))
    if not lock.acquire():
        return None
    _HELD_LOCK = lock
    return lock


def release_server_lock(lock=None):
    global _HELD_LOCK
    target = lock if lock is not None else _HELD_LOCK
    if target is None:
        return
    target.release()
    if target is _HELD_LOCK:
        _HELD_LOCK = None


def is_server_locked(settings=None, data_dir=None):
    """Return ``True`` when another process (or this one) holds the lock."""

    global _HELD_LOCK
    path = lock_path(settings, data_dir)
    if _HELD_LOCK is not None and _HELD_LOCK.acquired:
        if os.path.abspath(_HELD_LOCK.path) == os.path.abspath(path):
            return True
    if not os.path.exists(path):
        return False
    probe = ServerLock(path)
    if probe.acquire():
        probe.release()
        return False
    return True


def probe_host_port(host, port, timeout=0.5):
    """Return True when a TCP connection to host:port succeeds."""

    if not host:
        host = "127.0.0.1"
    else:
        host = str(host).strip()
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        if host in ("0.0.0.0", "*", ""):
            host = "127.0.0.1"
        elif host == "::":
            host = "::1"
    try:
        port = int(port)
    except (TypeError, ValueError):
        return False
    if port <= 0 or port > 65535:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _configured_address(settings):
    host = settings.get(["server", "host"])
    port = settings.get(["server", "port"])
    if not port:
        port = 5000
    return host, port


def probe_server_address(settings, timeout=0.5):
    """Probe the configured server address as a fallback check."""

    host, port = _configured_address(settings)
    return probe_host_port(host, port, timeout=timeout)


def server_is_running(settings, data_dir=None, probe=True):
    """True when the lock is held or the configured address accepts connections."""

    if is_server_locked(settings, data_dir):
        return True
    if probe and probe_server_address(settings):
        return True
    return False


def normalize_bind_host(host):
    parsed = urlparse(host) if "://" in str(host) else None
    if parsed:
        return parsed.hostname, parsed.port
    return host, None


# Keep ensure_dir imported for callers that monkeypatch the data folder.
__all__ = [
    "ServerLock",
    "acquire_server_lock",
    "bisect_dir",
    "ensure_dir",
    "is_server_locked",
    "normalize_bind_host",
    "probe_host_port",
    "probe_server_address",
    "release_server_lock",
    "server_is_running",
]
