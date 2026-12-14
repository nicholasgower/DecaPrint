"""Secret references in ``config.yaml``.

**DecaPrint exclusive.** OctoPrint has no indirection in the settings chain, so a
secret has to be written into ``config.yaml`` in plaintext. DecaPrint resolves
references when a value is read out of the layered settings map:

``${secret:NAME}``
    from the environment variable ``NAME``, then from ``secrets.yaml``

``${NAME}``
    the same lookup, but only when ``secrets.implicitReferences`` is enabled in
    ``config.yaml``. It is off by default because configuration values such as
    system commands, G-code scripts and plugin settings can legitimately contain
    shell-style ``${NAME}`` text.

``secrets.yaml`` is a plain YAML mapping that sits next to ``config.yaml`` and is
meant to be kept out of version control::

    webcam_password: hunter2
    plugin_tokens:
      my_plugin: 0123456789abcdef

A reference uses the dotted name ``plugin_tokens.my_plugin`` for a nested entry and
a name may also address the environment. The environment wins over the file, the file
wins over whatever ``config.yaml`` itself contains, and a value written directly into
``config.yaml`` is the last candidate. Only the reference is ever stored, so
``config.yaml`` can be committed.

Escape a literal reference with a second dollar sign, ``$${secret:NAME}`` (or
``$${NAME}`` when implicit references are enabled).

Resolution happens after a value has been read from the settings chain, never when it
is written, so the on-disk configuration keeps the reference. Callers that build a
view for a client (the settings API, ``octoprint config``) enter :func:`redacted`,
which replaces every value that resolves from a reference with :data:`PLACEHOLDER`
instead of reading it, so a resolved secret cannot leave the process.

An unresolvable reference raises :class:`SecretResolutionError`, which names the
configuration key and the reference but never a value or candidate value. The
settings manager turns that into a startup error for the configuration it loads.
"""

__author__ = "DecaPrint"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

import contextlib
import contextvars
import logging
import os
import stat
import threading
from typing import NamedTuple

from yaml import YAMLError

from octoprint.util import yaml

SECRETS_FILENAME = "secrets.yaml"
"""Name of the secrets file, looked up next to the configuration file."""

PLACEHOLDER = "<secret>"
"""What every reference reads as while :func:`redacted` is active."""

_redacted = contextvars.ContextVar("octoprint_secrets_redacted", default=False)


@contextlib.contextmanager
def redacted():
    """Resolve references to :data:`PLACEHOLDER` instead of their secret.

    A view built inside this context carries no resolved secret and can be handed to
    a client, a log or a terminal. The flag is a :mod:`contextvars` value, so it is
    re-entrant, thread safe and does not leak into the caller once the block ends.
    """
    token = _redacted.set(True)
    try:
        yield
    finally:
        _redacted.reset(token)


def is_redacted():
    """Whether the current context resolves references to the placeholder."""
    return _redacted.get()


class Reference(NamedTuple):
    """A single ``${...}`` reference: the name it addresses and its source text."""

    name: str
    text: str


class SecretError(Exception):
    """Base class for secret handling problems.

    Exceptions of this hierarchy are written so that they can be logged and shown to
    an administrator: they name files, configuration keys and reference names, never a
    resolved value or a candidate for it.
    """


class SecretResolutionError(SecretError):
    """A reference could not be resolved."""

    def __init__(self, key, reference, reason):
        self.key = key
        self.reference = reference
        self.reason = reason
        super().__init__(str(self))

    def __str__(self):
        return (
            f"The secret reference {self.reference} for {self.key} cannot be "
            f"resolved: {self.reason}"
        )


class SecretsFileError(SecretError):
    """The secrets file cannot be used at all."""

    def __init__(self, path, reason):
        self.path = path
        self.reason = reason
        super().__init__(str(self))

    def __str__(self):
        return f"The secrets file {self.path} cannot be used: {self.reason}"


