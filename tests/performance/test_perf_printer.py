from __future__ import annotations

import pytest
from _fakes.printer import build_printer
from policy import FIXED_ROUNDS

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]

COMMANDS = 100


@pytest.fixture
def printer(monkeypatch):
    instance = build_printer(monkeypatch)
    yield instance
    instance._connection = None


def test_commands_dispatch(benchmark, printer):
    connection = printer.current_connection
    assert connection is not None

    batch = tuple(f"M117 perf {index}" for index in range(COMMANDS))

    def dispatch():
        for command in batch:
            printer.commands(command)
        assert len(connection.calls_named("commands")) == COMMANDS
        connection.clear_calls()

    benchmark.pedantic(dispatch, rounds=FIXED_ROUNDS, iterations=1)
