import sys

import pytest

from octoprint import server


@pytest.fixture(autouse=True)
def restore_interval():
    before = sys.getswitchinterval()
    yield
    sys.setswitchinterval(before)


@pytest.mark.parametrize(
    "current, expected",
    [
        pytest.param(0.005, server.THREAD_SWITCH_INTERVAL, id="python-default"),
        pytest.param(0.001, 0.001, id="already-shorter"),
    ],
)
def test_switch_interval_is_only_lowered(current, expected):
    sys.setswitchinterval(current)

    server._limit_thread_switch_interval()

    assert sys.getswitchinterval() == pytest.approx(expected)