class UnresolvedReferences(SecretError):
    """One or more references of a configuration could not be resolved."""

    def __init__(self, problems, secrets_file=None):
        self.problems = problems
        self.secrets_file = secrets_file
        super().__init__(str(self))

    def __str__(self):
        lines = [str(problem) for problem in self.problems]
        message = (
            "Secret references in the configuration cannot be resolved:\n  - "
            + "\n  - ".join(lines)
        )
        if self.secrets_file:
            message += (
                f"\nSet the environment variables or add the entries to "
                f"{self.secrets_file} (mode 0600) and restart. "
                f"Run `octoprint config secrets` to check the references without "
                f"printing any value."
            )
        return message


def _parse_reference(token, implicit=True):
    """Returns the name a reference token addresses, or ``None`` if it is not one."""
    token = token.strip()
    if token.startswith("secret:"):
        name = token[len("secret:") :].strip()
    elif implicit:
        name = token
    else:
        return None

    if not name:
        return None

    # Restrict the accepted names so that unrelated text such as `${1}` in a gcode
    # script or a Jinja template is not mistaken for a reference.
    first = name[0]
    if not (first.isascii() and (first.isalpha() or first == "_")):
        return None
    for char in name[1:]:
        if char.isascii() and (char.isalnum() or char in "_-."):
            continue
        return None
    return name


def split_reference(value, implicit=True):
    """Splits a string into literal and reference segments.

    Returns a list of ``(literal, reference)`` tuples: exactly one of the two is set
    for every entry, and ``literal`` never contains a reference. A ``$$`` escape is
    turned into a single ``$``. With ``implicit`` false only ``${secret:NAME}`` is a
    reference and a bare ``${NAME}`` stays literal.
    """
    segments = []
    index = 0
    length = len(value)

    while index < length:
        start = value.find("${", index)
        if start < 0:
            segments.append((value[index:], None))
            break

        if start > 0 and value[start - 1] == "$":
            end = value.find("}", start)
            if end < 0:
                if implicit:
                    segments.append((value[index : start - 1] + value[start:], None))
                else:
                    segments.append((value[index:], None))
                break
            if _parse_reference(value[start + 2 : end], implicit=implicit) is None:
                # Not a reference in this mode, so leaving the dollars untouched is
                # safer than changing unrelated shell or template text.
                segments.append((value[index : end + 1], None))
                index = end + 1
                continue
            # escaped reference: drop one "$" and keep the rest literally
            segments.append((value[index : start - 1] + value[start : end + 1], None))
            index = end + 1
            continue

        end = value.find("}", start)
        if end < 0:
            segments.append((value[index:], None))
            break

        name = _parse_reference(value[start + 2 : end], implicit=implicit)
        if name is None:
            # not a reference after all, keep it exactly as written
            segments.append((value[index : end + 1], None))
            index = end + 1
            continue

        if start > index:
            segments.append((value[index:start], None))
        segments.append((None, Reference(name, value[start : end + 1])))
        index = end + 1

    return segments


def contains_reference(value, implicit=True):
    """Whether a string value carries at least one reference."""
    return isinstance(value, str) and any(
        reference is not None
        for _, reference in split_reference(value, implicit=implicit)
    )


def implicit_references_enabled(data):
    """Reads ``secrets.implicitReferences`` from a raw configuration mapping."""
    if not isinstance(data, dict):
        return None
    secrets = data.get("secrets")
    if not isinstance(secrets, dict) or "implicitReferences" not in secrets:
        return None
    return bool(secrets["implicitReferences"])


def _format_key(key):
    if isinstance(key, (list, tuple)):
        key = ".".join(str(part) for part in key)
    return key or "the configuration"


def _lookup_entry(data, name):
    """Looks ``name`` up in the secrets mapping, by literal key or dotted path."""
    if name in data:
        return data[name]

    current = data
    for part in name.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


_MISSING = object()


