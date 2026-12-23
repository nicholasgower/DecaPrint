import subprocess
import sys


def test_plugin_can_be_the_first_to_import_the_printer_module():
    # with the plugin manager and backup plugins disabled this one is imported first,
    # and a circular import used to keep the server from starting
    result = subprocess.run(
        [sys.executable, "-c", "import octoprint.plugins.benchmarker"],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
