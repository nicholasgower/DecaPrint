from __future__ import annotations

import pytest

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]

GCODE = b"G28\nM104 S200\n"
ENDPOINTS = {
    "files": "/api/files",
    "settings": "/api/settings",
    "printer": "/api/printer",
}


@pytest.mark.parametrize("kind", ["files", "settings", "printer", "upload"])
def test_rest_api(benchmark, api_client, monkeypatch, kind):
    if kind == "upload":
        monkeypatch.setattr(
            api_client.application.file_manager._analysis_queue,
            "enqueue",
            lambda *args, **kwargs: False,
        )
        assert api_client.upload("bench.gcode", GCODE).status_code == 201
        benchmark(api_client.upload, "bench.gcode", GCODE)
        return

    if kind == "printer":
        printer = api_client.application.printer
        if not printer.is_operational():
            printer.connect(connector="fake", parameters={})

    path = ENDPOINTS[kind]
    assert api_client.get(path).status_code == 200
    benchmark(api_client.get, path)
