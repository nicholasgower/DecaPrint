from __future__ import annotations

import pytest
import workloads


@pytest.fixture(scope="session")
def generated_gcode(tmp_path_factory):
    path = tmp_path_factory.mktemp("gcode") / "performance.gcode"
    return workloads.write_gcode(path)
