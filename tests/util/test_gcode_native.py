__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import logging
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from octoprint.util import _native
from octoprint.util.gcodeInterpreter import (
    MAX_EXTRUSION_DELTA,
    AnalysisAborted,
    GcodeInterpreter,
)

FIXTURES = Path(__file__).parents[1] / "_fixtures" / "gcode"
BP_CASE = Path(__file__).parents[1] / "filemanager" / "_files" / "bp_case.gcode"
SOURCE = Path(__file__).parents[2] / "src" / "octoprint"

requires_native = pytest.mark.skipif(
    not _native.available(), reason="native G-code backend is not installed"
)


def _close(actual, expected, path="result"):
    """Compares two results, allowing libm-level differences on arcs."""
    if isinstance(expected, dict):
        assert set(actual) == set(expected), f"{path}: keys differ"
        for key in expected:
            _close(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, (list, tuple)):
        assert len(actual) == len(expected), f"{path}: length differs"
        for index, (actual_item, expected_item) in enumerate(zip(actual, expected)):
            _close(actual_item, expected_item, f"{path}[{index}]")
    elif isinstance(expected, float):
        assert actual == pytest.approx(expected, rel=1e-9, abs=1e-9), (
            f"{path}: {actual!r} != {expected!r}"
        )
    else:
        assert actual == expected, f"{path}: {actual!r} != {expected!r}"


def _load(path, backend, monkeypatch, incl_layers=False, **kwargs):
    monkeypatch.setenv(_native.BACKEND_ENV, backend)
    interpreter = GcodeInterpreter(incl_layers=incl_layers)
    interpreter.load(str(path), **kwargs)
    return interpreter


def _python(path, monkeypatch, incl_layers=False, **kwargs):
    """The reference result, with the Python interpreter forced."""
    monkeypatch.setenv(_native.BACKEND_ENV, "python")
    interpreter = GcodeInterpreter(incl_layers=incl_layers)
    interpreter.load(str(path), **kwargs)
    return interpreter


@pytest.mark.parametrize(
    "fixture",
    [
        "simple_cube.gcode",
        "relative_arcs.gcode",
        "comments_and_metadata.gcode",
        "peak_feedrate.gcode",
        "volumetric_extrusion.gcode",
    ],
)
@requires_native
def test_fixture_results_match_the_python_interpreter(fixture, monkeypatch):
    path = FIXTURES / fixture
    _close(
        _load(path, "native", monkeypatch).get_result(),
        _python(path, monkeypatch).get_result(),
    )


@requires_native
def test_large_file_results_match_the_python_interpreter(monkeypatch):
    _close(
        _load(BP_CASE, "native", monkeypatch).get_result(),
        _python(BP_CASE, monkeypatch).get_result(),
    )


@pytest.mark.parametrize(
    "fixture",
    [
        "simple_cube.gcode",
        "relative_arcs.gcode",
        "comments_and_metadata.gcode",
        "peak_feedrate.gcode",
        "volumetric_extrusion.gcode",
    ],
)
@requires_native
def test_layered_results_match_the_python_interpreter(fixture, monkeypatch):
    path = FIXTURES / fixture
    _close(
        _load(path, "native", monkeypatch, incl_layers=True).get_result(),
        _python(path, monkeypatch, incl_layers=True).get_result(),
    )


@requires_native
def test_layered_large_file_results_match_the_python_interpreter(monkeypatch):
    _close(
        _load(BP_CASE, "native", monkeypatch, incl_layers=True).get_result(),
        _python(BP_CASE, monkeypatch, incl_layers=True).get_result(),
    )


