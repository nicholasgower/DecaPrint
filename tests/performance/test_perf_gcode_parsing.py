from __future__ import annotations

import pytest

from octoprint.util.gcodeInterpreter import getCodeFloat, getCodeInt

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


@pytest.mark.parametrize(
    ("parser", "line", "code"),
    [
        (getCodeFloat, "G1 X123.456 Y78.9 Z0.2 E1.234 F1800", "X"),
        (getCodeInt, "M218 T3 X1", "T"),
    ],
)
def test_parse_move_command(benchmark, parser, line, code):
    assert parser(line, code) is not None
    benchmark(parser, line, code)
