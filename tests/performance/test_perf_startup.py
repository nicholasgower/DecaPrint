from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from policy import STARTUP_ROUNDS

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.performance,
    pytest.mark.skipif(
        os.environ.get("GITHUB_EVENT_NAME") == "pull_request",
        reason="startup timing is nightly only",
    ),
]

_CHILD = r"""
import json
import sys
import time
from pathlib import Path

basedir = Path(sys.argv[1])
basedir.mkdir(parents=True, exist_ok=True)
(basedir / "config.yaml").write_text(
    "server:\n"
    "  firstRun: false\n"
    "  ignoreIncompleteStartup: true\n"
    "  onlineCheck:\n"
    "    enabled: false\n"
    "  pluginBlocklist:\n"
    "    enabled: false\n",
    encoding="utf-8",
)

t0 = time.perf_counter()
import octoprint
import octoprint.server
import_s = time.perf_counter() - t0

t1 = time.perf_counter()
(
    settings,
    _logger,
    _safe_mode,
    event_manager,
    connectivity_checker,
    plugin_manager,
    environment_detector,
) = octoprint.init_platform(
    str(basedir),
    None,
    use_logging_file=False,
    ignore_blocklist=True,
    disable_color=True,
)
platform_s = time.perf_counter() - t1

t2 = time.perf_counter()
octoprint.server.Server(
    settings=settings,
    plugin_manager=plugin_manager,
    event_manager=event_manager,
    connectivity_checker=connectivity_checker,
    environment_detector=environment_detector,
    host="127.0.0.1",
    port=0,
    allow_root=True,
)
server_s = time.perf_counter() - t2

print(
    "PERF_RESULT "
    + json.dumps(
        {
            "import": import_s,
            "platform": platform_s,
            "server": server_s,
            "total": import_s + platform_s + server_s,
        }
    )
)
"""


def _run(basedir: Path) -> dict[str, float]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(REPO_ROOT / "src"), env.get("PYTHONPATH")])
    )

    completed = subprocess.run(
        [sys.executable, "-c", _CHILD, str(basedir)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )

    for line in completed.stdout.splitlines():
        if line.startswith("PERF_RESULT "):
            return json.loads(line.removeprefix("PERF_RESULT "))

    raise AssertionError(completed.stdout + completed.stderr)


def test_startup(benchmark, tmp_path_factory):
    basedir = tmp_path_factory.mktemp("startup-basedir")
    assert _run(basedir)["total"] > 0
    benchmark.pedantic(lambda: _run(basedir), rounds=STARTUP_ROUNDS, iterations=1)
