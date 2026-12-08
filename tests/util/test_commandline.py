__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under the terms of the AGPLv3 License"

import sys

import pytest

import octoprint.util.commandline
from octoprint.util.commandline import CommandlineCaller, CommandlineError


def script(code):
    return [sys.executable, "-c", code]


@pytest.mark.parametrize(
    "input, expected",
    [
        (
            "Some text with some \x1b[31mred words\x1b[39m in it",
            "Some text with some red words in it",
        ),
        (
            "We \x1b[?25lhide the cursor here and then \x1b[?25hshow it again here",
            "We hide the cursor here and then show it again here",
        ),
        (
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 6.5/6.5 MB 1.1 MB/s eta 0:00:00",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 6.5/6.5 MB 1.1 MB/s eta 0:00:00",
        ),
        ("\x1b]0;window title\x07text", "text"),
        ("\x1b[1m\x1b[31mbold red\x1b[0m", "bold red"),
    ],
)
def test_clean_ansi(input, expected):
    actual = octoprint.util.commandline.clean_ansi(input)
    assert expected == actual


def test_clean_ansi_requires_str():
    with pytest.raises(AssertionError):
        octoprint.util.commandline.clean_ansi(b"\x1b[31mred\x1b[0m")


def test_call_returns_output_and_returncode():
    caller = CommandlineCaller()

    returncode, stdout, stderr = caller.call(
        script("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)")
    )

    assert returncode == 3
    assert [line.strip() for line in stdout] == ["out"]
    assert [line.strip() for line in stderr] == ["err"]


def test_checked_call_raises_with_output():
    caller = CommandlineCaller()

    with pytest.raises(CommandlineError) as exc_info:
        caller.checked_call(script("import sys; print('out'); sys.exit(4)"))

    error = exc_info.value
    assert error.returncode == 4
    assert [line.strip() for line in error.stdout] == ["out"]


def test_checked_call_returns_on_success():
    caller = CommandlineCaller()

    assert caller.checked_call(script("print('ok')"))[0] == 0


def test_callbacks_receive_command_and_output():
    caller = CommandlineCaller()
    calls = []
    stdout = []
    stderr = []
    caller.on_log_call = lambda *lines: calls.append(lines)
    caller.on_log_stdout = lambda *lines: stdout.extend(lines)
    caller.on_log_stderr = lambda *lines: stderr.extend(lines)

    caller.call(
        script("import sys; print('out'); print('err', file=sys.stderr)"),
    )

    assert calls and calls[0][0].startswith(sys.executable)
    assert any("out" in line for line in stdout)
    assert any("err" in line for line in stderr)


def test_logged_false_suppresses_callbacks():
    caller = CommandlineCaller()
    calls = []
    caller.on_log_call = lambda *lines: calls.append(lines)

    caller.call(script("print('silent')"), logged=False)

    assert calls == []


def test_non_blocking_call_returns_none_for_missing_binary(caplog):
    caller = CommandlineCaller()

    result = caller.non_blocking_call(["definitely-not-a-real-binary-xyz"])

    assert result is None
    assert "Error while trying to run command" in caplog.text


def test_call_returns_none_for_missing_binary():
    caller = CommandlineCaller()

    assert caller.call(["definitely-not-a-real-binary-xyz"]) == (None, [], [])


def test_preprocess_lines_can_be_overridden():
    class StrippingCaller(CommandlineCaller):
        def _preprocess_lines(self, *lines):
            return [line.replace("PREFIX:", "") for line in lines]

    caller = StrippingCaller()

    returncode, stdout, _ = caller.call(script("print('PREFIX:hello')"))

    assert returncode == 0
    assert [line.strip() for line in stdout] == ["hello"]
