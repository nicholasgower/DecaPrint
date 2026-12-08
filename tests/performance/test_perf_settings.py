from __future__ import annotations

import pytest

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_get_nested_setting(benchmark, settings_manager):
    assert settings_manager.get(["server", "port"]) is not None
    benchmark(settings_manager.get, ["server", "port"])