@requires_native
def test_volumetric_extrusion_matches_the_python_interpreter(monkeypatch):
    """The fixture's numbers, so a shared mistake cannot make both agree."""
    path = FIXTURES / "volumetric_extrusion.gcode"

    native = _load(path, "native", monkeypatch).get_result()
    python = _python(path, monkeypatch).get_result()
    _close(native, python)

    # 2 + 3 + 3 mm³ at 1.75 mm and 2 mm³ at 3 mm, plus 2 mm of linear filament.
    area_175 = math.pi * (1.75 / 2) ** 2
    area_3 = math.pi * (3.0 / 2) ** 2
    assert python["extrusion_length"][0] == pytest.approx(
        8.0 / area_175 + 2.0 / area_3 + 2.0
    )
    assert python["extrusion_volume"][0] == pytest.approx((10.0 + 2.0 * area_175) / 1000)


@requires_native
def test_absolute_volumetric_e_clamp_matches_the_python_interpreter(
    monkeypatch, tmp_path
):
    path = tmp_path / "absolute_e_clamp.gcode"
    path.write_text(
        "G90\nM82\nM200 D1.75\nG1 E2000000\nG1 E2000000\nG1 E2000005\n",
        encoding="utf-8",
        newline="\n",
    )

    native = _load(path, "native", monkeypatch).get_result()
    python = _python(path, monkeypatch).get_result()
    _close(native, python)

    area_175 = math.pi * (1.75 / 2) ** 2
    expected_volume = MAX_EXTRUSION_DELTA + 5.0
    assert python["extrusion_length"][0] == pytest.approx(expected_volume / area_175)
    assert python["extrusion_volume"][0] == pytest.approx(expected_volume / 1000)


@requires_native
def test_extreme_linear_e_clamp_matches_the_python_interpreter(monkeypatch, tmp_path):
    path = tmp_path / "linear_e_clamp.gcode"
    path.write_text(
        "; filament_diameter = 1.75\nG90\nM82\nG1 E2000000\nG1 E2000000\nG1 E2000005\n",
        encoding="utf-8",
        newline="\n",
    )

    native = _load(path, "native", monkeypatch).get_result()
    python = _python(path, monkeypatch).get_result()
    _close(native, python)

    area_175 = math.pi * (1.75 / 2) ** 2
    expected_length = MAX_EXTRUSION_DELTA + 5.0
    assert python["extrusion_length"][0] == pytest.approx(expected_length)
    assert python["extrusion_volume"][0] == pytest.approx(
        expected_length * area_175 / 1000
    )


SLICER_FIXTURES = sorted((FIXTURES / "slicers").glob("*.gcode"))


@pytest.mark.parametrize("path", SLICER_FIXTURES, ids=lambda path: path.name)
@requires_native
def test_real_slicer_output_matches_the_python_interpreter(path, monkeypatch):
    for incl_layers in (False, True):
        _close(
            _load(path, "native", monkeypatch, incl_layers=incl_layers).get_result(),
            _python(path, monkeypatch, incl_layers=incl_layers).get_result(),
        )


CORPUS = os.environ.get("OCTOPRINT_GCODE_CORPUS")


@pytest.mark.skipif(not CORPUS, reason="OCTOPRINT_GCODE_CORPUS is not set")
@requires_native
def test_external_corpus_matches_the_python_interpreter(monkeypatch):
    """Compare any local library of real slicer output, outside the repository."""
    paths = sorted(Path(CORPUS).glob("*.gcode"))
    assert paths, f"no G-code files in {CORPUS}"

    for path in paths:
        for incl_layers in (False, True):
            _close(
                _load(path, "native", monkeypatch, incl_layers=incl_layers).get_result(),
                _python(path, monkeypatch, incl_layers=incl_layers).get_result(),
                path=str(path),
            )


@pytest.mark.parametrize(
    "arguments",
    [
        {"speedx": 3000.0},
        {"speedy": 3000.0},
        {"speedz": 600.0},
        {"offsets": [(0.0, 0.0), (10.0, 20.0)], "max_extruders": 2},
        {"max_extruders": 2},
        {"g90_extruder": True},
        {"bed_z": 0.2},
    ],
)
@requires_native
def test_load_arguments_match_the_python_interpreter(arguments, monkeypatch):
    fixture = FIXTURES / "simple_cube.gcode"

    _close(
        _load(fixture, "native", monkeypatch, **arguments).get_result(),
        _python(fixture, monkeypatch, **arguments).get_result(),
    )


