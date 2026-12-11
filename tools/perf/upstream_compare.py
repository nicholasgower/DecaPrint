"""Compare DecaPrint against upstream OctoPrint with one identical harness.

The point of the harness is that both sides run the *same* code. It only uses
APIs that exist in both trees, builds its own fixtures, and takes medians, so
the only variable between two runs is the implementation underneath.

Point ``PYTHONPATH`` at the source tree you want to measure and run one mode:

    # in-process workloads (settings, storage, G-code, serial, events, hooks)
    PYTHONPATH=<src> python tools/perf/upstream_compare.py inproc \
        --label decaprint --out inproc-decaprint.json

    # HTTP endpoints of a real server started from that tree
    PYTHONPATH=<src> python tools/perf/upstream_compare.py http \
        --label decaprint --src <src> --port 5221 --out http-decaprint.json

Measure the other tree with the same commands and a different label, then
compare the two JSON reports. See PERFORMANCE.md for the published comparison.

The native G-code backend is selected with ``OCTOPRINT_GCODE_BACKEND``
(``auto``, ``python`` or ``native``); it only exists in DecaPrint.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

#: Lines in the generated G-code fixture. A real 100 mm cube with a 0.2 mm
#: layer height is a few hundred thousand lines, so this is a mid-sized file.
GCODE_MOVES = 100_000

TEMPERATURE_LINES = (
    "ok T:210.04 /210.00 B:52.00 /52.00 @:85 B@:31",
    "T:210.1 /210.0 B:52.1 /52.0",
    "ok T0:210.04 /210.00 T1:205.00 /205.00 B:52.00 /52.00",
    " T:209.9 /210.0 B:51.9 /52.0",
) * 25

#: The endpoints the single page application fetches on a cold boot. Kept
#: identical for both implementations; a change here invalidates old reports.
BOOT = (
    "/",
    "/api/version",
    "/api/settings",
    "/api/files",
    "/api/connection",
    "/api/job",
    "/api/system/commands",
    "/api/languages",
    "/api/timelapse",
)

ENDPOINTS = (
    "/api/version",
    "/api/settings",
    "/api/files",
    "/api/files/local?recursive=true&force=true",
    "/api/files/local/folder00",
    "/api/files/local/folder00/part00.gcode",
    "/api/connection",
    "/api/job",
    "/api/system/commands",
    "/api/languages",
)

CONFIG = """\
server:
  firstRun: false
  onlineCheck:
    enabled: false
  pluginBlocklist:
    enabled: false
devel:
  enableCsrfProtection: false
  enableRateLimiter: false
plugins:
  announcements:
    enabled: false
  achievements:
    enabled: false
  softwareupdate:
    enabled: false
    checks:
      octoprint:
        enabled: false
