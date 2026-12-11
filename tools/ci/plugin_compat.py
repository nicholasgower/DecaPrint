#!/usr/bin/env python3
"""Plugin compatibility harness for OctoPrint-org and popular third-party plugins.

Maintains a curated manifest (``plugin_compat_manifest.json`` next to this
file) of plugins that must keep working unmodified on DecaPrint:

- every plugin maintained by the OctoPrint GitHub organisation, and
- third-party plugins from the official repository
  (https://plugins.octoprint.org) with at least ``--instances-threshold``
  reporting instances per month.

A plugin only counts as *included* once it has passed a baseline boot probe
against the latest upstream OctoPrint release (``target=upstream``); the same
probe then runs against DecaPrint weekly in CI. A failure present on both is
a broken plugin and is excluded with a recorded reason; a failure only on
DecaPrint is a regression.

Usage::

    # regenerate the manifest from plugins.octoprint.org/plugins.json
    python tools/ci/plugin_compat.py generate

    # probe one plugin in the current environment (CI does this per matrix job)
    python tools/ci/plugin_compat.py probe --id bedlevelvisualizer

    # merge probe result(s) back into the manifest (baseline bookkeeping)
    python tools/ci/plugin_compat.py record result-bedlevelvisualizer.json

    # print the matrix of plugin ids for a workflow
    python tools/ci/plugin_compat.py matrix

Exits non-zero when a probe fails.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

MANIFEST_PATH = Path(__file__).with_name("plugin_compat_manifest.json")
PLUGINS_JSON_URL = "https://plugins.octoprint.org/plugins.json"
PYPI_OCTOPRINT_URL = "https://pypi.org/pypi/OctoPrint/json"
ORG_HOMEPAGE_PREFIX = "https://github.com/OctoPrint/OctoPrint-"
DEFAULT_INSTANCES_THRESHOLD = 2000
DEFAULT_PYTHON_VERSION = "3.11"
#: Hosts a plugin archive may be downloaded from. Archives are pinned to a
#: release tag on github.com; anything else is rejected before pip sees it.
ALLOWED_ARCHIVE_HOSTS = {"github.com", "codeload.github.com"}


# -- version specifiers ------------------------------------------------------


def parse_version(version: str) -> tuple[int, ...]:
    """Parse ``v1.3.9rc1``-style versions into a comparable tuple of ints."""
    parts = []
    for component in str(version).strip().lstrip("v").split("."):
        digits = ""
        for char in component:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def _pad(version: tuple[int, ...], length: int) -> tuple[int, ...]:
    return version + (0,) * (length - len(version))


def _compare(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    length = max(len(left), len(right))
    left, right = _pad(left, length), _pad(right, length)
    return (left > right) - (left < right)


_SPEC_RE = re.compile(r"^(>=|<=|~=|==|!=|>|<)?\s*(.+)$")


def parse_specifier(spec: str) -> list[tuple[str, tuple[int, ...], str]]:
    """Parse ``>=2.7,<4`` into ``[(op, version, raw), ...]`` clauses."""
    clauses = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        match = _SPEC_RE.match(part)
        if not match:
            continue
        op = match.group(1) or "=="
        raw = match.group(2).strip()
        clauses.append((op, parse_version(raw), raw))
    return clauses


def spec_allows(spec: str, version: str) -> bool:
    """Whether ``version`` satisfies every clause of a specifier string.

    An empty specifier allows everything (callers that need a declared range
    check for emptiness themselves).
    """
    target = parse_version(version)
    for op, wanted, raw in parse_specifier(spec):
        if op == "==" and raw.endswith(".*"):
            prefix = parse_version(raw[:-2])
            if _pad(target, len(prefix))[: len(prefix)] != prefix:
                return False
            continue
        cmp_ = _compare(target, wanted)
        if op == ">=" and cmp_ < 0:
            return False
        if op == "<=" and cmp_ > 0:
            return False
        if op == ">" and cmp_ <= 0:
            return False
        if op == "<" and cmp_ >= 0:
            return False
        if op == "==" and cmp_ != 0:
            return False
        if op == "!=" and cmp_ == 0:
            return False
        if op == "~=":
            if cmp_ < 0:
                return False
            # ~=<prefix> means >= and <next major prefix>: ~=1.4 -> <2, ~=1.4.0 -> <1.5
            bump = list(wanted[:-1]) if len(wanted) > 1 else [wanted[0]]
            if bump:
                bump[-1] += 1
                if _compare(target, tuple(bump)) >= 0:
                    return False
    return True


def _upper_bound_excludes(entries, latest: str) -> bool:
    """Whether every OctoPrint compatibility entry caps below ``latest``.

    ``plugins.json`` compatibility lists single minimum versions usually,
    but some entries carry an explicit range such as ``>=1.4.0,<1.4.1``.
    Only an entry whose upper bound is at or below the latest upstream
    release excludes the plugin, and only when *every* entry does.
    """
    if not entries:
        return False
    latest_tuple = parse_version(latest)
    for entry in entries:
        bounds = [v for op, v, _ in parse_specifier(str(entry)) if op == "<"]
        if not bounds or _compare(max(bounds), latest_tuple) > 0:
            return False
    return True


# -- manifest generation -----------------------------------------------------


def github_repo(url: str) -> str | None:
    """``owner/repo`` from a github.com URL, else None."""
    parsed = urlparse(url or "")
    if parsed.netloc != "github.com":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return None
    return f"{parts[0]}/{parts[1]}"


def pinned_install_url(record: dict) -> tuple[str, str | None]:
    """(install_url, pinned_ref) for a plugins.json record.

    Pins to the latest release tag when the record has one; falls back to
    the record's archive URL (a moving HEAD archive) and reports no ref.
    """
    archive_url = record.get("archive") or ""
    repo = github_repo(record.get("homepage") or "") or github_repo(archive_url)
    latest = ((record.get("github") or {}).get("latest_release") or {}).get("tag")
    if repo and latest:
        return f"https://github.com/{repo}/archive/refs/tags/{latest}.zip", latest
    return archive_url, None


def validate_install_url(url: str) -> None:
    """Only https github.com archive URLs may reach pip (see module docstring)."""
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or parsed.netloc not in ALLOWED_ARCHIVE_HOSTS:
        raise ValueError(
            f"plugin archive URL is not an allowed https github.com URL: {url!r}"
        )


def build_manifest(
    records: list[dict],
    *,
    latest_upstream: str,
    python_version: str = DEFAULT_PYTHON_VERSION,
    instances_threshold: int = DEFAULT_INSTANCES_THRESHOLD,
    generated_at: str | None = None,
) -> dict:
    """Select org + popular plugins from plugins.json records.

    Pure function of the records so the selection rules are unit-testable
    without network access.
    """
    org: list[dict] = []
    popular: list[dict] = []

    for record in records:
        homepage = record.get("homepage") or ""
        instances = (record.get("stats") or {}).get("instances_month") or 0
        is_org = homepage.startswith(ORG_HOMEPAGE_PREFIX)
        if is_org:
            tier = "org"
        elif not record.get("abandoned") and instances >= instances_threshold:
            tier = "popular"
        else:
            continue

        compatibility = record.get("compatibility") or {}
        python_compat = (compatibility.get("python") or "").strip()
        install_url, pinned_ref = pinned_install_url(record)

        entry = {
            "id": record.get("id"),
            "tier": tier,
            "homepage": homepage,
            "repository_archive_url": record.get("archive") or "",
            "install_url": install_url,
            "pinned_ref": pinned_ref,
            "instances_month": instances,
            "installs_month": (record.get("stats") or {}).get("install_events_month")
            or 0,
            "abandoned": bool(record.get("abandoned")),
            "python_compat_repository": python_compat,
            "octoprint_compat_repository": compatibility.get("octoprint") or [],
            "last_push": ((record.get("github") or {}).get("last_push") or "")[:10]
            or None,
            "status": "candidate",
            "reason": None,
            "baseline": {
                "upstream": {"status": "unverified"},
                "decaprint": {"status": "unverified"},
            },
            "config": {},
        }

        if entry["abandoned"]:
            entry["status"] = "excluded"
            entry["reason"] = "abandoned in the plugin repository"
        elif not python_compat or not spec_allows(python_compat, python_version):
            entry["status"] = "excluded"
            entry["reason"] = (
                f"pythoncompat {python_compat!r} excludes Python {python_version}"
            )
        elif _upper_bound_excludes(entry["octoprint_compat_repository"], latest_upstream):
            entry["status"] = "excluded"
            entry["reason"] = (
                f"octoprint compatibility {entry['octoprint_compat_repository']!r} "
                f"excludes {latest_upstream}"
            )
        elif not github_repo(install_url):
            entry["status"] = "excluded"
            entry["reason"] = "no github.com archive to pin and install from"

        (org if tier == "org" else popular).append(entry)

    org.sort(key=lambda entry: entry["id"] or "")
    popular.sort(key=lambda entry: entry["instances_month"], reverse=True)

    return {
        "format": 1,
        "generated_at": generated_at or date.today().isoformat(),
        "source_url": PLUGINS_JSON_URL,
        "latest_upstream_octoprint": latest_upstream,
        "criteria": {
            "tiers": ["org", "popular"],
            "org_homepage_prefix": ORG_HOMEPAGE_PREFIX,
            "popular_min_instances_month": instances_threshold,
            "python_version": python_version,
        },
        "plugins": org + popular,
    }


def merge_with_existing(new: dict, existing: dict | None) -> dict:
    """Carry baseline records and per-plugin config across a regeneration.

    Regeneration re-derives selection and pins from repository metadata, but
    the evidence (baseline results) and hand-written per-plugin config are
    ours and must survive. A plugin the metadata now excludes stays excluded
    with the new reason; a previously included plugin stays included; a
    plugin previously excluded for failing the upstream baseline becomes a
    candidate again so the quarterly refresh actually retries it.
    """
    if not existing:
        return new
    old_by_id = {entry.get("id"): entry for entry in existing.get("plugins", [])}
    for entry in new.get("plugins", []):
        old = old_by_id.get(entry.get("id"))
        if not old:
            continue
        if old.get("baseline"):
            entry["baseline"] = old["baseline"]
        if old.get("config"):
            entry["config"] = old["config"]
        if entry.get("status") == "excluded":
            continue
        if old.get("status") == "included":
            entry["status"] = "included"
            entry["reason"] = old.get("reason")
        elif old.get("status") == "excluded":
            entry["status"] = "candidate"
            entry["reason"] = None
    return new


def fetch_json(url: str):
    request = urllib.request.Request(
        url, headers={"User-Agent": "DecaPrint plugin-compat"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - fixed https URLs
        return json.loads(response.read().decode("utf-8"))


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(manifest: dict, path: Path = MANIFEST_PATH) -> None:
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def matrix_ids(manifest: dict, statuses=("candidate", "included")) -> list[str]:
    return [
        entry["id"]
        for entry in manifest.get("plugins", [])
        if entry.get("id") and entry.get("status") in statuses
    ]


def find_entry(manifest: dict, plugin_id: str) -> dict:
    for entry in manifest.get("plugins", []):
        if entry.get("id") == plugin_id:
            return entry
    raise SystemExit(f"plugin {plugin_id!r} is not in the manifest")


# -- probe: basedir configuration --------------------------------------------


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def default_basedir_config(plugin_id: str, extra: dict | None = None) -> dict:
    """Config for a throwaway basedir: no network chatter, virtual printer on.

    Mirrors the E2E fixture config (.github/ci/e2econfig/config.yaml):
    discovery's multicast fails in containers, and the update/tracking/
    health checks would log errors about a network that CI does not have.
    """
    config = {
        "accessControl": {"enabled": False},
        "api": {"key": "plugin-compat-probe"},
        "devel": {"enableCsrfProtection": False, "enableRateLimiter": False},
        "plugins": {
            "_disabled": ["discovery"],
            "health_check": {"disabled": ["octoprint_freshness", "python_eol"]},
            "softwareupdate": {"checks": {"octoprint": {"disabled": True}}},
            "tracking": {"enabled": False},
            "virtual_printer": {"enabled": True},
        },
        "server": {
            "firstRun": False,
            "onlineCheck": {"enabled": False},
            "pluginBlocklist": {"enabled": False},
            "secretKey": "plugin-compat-probe-secret",
            "seenWizards": {"corewizard": 3},
        },
    }
    if extra:
        config = _deep_merge(config, extra)
    # the probed plugin itself must never start out disabled
    disabled = config["plugins"].get("_disabled") or []
    config["plugins"]["_disabled"] = [key for key in disabled if key != plugin_id]
    return config


def write_basedir_config(
    basedir: Path, plugin_id: str, extra: dict | None = None
) -> Path:
    import yaml  # octoprint dependency; only needed once it is installed

    basedir.mkdir(parents=True, exist_ok=True)
    config_path = basedir / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(default_basedir_config(plugin_id, extra), sort_keys=False),
        encoding="utf-8",
    )
    return config_path


# -- probe: log scanning ------------------------------------------------------


def find_plugin_errors(
    log_text: str, plugin_id: str, module_name: str | None = None
) -> list[str]:
    """Lines that mean *this* plugin failed to load, as opposed to noise.

    OctoPrint isolates plugin failures (a load/enable/init error is logged
    by the plugin core and the server carries on), so a booted server is not
    proof. We fail on the core's failure messages for this plugin and on
    tracebacks passing through its module. Operational errors a plugin logs
    about its own runtime state (MQTT reporting that no broker is
    configured, say) are not compatibility failures: the plugin loaded and
    enabled, which is what this probe measures.
    """
    needles = [plugin_id] + ([module_name] if module_name else [])
    errors: list[str] = []
    lines = log_text.splitlines()
    for index, line in enumerate(lines):
        if f"error while enabling plugin {plugin_id}" in line:
            errors.append(line.strip())
        elif (
            (" ERROR " in line or " CRITICAL " in line)
            and "octoprint.plugin.core" in line
            and any(needle in line for needle in needles)
        ):
            errors.append(line.strip())
        elif "Traceback (most recent call last):" in line:
            # Only actual traceback frames count. Reading a fixed number of
            # following lines would also match ordinary log lines that happen
            # to follow an unrelated traceback and mention this plugin.
            frame_lines = []
            for frame in lines[index + 1 :]:
                stripped = frame.strip()
                if stripped.startswith('File "') or stripped.startswith("~"):
                    frame_lines.append(frame)
                elif frame_lines and stripped and not frame[:1].isspace():
                    frame_lines.append(frame)
                    break
            if any(needle in frame for frame in frame_lines for needle in needles):
                errors.append(line.strip())
    return errors


# -- probe: stages ------------------------------------------------------------


def _run_capture(command: list[str], log_path: Path, timeout: int) -> tuple[bool, str]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        log_path.write_text(f"timed out after {timeout}s: {' '.join(command)}\n")
        return False, f"timed out after {timeout}s"
    output = (completed.stdout or "") + (completed.stderr or "")
    log_path.write_text(output, encoding="utf-8", errors="replace")
    return completed.returncode == 0, output[-2000:]


def _detect_target() -> str:
    import octoprint

    return "decaprint" if getattr(octoprint, "__decaprint__", False) else "upstream"


def _octoprint_version() -> str:
    import octoprint

    return str(getattr(octoprint, "__version__", "unknown"))


def install_plugin(entry: dict, workdir: Path) -> tuple[bool, str]:
    """Install the pinned archive through OctoPrint's own install path.

    ``prepare_install`` adds ``--no-build-isolation`` for legacy
    ``octoprint_setuptools`` plugins, exactly like the Plugin Manager does;
    a bare ``pip install <url>`` would false-fail those.
    """
    from octoprint.util.plugins import prepare_install

    url = entry["install_url"]
    validate_install_url(url)
    with prepare_install(url) as prepared:
        command = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-input",
            *prepared.args,
            prepared.path,
        ]
        return _run_capture(command, workdir / "install.log", timeout=600)


def import_probe(basedir: Path, plugin_id: str, workdir: Path) -> tuple[dict, bool]:
    """Fresh-interpreter probe: plugin discovered, enabled, getters sane."""
    log_path = workdir / "import-probe.log"
    ok, _output = _run_capture(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "_import-probe",
            str(basedir),
            plugin_id,
        ],
        log_path,
        timeout=300,
    )
    result = {"ok": False, "enabled": False, "failures": ["probe subprocess failed"]}
    # Search the full log file, not the truncated tail _run_capture returns:
    # stdout and stderr are concatenated, so RESULT_JSON can sit anywhere.
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    for line in log_text.splitlines():
        if line.startswith("RESULT_JSON:"):
            result = json.loads(line[len("RESULT_JSON:") :])
            break
    else:
        if not ok:
            result["failures"] = [f"probe subprocess failed (see {log_path.name})"]
    return result, bool(ok and result.get("ok"))


class _StubComponent:
    """Stand-in for a server component the probe does not run.

    Any attribute access returns a no-op callable, so ``initialize()`` code
    that merely registers callbacks or queries state gets a benign answer.
    Attributes a plugin does arithmetic on (paths, counts) still need real
    values — see ``_ProbeSlicingManager``.
    """

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _ProbePrinter(_StubComponent):
    def register_callback(self, callback):
        return None


class _ProbeSlicingManager(_StubComponent):
    def __init__(self, basedir):
        self._profile_path = str(Path(basedir) / "slicing_profiles")


def _probe_components(basedir, plugin_manager) -> dict:
    """Server components for the import probe, mirroring ``Server``.

    ``Server._setup_plugin_manager`` injects these into every plugin
    implementation; a probe that passes ``{}`` instead makes plugins whose
    ``initialize()`` touches ``_printer``/``_slicing_manager``/
    ``_plugin_manager``/``_event_bus`` fail with ``AttributeError`` while
    working fine under a real server. The plugin manager and event bus are
    the real objects; the rest are stubs, because the boot stage already
    covers initialization under a real server — this stage only needs the
    target plugin initialized well enough to exercise its getters.
    """
    try:
        from octoprint.events import eventManager

        event_bus = eventManager()
    except Exception:  # noqa: BLE001 - a stub bus is enough for the getters
        event_bus = _StubComponent()
    return {
        "plugin_manager": plugin_manager,
        "event_bus": event_bus,
        "printer": _ProbePrinter(),
        "printer_profile_manager": _StubComponent(),
        "slicing_manager": _ProbeSlicingManager(basedir),
        "file_manager": _StubComponent(),
        "analysis_queue": _StubComponent(),
        "plugin_lifecycle_manager": _StubComponent(),
        "preemptive_cache": _StubComponent(),
        "connectivity_checker": _StubComponent(),
        "environment_detector": _StubComponent(),
        "system_commands": _StubComponent(),
        "json_encoder": _StubComponent(),
        "json_decoder": _StubComponent(),
    }


def _import_probe_main(basedir: str, plugin_id: str) -> int:
    """Body of the ``_import-probe`` subprocess; prints one RESULT_JSON line."""
    result: dict = {
        "ok": False,
        "enabled": False,
        "module": None,
        "version": None,
        "failures": [],
    }
    try:
        import octoprint
        import octoprint.plugin

        settings = octoprint.init_settings(basedir, None)
        plugin_manager = octoprint.init_pluginsystem(settings)
        # init_pluginsystem loads with initialize_implementations=False; the
        # server (and LegacyPluginTest) initialize explicitly afterwards,
        # which is what injects _identifier/_basefolder/_logger and calls
        # implementation.initialize(). Without it, plugins that rely on those
        # injections fail here while working fine under a real server.
        # Mirror Server._setup_plugin_manager's inject factories, with probe
        # components (see _probe_components), so SettingsPlugins receive
        # their _settings and initialize() finds the components a real
        # server would inject.
        from octoprint import (
            octoprint_plugin_inject_factory,
            settings_plugin_inject_factory,
        )

        plugin_manager.implementation_inject_factories = [
            octoprint_plugin_inject_factory(
                settings, _probe_components(basedir, plugin_manager)
            ),
            settings_plugin_inject_factory(settings),
        ]
        # Initialize only the probed plugin: the boot stage initializes
        # everything under a real server, and initializing every bundled
        # plugin against stub components here only adds noise.
        plugin = plugin_manager.enabled_plugins.get(plugin_id)
        if plugin is not None:
            plugin_manager.initialize_implementation_of_plugin(plugin_id, plugin)
        if plugin is not None and not plugin.enabled:
            result["failures"].append(
                f"plugin {plugin_id!r} was disabled during implementation initialization"
            )
            plugin = None
        if plugin is None:
            if not result["failures"]:
                where = (
                    "disabled"
                    if plugin_id in getattr(plugin_manager, "disabled_plugins", {})
                    else "not discovered"
                )
                result["failures"].append(
                    f"plugin {plugin_id!r} is {where} after init_pluginsystem"
                )
            print("RESULT_JSON:" + json.dumps(result))
            return 1

        result["enabled"] = True
        result["version"] = getattr(plugin, "version", None)
        implementation = plugin.implementation
        if implementation is None:
            result["failures"].append(f"plugin {plugin_id!r} has no implementation")
            print("RESULT_JSON:" + json.dumps(result))
            return 1
        result["module"] = implementation.__class__.__module__

        # Exercise the read-only mixin getters a server render would call,
        # the same surface LegacyPluginTest checks for its synthetic plugin.
        getters = [
            (octoprint.plugin.SettingsPlugin, "get_settings_defaults"),
            (octoprint.plugin.TemplatePlugin, "get_template_configs"),
            (octoprint.plugin.AssetPlugin, "get_assets"),
            (octoprint.plugin.BlueprintPlugin, "get_blueprint"),
            (octoprint.plugin.SimpleApiPlugin, "get_api_commands"),
            (octoprint.plugin.WizardPlugin, "is_wizard_required"),
        ]
        for mixin, method_name in getters:
            if implementation not in plugin_manager.get_implementations(mixin):
                continue
            try:
                getattr(implementation, method_name)()
            except Exception as exc:  # noqa: BLE001 - record, do not crash the probe
                result["failures"].append(f"{method_name} raised {exc!r}")
    except Exception as exc:  # noqa: BLE001 - report as a failed probe
        result["failures"].append(f"probe raised {exc!r}")
    result["ok"] = result["enabled"] and not result["failures"]
    print("RESULT_JSON:" + json.dumps(result))
    return 0 if result["ok"] else 1


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def boot_probe(
    basedir: Path, plugin_id: str, module_name: str | None, timeout: int
) -> dict:
    """Boot a real server (covers on_startup) and scan its logs for this plugin."""
    port = _free_port()
    server_log = basedir / "probe-server.log"
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    with server_log.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "octoprint",
                "-b",
                str(basedir),
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=env,
        )
        online = False
        deadline = time.monotonic() + timeout
        url = f"http://127.0.0.1:{port}/online.txt"
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - localhost probe
                    if response.status == 200:
                        online = True
                        break
            except Exception:  # noqa: BLE001 - not up yet
                time.sleep(1)
        exit_code = process.poll()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

    log_text = server_log.read_text(encoding="utf-8", errors="replace")
    logs_dir = basedir / "logs"
    if logs_dir.is_dir():
        for log_file in sorted(logs_dir.rglob("*.log")):
            log_text += "\n" + log_file.read_text(encoding="utf-8", errors="replace")

    errors = find_plugin_errors(log_text, plugin_id, module_name)
    return {
        "ok": bool(online and exit_code is None and not errors),
        "online": online,
        "process_exited_early": exit_code,
        "errors": errors[:20],
    }


def probe_plugin(
    entry: dict,
    *,
    basedir: Path | None = None,
    keep: bool = False,
    boot_timeout: int = 120,
) -> dict:
    plugin_id = entry["id"]
    owned_basedir = basedir is None
    basedir = basedir or Path(tempfile.mkdtemp(prefix=f"plugin-compat-{plugin_id}-"))
    basedir.mkdir(parents=True, exist_ok=True)
    result: dict = {
        "id": plugin_id,
        "tier": entry.get("tier"),
        "pinned_ref": entry.get("pinned_ref"),
        "target": None,
        "octoprint_version": None,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "date": datetime.now(timezone.utc).date().isoformat(),
        "basedir": str(basedir),
        "stages": {},
        "ok": False,
    }
    try:
        result["target"] = _detect_target()
        result["octoprint_version"] = _octoprint_version()
    except Exception as exc:  # noqa: BLE001 - no octoprint installed at all
        result["stages"]["environment"] = {"ok": False, "detail": repr(exc)}
        return result

    try:
        ok, detail = install_plugin(entry, basedir)
        result["stages"]["install"] = {
            "ok": ok,
            "detail": detail if not ok else entry["install_url"],
        }
        if not ok:
            return result

        write_basedir_config(basedir, plugin_id, entry.get("config") or None)

        import_result, import_ok = import_probe(basedir, plugin_id, basedir)
        result["stages"]["import_probe"] = import_result
        result["plugin_version"] = import_result.get("version")

        boot = boot_probe(basedir, plugin_id, import_result.get("module"), boot_timeout)
        result["stages"]["boot"] = boot

        result["ok"] = bool(ok and import_ok and boot["ok"])
        return result
    finally:
        if owned_basedir and not keep:
            import shutil

            shutil.rmtree(basedir, ignore_errors=True)
            result["basedir"] = None


# -- baseline recording and summary -------------------------------------------


def record_result(manifest: dict, result: dict) -> dict:
    """Merge one probe result into the manifest copy; returns the entry."""
    entry = find_entry(manifest, result["id"])
    target = result.get("target") or "decaprint"
    if target not in ("upstream", "decaprint"):
        raise ValueError(f"unknown probe target {target!r}")
    entry.setdefault("baseline", {}).setdefault(target, {})
    entry["baseline"][target] = {
        "status": "pass" if result.get("ok") else "fail",
        "date": result.get("date"),
        "octoprint_version": result.get("octoprint_version"),
        "plugin_version": result.get("plugin_version"),
        "pinned_ref": result.get("pinned_ref", entry.get("pinned_ref")),
    }
    if target == "upstream":
        if result.get("ok"):
            if entry.get("status") == "candidate":
                entry["status"] = "included"
                entry["reason"] = None
        else:
            stages = result.get("stages") or {}
            failing = next(
                (name for name, stage in stages.items() if not stage.get("ok")), "probe"
            )
            entry["status"] = "excluded"
            entry["reason"] = f"baseline upstream probe failed at stage {failing}"
    return entry


def _stage_mark(stages: dict, name: str) -> str:
    stage = stages.get(name)
    if stage is None:
        return "—"
    return "✅" if stage.get("ok") else "❌"


def summarize(results: list[dict]) -> str:
    lines = [
        "| Plugin | Target | Install | Import probe | Boot | Result |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for result in sorted(results, key=lambda item: item.get("id") or ""):
        stages = result.get("stages") or {}
        verdict = "✅ pass" if result.get("ok") else "❌ fail"
        lines.append(
            f"| {result.get('id')} | {result.get('target')} | {_stage_mark(stages, 'install')} "
            f"| {_stage_mark(stages, 'import_probe')} | {_stage_mark(stages, 'boot')} | {verdict} |"
        )
    return "\n".join(lines) + "\n"


# -- CLI -----------------------------------------------------------------------


def _cmd_generate(args) -> int:
    records = fetch_json(PLUGINS_JSON_URL)
    latest = args.upstream_version
    if not latest:
        latest = fetch_json(PYPI_OCTOPRINT_URL)["info"]["version"]
    manifest = build_manifest(
        records,
        latest_upstream=latest,
        python_version=args.python_version,
        instances_threshold=args.instances_threshold,
    )
    output_path = Path(args.output)
    if output_path.exists():
        manifest = merge_with_existing(manifest, load_manifest(output_path))
    write_manifest(manifest, output_path)
    counts: dict[str, int] = {}
    for entry in manifest["plugins"]:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    print(
        f"wrote {args.output}: {len(manifest['plugins'])} plugins "
        f"({counts.get('candidate', 0)} candidate, {counts.get('included', 0)} included, "
        f"{counts.get('excluded', 0)} excluded) against upstream {latest}"
    )
    return 0


def _cmd_matrix(args) -> int:
    manifest = load_manifest(Path(args.manifest))
    print(json.dumps(matrix_ids(manifest)))
    return 0


def _cmd_probe(args) -> int:
    manifest = load_manifest(Path(args.manifest))
    entry = find_entry(manifest, args.id)
    if entry.get("status") == "excluded":
        print(f"{args.id}: excluded ({entry.get('reason')}); refusing to probe")
        return 2
    basedir = Path(args.basedir) if args.basedir else None
    result = probe_plugin(
        entry, basedir=basedir, keep=args.keep, boot_timeout=args.boot_timeout
    )
    result_path = Path(args.result) if args.result else Path(f"result-{args.id}.json")
    result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    stages = result.get("stages") or {}
    detail = ""
    if not result["ok"]:
        failing = [name for name, stage in stages.items() if not stage.get("ok")]
        detail = f" failing stages: {', '.join(failing) or 'unknown'}"
    print(
        f"{args.id}: {'pass' if result['ok'] else 'FAIL'} "
        f"(target={result.get('target')}, octoprint={result.get('octoprint_version')}){detail} "
        f"-> {result_path}"
    )
    return 0 if result["ok"] else 1


def _cmd_record(args) -> int:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    for result_path in args.results:
        result = json.loads(Path(result_path).read_text(encoding="utf-8"))
        entry = record_result(manifest, result)
        print(
            f"{entry['id']}: baseline[{result.get('target')}]={result.get('ok') and 'pass' or 'fail'}"
            f" -> status={entry.get('status')}"
        )
    write_manifest(manifest, manifest_path)
    return 0


def _cmd_summary(args) -> int:
    results = []
    for result_path in args.results:
        path = Path(result_path)
        if path.is_dir():
            result_path = path
            candidates = sorted(result_path.rglob("result-*.json")) or sorted(
                result_path.rglob("*.json")
            )
            for candidate in candidates:
                try:
                    results.append(json.loads(candidate.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        else:
            results.append(json.loads(path.read_text(encoding="utf-8")))
    sys.stdout.write(summarize(results))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="regenerate the manifest from plugins.json")
    gen.add_argument("--output", default=str(MANIFEST_PATH))
    gen.add_argument("--upstream-version", default=None, help="default: latest on PyPI")
    gen.add_argument("--python-version", default=DEFAULT_PYTHON_VERSION)
    gen.add_argument(
        "--instances-threshold", type=int, default=DEFAULT_INSTANCES_THRESHOLD
    )
    gen.set_defaults(func=_cmd_generate)

    mat = sub.add_parser("matrix", help="print the JSON matrix of plugin ids to probe")
    mat.add_argument("--manifest", default=str(MANIFEST_PATH))
    mat.set_defaults(func=_cmd_matrix)

    probe = sub.add_parser("probe", help="install and boot-probe one manifest plugin")
    probe.add_argument("--id", required=True)
    probe.add_argument("--manifest", default=str(MANIFEST_PATH))
    probe.add_argument("--basedir", default=None)
    probe.add_argument("--result", default=None)
    probe.add_argument("--boot-timeout", type=int, default=120)
    probe.add_argument("--keep", action="store_true", help="keep the temporary basedir")
    probe.set_defaults(func=_cmd_probe)

    rec = sub.add_parser("record", help="merge probe result JSON files into the manifest")
    rec.add_argument("results", nargs="+")
    rec.add_argument("--manifest", default=str(MANIFEST_PATH))
    rec.set_defaults(func=_cmd_record)

    summ = sub.add_parser("summary", help="render probe results as a Markdown table")
    summ.add_argument(
        "results", nargs="+", help="result files or directories containing them"
    )
    summ.set_defaults(func=_cmd_summary)

    hidden = sub.add_parser("_import-probe")
    hidden.add_argument("basedir")
    hidden.add_argument("plugin_id")
    hidden.set_defaults(
        func=lambda args: _import_probe_main(args.basedir, args.plugin_id)
    )

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