class SecretsResolver:
    """Resolves secret references and validates a configuration against them."""

    def __init__(self, configfile, logger=None, environ=None, implicit_references=False):
        self._configfile = configfile
        self._logger = logger or logging.getLogger(__name__)
        self._environ = environ
        self._path = os.path.join(
            os.path.dirname(os.path.abspath(configfile)), SECRETS_FILENAME
        )
        self._lock = threading.RLock()
        self._secrets = None
        self._fingerprint = None
        self._warned_platform = False
        self._implicit_references = bool(implicit_references)

    @property
    def path(self):
        """Absolute path of the secrets file belonging to the configuration."""
        return self._path

    @property
    def environ(self):
        return self._environ if self._environ is not None else os.environ

    @property
    def implicit_references(self):
        """Whether a bare ``${NAME}`` reference is resolved."""
        return self._implicit_references

    @implicit_references.setter
    def implicit_references(self, value):
        with self._lock:
            self._implicit_references = bool(value)

    def contains_reference(self, value):
        """Whether ``value`` carries a reference under this resolver's settings."""
        with self._lock:
            implicit = self._implicit_references
        return contains_reference(value, implicit=implicit)

    def invalidate(self):
        """Forgets the parsed secrets file; the next lookup reads it again."""
        with self._lock:
            self._secrets = None
            self._fingerprint = None

    # ~~ reading the file

    def _check_permissions(self, st):
        if os.name != "posix":
            if not self._warned_platform:
                self._warned_platform = True
                self._logger.warning(
                    f"Secret file permissions cannot be verified on this platform. "
                    f"Make sure {self._path} is only readable by the account that "
                    f"runs the server."
                )
            return

        mode = stat.S_IMODE(st.st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SecretsFileError(
                self._path,
                f"it is accessible to group or other users (mode {mode:04o}). "
                f"Restrict it with `chmod 600 {self._path}`",
            )

    def _parse_locked(self, file, st):
        self._check_permissions(st)

        try:
            data = yaml.load_from_file(file=file)
        except OSError as exc:
            raise SecretsFileError(
                self._path, f"it cannot be read ({exc.strerror})"
            ) from None
        except YAMLError as exc:
            # The parser's own message quotes the surrounding file content, which can
            # be the secret itself, so only the position is passed on.
            mark = getattr(exc, "problem_mark", None)
            where = f" (line {mark.line + 1})" if mark is not None else ""
            raise SecretsFileError(self._path, f"it is not valid YAML{where}") from None

        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise SecretsFileError(
                self._path, "it does not contain a mapping of names to values"
            )

        self._secrets = data
        self._fingerprint = (st.st_mtime_ns, st.st_size, st.st_mode)
        return self._secrets

    def _open_locked(self):
        """Opens the secrets file and returns ``(file, fstat result)``.

        The descriptor is opened first and ``fstat`` checks the permissions of that
        exact file, so a path swapped between a separate stat and open cannot slip past
        the permission check.
        """
        try:
            file = open(self._path, encoding="utf-8-sig")
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise SecretsFileError(
                self._path, f"it cannot be read ({exc.strerror})"
            ) from None

        try:
            st = os.fstat(file.fileno())
        except OSError as exc:
            file.close()
            raise SecretsFileError(
                self._path, f"it cannot be read ({exc.strerror})"
            ) from None
        return file, st

    def _load(self):
        with self._lock:
            if self._secrets is not None:
                return self._secrets

            try:
                file, st = self._open_locked()
            except FileNotFoundError:
                self._secrets = {}
                self._fingerprint = None
                return self._secrets

            with file:
                return self._parse_locked(file, st)

    def _reload_if_changed(self):
        with self._lock:
            try:
                file, st = self._open_locked()
            except FileNotFoundError:
                if self._fingerprint is None:
                    if self._secrets is None:
                        self._secrets = {}
                    return False
                # the file was there when it was read and is gone now, so a secret it
                # provided must not stay usable
                self._secrets = {}
                self._fingerprint = None
                return True
            except SecretsFileError:
                # An unreadable file must not keep serving the last cached secrets.
                self._secrets = None
                self._fingerprint = None
                raise

            with file:
                fingerprint = (st.st_mtime_ns, st.st_size, st.st_mode)
                if self._secrets is not None and fingerprint == self._fingerprint:
                    return False
                # A changed or replaced file is parsed from the descriptor that was
                # just checked, and the old cache is dropped first so a failure cannot
                # leave stale secrets usable.
                self._secrets = None
                self._fingerprint = None
                self._parse_locked(file, st)
                return True

    # ~~ resolving

    def lookup(self, reference, key="the configuration"):
        """Resolves one reference to ``(value, source)``.

        Raises :class:`SecretResolutionError` when the reference does not resolve.
        The message names the key, the reference and the candidates that were tried,
        never a value that was found or rejected.
        """
        if isinstance(reference, str):
            reference = Reference(reference, f"${{{reference}}}")

        name = reference.name

        if name in self.environ:
            return self.environ[name], "the environment"

        # Pick up an edited, replaced or removed secrets file without a restart.
        # A resolved reference is not a hot path: the settings API and `config get`
        # never come here, only the code that actually consumes the secret does.
        with self._lock:
            data = self._load()
            if self._reload_if_changed():
                data = self._load()

        value = _lookup_entry(data, name)

        if value is _MISSING:
            raise SecretResolutionError(
                key,
                reference.text,
                f"the environment variable {name} is not set and {self._path} has "
                f"no entry named {name}",
            )

        if value is None or isinstance(value, (dict, list, tuple)):
            raise SecretResolutionError(
                key,
                reference.text,
                f"the entry {name} in {self._path} is not a single value",
            )

        if isinstance(value, bool):
            return ("true" if value else "false"), self._path
        return str(value), self._path

    def resolve_string(self, value, key="the configuration", redacted=None):
        """Resolves the references of a string.

        Returns ``(resolved, touched)``. With ``redacted`` set, a string that carries
        a reference becomes :data:`PLACEHOLDER` without resolving it at all.
        """
        if redacted is None:
            redacted = is_redacted()

        segments = split_reference(value, implicit=self._implicit_references)
        references = [reference for _, reference in segments if reference is not None]
        if not references:
            if "$${" in value:
                # only an escape, nothing to resolve
                return "".join(literal for literal, _ in segments), False
            return value, False

        if redacted:
            return PLACEHOLDER, True

        resolved = "".join(
            literal if reference is None else self.lookup(reference, key)[0]
            for literal, reference in segments
        )
        return resolved, True

    def resolve(self, value, key=(), redacted=None):
        """Resolves every reference below ``value``.

        Returns ``(resolved, touched)``. Containers are only copied when a reference
        below them was resolved, so an untouched tree keeps its identity.
        """
        if redacted is None:
            redacted = is_redacted()

        if isinstance(value, str):
            if "${" not in value:
                return value, False
            return self.resolve_string(value, _format_key(key), redacted=redacted)

        if isinstance(value, dict):
            touched = False
            result = {}
            for child_key, child_value in value.items():
                resolved, child_touched = self.resolve(
                    child_value, list(key) + [str(child_key)], redacted=redacted
                )
                touched = touched or child_touched
                result[child_key] = resolved
            return (result if touched else value), touched

        if isinstance(value, (list, tuple)):
            touched = False
            result = []
            for index, child_value in enumerate(value):
                resolved, child_touched = self.resolve(
                    child_value, list(key) + [str(index)], redacted=redacted
                )
                touched = touched or child_touched
                result.append(resolved)
            return (result if touched else value), touched

        return value, False

    # ~~ validating

    def iter_references(self, *configs):
        """Yields ``(path, reference)`` for every reference below the configs."""

        def walk(value, path):
            if isinstance(value, str):
                for _, reference in split_reference(
                    value, implicit=self._implicit_references
                ):
                    if reference is not None:
                        yield list(path), reference
            elif isinstance(value, dict):
                for child_key, child_value in value.items():
                    if child_key == "__overlay__":
                        continue
                    yield from walk(child_value, list(path) + [str(child_key)])
            elif isinstance(value, (list, tuple)):
                for index, child_value in enumerate(value):
                    yield from walk(child_value, list(path) + [str(index)])

        for config in configs:
            yield from walk(config, [])

    def validate(self, *configs):
        """Raises :class:`UnresolvedReferences` if a reference does not resolve."""
        problems = []
        seen = set()
        for path, reference in self.iter_references(*configs):
            try:
                self.lookup(reference, _format_key(path))
            except SecretError as exc:
                if str(exc) in seen:
                    continue
                seen.add(str(exc))
                problems.append(exc)

        if problems:
            raise UnresolvedReferences(problems, self._path)