"""


# --------------------------------------------------------------------------
# fixtures and timing


def write_gcode(path: Path) -> Path:
    """A deterministic file with 100k moves, arcs and layer changes."""
    lines = ["; generated performance fixture", "M82", "G90", "G28", "G92 E0"]
    extrusion = 0.0
    for index in range(GCODE_MOVES):
        x = (index % 200) * 0.4
        y = ((index // 200) % 200) * 0.4
        z = (index // 400) * 0.2
        extrusion += 0.02
        lines.append(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} E{extrusion:.5f} F1800")
        if index % 50 == 0:
            lines.append(
                f"G2 X{x + 0.5:.3f} Y{y + 0.5:.3f} I0.25 J0.25 "
                f"E{extrusion + 0.01:.5f} F1800"
            )
    lines.extend(["M104 S0", "M140 S0"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def create_storage_tree(base: Path, folders: int, files: int) -> Path:
    for folder_index in range(folders):
        folder = base / f"folder{folder_index:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        for file_index in range(files):
            (folder / f"part{file_index:02d}.gcode").write_text(
                "G1 X0 Y0\n", encoding="utf-8"
            )
    return base


def measure(fn, repeats: int, warmup: int = 2) -> dict:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return {
        "median": statistics.median(samples),
        "mean": statistics.mean(samples),
        "min": min(samples),
        "samples": len(samples),
    }


# --------------------------------------------------------------------------
# in-process workloads


def inproc() -> dict:
    import octoprint
    import octoprint.filemanager
    import octoprint.plugin
    from octoprint.events import EventManager, Events
    from octoprint.filemanager.storage.local import LocalFileStorage
    from octoprint.plugin import StartupPlugin
    from octoprint.plugin.core import PluginInfo, PluginManager
    from octoprint.plugins.serial_connector.serial_comm import parse_temperature_line
    from octoprint.settings import Settings
    from octoprint.util.gcodeInterpreter import GcodeInterpreter, getCodeFloat

    results = {}
    root = Path(tempfile.mkdtemp(prefix="perf-inproc-"))
    try:
        results["calibration_20k"] = measure(calibration, repeats=25)

        settings = Settings(basedir=str(root / "settings"))
        path = ["server", "port"]

        def settings_get():
            for _ in range(5_000):
                settings.get(path)

        results["settings_get_leaf"] = per_op(measure(settings_get, repeats=15), 5_000)

        base = create_storage_tree(root / "storage", folders=20, files=50)
        original_valid = octoprint.filemanager.valid_file_type
        original_type = octoprint.filemanager.get_file_type
        octoprint.filemanager.valid_file_type = lambda *args, **kwargs: True
        octoprint.filemanager.get_file_type = lambda name: ["machinecode", "gcode"]
        try:
            storage = LocalFileStorage(str(base), create=True)
            started = time.perf_counter()
            storage.list_storage_entries(recursive=True, force_refresh=True)
            cold = time.perf_counter() - started
            results["storage_list_1000_cold"] = {
                "median": cold,
                "mean": cold,
                "min": cold,
                "samples": 1,
            }
            results["storage_list_1000_warm"] = measure(
                lambda: storage.list_storage_entries(recursive=True, force_refresh=True),
                repeats=20,
                warmup=3,
            )
        finally:
            octoprint.filemanager.valid_file_type = original_valid
            octoprint.filemanager.get_file_type = original_type

        gcode = write_gcode(root / "performance.gcode")
        gcode_path = str(gcode)

        def analyze():
            interpreter = GcodeInterpreter(incl_layers=True)
            interpreter.load(gcode_path)
            return interpreter.get_result()

        results["gcode_analyze_100k"] = measure(analyze, repeats=5, warmup=1)

        line = "G1 X123.456 Y78.9 Z0.2 E1.234 F1800"

        def parse_float():
            for _ in range(200_000):
                getCodeFloat(line, "X")

        results["gcode_parse_float"] = per_op(measure(parse_float, repeats=10), 200_000)

        def parse_serial():
            current = 0
            for _ in range(100):
                for entry in TEMPERATURE_LINES:
                    current, _ = parse_temperature_line(entry, current)
            return current

        results["serial_parse_10k"] = measure(parse_serial, repeats=15)

        results["events_dispatch_32"] = events_workload(
            EventManager, Events, octoprint.plugin
        )
        results["plugin_hooks_16"] = hooks_workload(
            StartupPlugin, PluginInfo, PluginManager, octoprint.plugin
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    return {
        "implementation": octoprint.__file__,
        "version": octoprint.__version__,
        "backend": backend_mode(),
        "python": sys.version.split()[0],
        "results": results,
    }


def calibration() -> int:
    total = 0
    for index in range(20_000):
        total += index * index % 7
    return total


def per_op(result: dict, operations: int) -> dict:
    scaled = {key: result[key] / operations for key in ("median", "mean", "min")}
    scaled["samples"] = result["samples"]
    return scaled


def events_workload(EventManager, Events, plugin_module) -> dict:
    import threading

    original = plugin_module.call_plugin
    plugin_module.call_plugin = lambda *args, **kwargs: None
    try:
        manager = EventManager()
        manager.fire(Events.STARTUP)

        done = threading.Event()
        remaining = [32]

        def make_listener():
            # One distinct callable per subscriber: the manager de-duplicates
            # equal callbacks, and 32 copies of one function collapse to one.
            def listener(event, payload):
                remaining[0] -= 1
                if remaining[0] == 0:
                    done.set()

            return listener

        for _ in range(32):
            manager.subscribe("bench", make_listener())

        def dispatch():
            remaining[0] = 32
            done.clear()
            manager.fire("bench", {"value": 1})
            if not done.wait(5):
                raise RuntimeError("event dispatch timed out")

        try:
            return measure(dispatch, repeats=50, warmup=3)
        finally:
            manager.fire(Events.SHUTDOWN)
            manager.join(2)
    finally:
        plugin_module.call_plugin = original


def hooks_workload(StartupPlugin, PluginInfo, PluginManager, plugin_module) -> dict:
    from types import SimpleNamespace

    class Implementation(StartupPlugin):
        def on_startup(self, host, port):
            pass

    manager = PluginManager([], [plugin_module.OctoPrintPlugin], [])
    for index in range(16):
        name = f"perf{index:02d}"
        implementation = Implementation()
        implementation._identifier = name
        info = PluginInfo(
            name, None, SimpleNamespace(__plugin_implementation__=implementation)
        )
        manager.enabled_plugins[name] = info
        manager._activate_plugin(name, info)

    original = plugin_module.plugin_manager
    plugin_module.plugin_manager = lambda: manager
    try:

        def dispatch():
            plugin_module.call_plugin(
                StartupPlugin,
                "on_startup",
                args=("127.0.0.1", 5000),
                sorting_context="StartupPlugin.on_startup",
            )

        return measure(dispatch, repeats=200, warmup=5)
    finally:
        plugin_module.plugin_manager = original


def backend_mode() -> str:
    try:
        from octoprint.util import _native

        return f"{_native.mode()}/available={_native.available()}"
    except ImportError:
        return "python (no native backend)"


# --------------------------------------------------------------------------
# HTTP workloads


def http(label: str, src: str, port: int) -> dict:
    import requests

    base = f"http://127.0.0.1:{port}"
    password = secrets.token_urlsafe(16)
    root = Path(tempfile.mkdtemp(prefix=f"perf-http-{label}-"))
    basedir = root / "basedir"
    basedir.mkdir(parents=True)
    (basedir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    create_storage_tree(basedir / "uploads", folders=8, files=50)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [src] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    # Keep startup free of external fetches (announcements, notices, updates)
    # so the readiness time measures the server, not the network. No_proxy
    # keeps the local requests direct.
    env["HTTP_PROXY"] = env["HTTPS_PROXY"] = "http://127.0.0.1:9"
    env["NO_PROXY"] = "127.0.0.1,localhost"

    created = subprocess.run(
        [
            sys.executable,
            "-m",
            "octoprint",
            "--basedir",
            str(basedir),
            "user",
            "add",
            "admin",
            "--admin",
            "--password",
            password,
        ],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if created.returncode != 0:
        raise RuntimeError(
            "could not create the benchmark user:\n" + created.stdout + created.stderr
        )

    log_path = root / "server.log"
    log_file = open(log_path, "w", encoding="utf-8", errors="replace")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "octoprint",
            "serve",
            "--basedir",
            str(basedir),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(root),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )

    session = requests.Session()
    result = {"label": label, "src": src, "port": port}
    try:
        started = time.perf_counter()
        logged_in = False
        while True:
            if process.poll() is not None:
                raise RuntimeError(
                    "server exited:\n" + log_path.read_text(errors="replace")
                )
            try:
                if session.get(base + "/api/version", timeout=2).status_code < 500:
                    if not logged_in:
                        login = session.post(
                            base + "/api/login",
                            json={"user": "admin", "pass": password},
                            timeout=10,
                        )
                        logged_in = login.status_code == 200
                    if logged_in:
                        probe = session.get(base + "/api/settings", timeout=10)
                        if probe.status_code == 200:
                            break
            except requests.RequestException:
                pass
            if time.perf_counter() - started > 180:
                raise RuntimeError("server did not become ready in 180s")
            time.sleep(0.1)
        result["startup_ready_s"] = time.perf_counter() - started

        result["implementation"] = _server_version(session, base)

        endpoints = {}
        for endpoint in ENDPOINTS:
            response = session.get(base + endpoint, timeout=30)
            if response.status_code != 200:
                endpoints[endpoint] = {"error": response.status_code}
                continue
            for _ in range(5):
                session.get(base + endpoint, timeout=30)
            samples = []
            for _ in range(40):
                start = time.perf_counter()
                session.get(base + endpoint, timeout=30)
                samples.append(time.perf_counter() - start)
            entry = {
                "median": statistics.median(samples),
                "mean": statistics.mean(samples),
                "min": min(samples),
                "samples": len(samples),
            }
            count = _entry_count(response)
            if count is not None:
                entry["count"] = count
            endpoints[endpoint] = entry
        result["endpoints"] = endpoints

        for _ in range(3):
            _boot_round(session, base)
        boot = []
        for _ in range(20):
            start = time.perf_counter()
            _boot_round(session, base)
            boot.append(time.perf_counter() - start)
        result["boot_bundle"] = {
            "median": statistics.median(boot),
            "mean": statistics.mean(boot),
            "min": min(boot),
            "samples": len(boot),
        }
    finally:
        session.close()
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
        log_file.close()
        shutil.rmtree(root, ignore_errors=True)
    return result


def _server_version(session, base: str) -> dict:
    import requests

    try:
        return session.get(base + "/api/version", timeout=10).json()
    except (requests.RequestException, ValueError):
        return {}


def _boot_round(session, base: str) -> None:
    for path in BOOT:
        session.get(base + path, timeout=30)


def _entry_count(response) -> int | None:
    """The number of entries a listing returned, to prove both sides agree."""
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    for key in ("files", "children"):
        if isinstance(payload.get(key), list):
            return len(payload[key])
    return None


# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["inproc", "http"])
    parser.add_argument("--label", required=True)
    parser.add_argument("--src", default=None, help="source tree to serve (http mode)")
    parser.add_argument("--port", type=int, default=5221)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    try:
        if args.mode == "inproc":
            payload = inproc()
        else:
            if not args.src:
                parser.error("http mode needs --src")
            payload = http(args.label, args.src, args.port)
        payload["label"] = args.label
        payload["mode"] = args.mode
    except Exception:
        traceback.print_exc()
        return 1

    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