@requires_native
def test_a_throttle_is_honoured_by_the_native_backend(monkeypatch, tmp_path):
    """``octoprint analysis gcode --throttle`` keeps its pacing on the native path."""
    path = tmp_path / "throttle.gcode"
    path.write_text("G1 X1\nG1 Y1\n", encoding="utf-8", newline="\n")

    calls = []
    original = _native.analyze

    def spy(*args, **kwargs):
        calls.append(kwargs.get("throttle"))
        return original(*args, **kwargs)

    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    monkeypatch.setattr(_native, "analyze", spy)

    throttled = []
    interpreter = GcodeInterpreter()
    interpreter.load(
        str(path),
        throttle=lambda line, read_bytes: throttled.append((line, read_bytes)),
    )

    assert calls, "the native backend was not used"
    assert calls[0] is not None, "the throttle callback was not passed through"
    assert throttled == [(1, 6), (2, 12)]
    assert interpreter.get_result() == _python(path, monkeypatch).get_result()


@requires_native
def test_a_failing_throttle_surfaces_instead_of_becoming_a_result(monkeypatch):
    monkeypatch.setenv(_native.BACKEND_ENV, "native")

    def throttle(line, read_bytes):
        raise RuntimeError("throttle boom")

    interpreter = GcodeInterpreter()
    with pytest.raises(RuntimeError, match="throttle boom"):
        interpreter.load(str(FIXTURES / "simple_cube.gcode"), throttle=throttle)


@requires_native
def test_native_backend_is_what_runs(monkeypatch):
    calls = []
    original = _native.analyze

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(_native, "analyze", spy)
    _load(FIXTURES / "simple_cube.gcode", "native", monkeypatch)

    assert calls, "the native backend was not used"


@requires_native
def test_layered_runs_use_the_native_backend(monkeypatch):
    """Layered output carries time and file position from the native result."""
    calls = []
    original = _native.analyze

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    monkeypatch.setattr(_native, "analyze", spy)

    interpreter = GcodeInterpreter(incl_layers=True)
    interpreter.load(str(FIXTURES / "simple_cube.gcode"))

    assert calls, "layered output must use the native backend"
    assert interpreter.layers
    assert all("time" in layer and "filepos" in layer for layer in interpreter.layers)


@requires_native
def test_forcing_python_does_not_touch_the_extension(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("the native backend must not run")

    monkeypatch.setenv(_native.BACKEND_ENV, "python")
    monkeypatch.setattr(_native, "analyze", boom)

    interpreter = GcodeInterpreter(incl_layers=False)
    interpreter.load(str(FIXTURES / "simple_cube.gcode"))

    assert (
        interpreter.get_result()
        == _python(FIXTURES / "simple_cube.gcode", monkeypatch).get_result()
    )


@requires_native
def test_native_failure_falls_back_to_python(monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(_native, "analyze", boom)
    interpreter = _load(FIXTURES / "simple_cube.gcode", "native", monkeypatch)

    assert "falling back to Python" in caplog.text
    assert (
        interpreter.get_result()
        == _python(FIXTURES / "simple_cube.gcode", monkeypatch).get_result()
    )


@requires_native
def test_abort_is_honoured_by_the_native_backend(monkeypatch):
    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    interpreter = GcodeInterpreter()
    interpreter.abort(reenqueue=False)

    with pytest.raises(AnalysisAborted) as exc_info:
        interpreter.load(str(BP_CASE))

    assert exc_info.value.reenqueue is False


@requires_native
def test_abort_before_load_is_honoured_for_a_small_file(monkeypatch, tmp_path):
    """The first line is polled, not only every ``ABORT_POLL_INTERVAL`` lines."""
    path = tmp_path / "small.gcode"
    path.write_text("G1 X1\nG1 Y1\n", encoding="utf-8")

    calls = []
    original = _native.analyze

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    monkeypatch.setattr(_native, "analyze", spy)

    interpreter = GcodeInterpreter()
    interpreter.abort(reenqueue=False)

    with pytest.raises(AnalysisAborted):
        interpreter.load(str(path))

    assert calls, "the native backend was not used"


@requires_native
def test_progress_is_reported_by_the_native_backend(monkeypatch):
    seen = []
    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    interpreter = GcodeInterpreter(progress_callback=seen.append)
    interpreter.load(str(BP_CASE))

    assert seen, "the progress callback was never called"
    assert seen == sorted(seen)
    assert seen[-1] == 100.0
    assert all(0.0 <= value <= 100.0 for value in seen)


def test_api_versions_agree():
    if not _native.available():
        pytest.skip("native G-code backend is not installed")

    from octoprint.util import _gcode_blood

    assert _gcode_blood.API_VERSION == _native.API_VERSION


def test_a_stale_extension_version_falls_back_to_python(monkeypatch, caplog):
    class StaleExtension:
        API_VERSION = _native.API_VERSION - 1

    import octoprint.util as util_package

    monkeypatch.setitem(sys.modules, "octoprint.util._gcode_blood", StaleExtension())
    monkeypatch.delattr(util_package, "_gcode_blood", raising=False)
    monkeypatch.setattr(_native, "_backend", None)

    with caplog.at_level(logging.WARNING, logger="octoprint.util._native"):
        assert _native.available() is False

    assert f"speaks API {_native.API_VERSION - 1}" in caplog.text
    assert f"expected {_native.API_VERSION}" in caplog.text


def test_a_missing_library_falls_back_to_python(monkeypatch, tmp_path):
    from octoprint.util import _gcode_blood

    monkeypatch.setattr(_gcode_blood, "LIBRARY", str(tmp_path / "missing.so"))
    monkeypatch.setattr(_native, "_backend", None)

    assert _native.available() is False


def test_a_file_that_is_no_library_falls_back_to_python(monkeypatch, tmp_path):
    from octoprint.util import _gcode_blood

    library = tmp_path / "gcode_blood.so"
    library.write_bytes(b"not a library")
    monkeypatch.setattr(_gcode_blood, "LIBRARY", str(library))
    monkeypatch.setattr(_native, "_backend", None)

    assert _native.available() is False


def test_mode_reads_the_environment(monkeypatch):
    monkeypatch.setenv(_native.BACKEND_ENV, "python")
    assert _native.mode() == "python"

    monkeypatch.setenv(_native.BACKEND_ENV, "native")
    assert _native.mode() == "native"

    monkeypatch.setenv(_native.BACKEND_ENV, "nonsense")
    assert _native.mode() == "auto"

    monkeypatch.delenv(_native.BACKEND_ENV)
    assert _native.mode() == "auto"


def test_python_mode_disables_the_native_backend(monkeypatch):
    monkeypatch.setenv(_native.BACKEND_ENV, "python")
    assert _native.enabled() is False


def test_only_the_boundary_module_mentions_the_extension():
    offenders = [
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if path.name not in ("_native.py", "_gcode_blood.py")
        and "_gcode_blood" in path.read_text(encoding="utf-8")
    ]

    assert offenders == [], (
        "only octoprint/util/_native.py may reference the native extension, "
        f"found: {offenders}"
    )


def test_importing_the_interpreter_does_not_load_the_extension():
    code = (
        "import sys\n"
        "import octoprint.util.gcodeInterpreter\n"
        "assert 'octoprint.util._gcode_blood' not in sys.modules\n"
    )

    environment = dict(os.environ)

    subprocess.run([sys.executable, "-c", code], check=True, env=environment)
