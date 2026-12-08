__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import base64
import logging
import math
import zlib
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from octoprint.util.gcodeInterpreter import (
    AnalysisAborted,
    GcodeInterpreter,
    MinMax3D,
    Vector3D,
    getCodeFloat,
    getCodeInt,
)

FIXTURES = Path(__file__).parents[1] / "_fixtures" / "gcode"


@pytest.mark.parametrize(
    ["content"],
    [
        ("M218 T0 X10 Y0",),
        ("M218 T9 X10 Y0",),
        ("T0",),
        ("T9",),
    ],
)
def test_extruder_within_range(content, caplog):
    with caplog.at_level(logging.DEBUG, logger="octoprint.util.gcodeInterpreter"):
        g = GcodeInterpreter()
        g._load([content], max_extruders=10)
    assert "extruder range" not in caplog.text


@pytest.mark.parametrize(
    ["content"],
    [
        ("M218 T10 X10 Y0",),
        ("M218 T-1 X10 Y0",),
        ("T10",),
    ],
)
def test_extruder_out_of_range(content, caplog):
    with caplog.at_level(logging.DEBUG, logger="octoprint.util.gcodeInterpreter"):
        g = GcodeInterpreter()
        g._load([content], max_extruders=10)
    assert "extruder range" in caplog.text


# -- fixtures ---------------------------------------------------------------


def load_fixture(name, **kwargs):
    interpreter = GcodeInterpreter(incl_layers=True)
    interpreter.load(str(FIXTURES / name), **kwargs)
    return interpreter


def test_simple_cube_fixture_extrusion_and_extents():
    interpreter = load_fixture("simple_cube.gcode")
    result = interpreter.get_result()

    assert result["extrusion_length"] == [12.0]
    assert result["extrusion_volume"][0] == pytest.approx(
        12.0 * math.pi * (1.75 / 2) ** 2 / 1000
    )

    # bed_z defaults to 0.0, so the height spans from the bed to the last layer
    assert result["dimensions"] == {"width": 10.0, "depth": 10.0, "height": 0.6}
    assert result["printing_area"] == {
        "minX": 0.0,
        "minY": 0.0,
        "minZ": 0.0,
        "maxX": 10.0,
        "maxY": 10.0,
        "maxZ": 0.6,
    }
    assert result["travel_area"]["maxZ"] == 0.6
    assert result["total_time"] > 0


def test_simple_cube_fixture_layers_match_markers():
    markers = [
        line
        for line in (FIXTURES / "simple_cube.gcode").read_text().splitlines()
        if line.startswith(";LAYER:")
    ]
    interpreter = load_fixture("simple_cube.gcode")

    assert len(interpreter.layers) == len(markers) == 3
    assert [layer["z"] for layer in interpreter.layers] == [0.2, 0.4, 0.6]
    assert [layer["num"] for layer in interpreter.layers] == [1, 2, 3]
    for layer in interpreter.layers:
        assert layer["bounds"] == {
            "minX": 0.0,
            "maxX": 10.0,
            "minY": 0.0,
            "maxY": 10.0,
        }
        assert layer["commands"] > 0


def test_relative_arcs_fixture():
    interpreter = load_fixture("relative_arcs.gcode")
    result = interpreter.get_result()

    # 2mm for the counter clockwise half circle, 4mm for the clockwise one and
    # 1mm of absolute extrusion after G92 E0.
    assert result["extrusion_length"] == [7.0]
    assert result["printing_area"]["minX"] == -10.0
    assert result["printing_area"]["maxX"] == 10.0
    assert result["printing_area"]["maxY"] == 10.0
    assert result["travel_dimensions"] == {"width": 20.0, "depth": 10.0, "height": 0.0}
    assert len(interpreter.layers) == 1
    assert interpreter.layers[0]["z"] == 0.0


def test_comments_and_metadata_fixture():
    interpreter = load_fixture("comments_and_metadata.gcode")
    result = interpreter.get_result()

    assert result["extrusion_length"] == [3.0]
    assert result["extrusion_volume"][0] == pytest.approx(
        3.0 * math.pi * (1.75 / 2) ** 2 / 1000
    )
    assert result["printing_area"]["minX"] == 5.0
    assert result["printing_area"]["maxX"] == 15.0
    assert result["printing_area"]["maxZ"] == 0.3
    assert result["dimensions"] == {"width": 10.0, "depth": 10.0, "height": 0.3}
    # M73/M117 and the malformed lines must not count as moves
    assert result["travel_area"]["maxX"] == 15.0
    assert result["travel_area"]["maxY"] == 15.0


def test_malformed_lines_do_not_change_the_result():
    clean = GcodeInterpreter()
    clean._load(["G90", "M82", "G1 X5 Y5 Z0.3 F6000", "G1 X15 Y5 E1.5"])

    noisy = GcodeInterpreter()
    noisy._load(
        [
            "G90",
            "M82",
            "G1 X5 Y5 Z0.3 F6000",
            "G1 X15 Y5 E1.5",
            "G1 X",
            "G1 Y Z",
            "this is not gcode at all",
            "M117 Done",
            "M73 P50 R6",
        ]
    )

    assert noisy.get_result() == clean.get_result()


# -- moves, positioning, G92 ------------------------------------------------


def test_absolute_moves_keep_unset_axes():
    # G92 anchors the coordinate system away from the origin so that a reset to
    # 0 for an unset axis would be visible in the travel area.
    g = GcodeInterpreter()
    g._load(["G90", "G92 X50 Y50", "G1 X60 Y70 F6000", "G1 X0"])

    assert g.travel_area["minX"] == 0.0
    assert g.travel_area["maxX"] == 60.0
    # Y was never unset, so it stays at 70 for the last move.
    assert g.travel_area["minY"] == 50.0
    assert g.travel_area["maxY"] == 70.0


def test_relative_moves_add_to_the_current_position():
    g = GcodeInterpreter()
    g._load(["G91", "G92 X100 Y100", "G1 X10 Y-10 F6000"])

    assert g.travel_area["minX"] == 100.0
    assert g.travel_area["maxX"] == 110.0
    assert g.travel_area["minY"] == 90.0
    assert g.travel_area["maxY"] == 100.0


def test_g90_and_g91_switch_modes():
    g = GcodeInterpreter()
    g._load(
        [
            "G91",
            "G92 X100 Y100",
            "G1 X10 Y10",  # relative: now at 110/110
            "G90",
            "G1 X5 Y5",  # absolute: now at 5/5
            "G91",
            "G1 Z2",  # relative: now at z2
        ]
    )

    assert g.travel_area["minX"] == 5.0
    assert g.travel_area["maxX"] == 110.0
    assert g.travel_area["minY"] == 5.0
    assert g.travel_area["maxY"] == 110.0
    assert g.travel_area["maxZ"] == 2.0


def test_relative_z_only_move_does_not_reset_xy():
    g = GcodeInterpreter()
    g._load(["G90", "G1 X10 Y10 Z5 F6000", "G91", "G1 Z1"])

    assert g.travel_area["maxZ"] == 6.0
    assert g.travel_area["maxX"] == 10.0
    assert g.travel_area["maxY"] == 10.0


def test_g92_with_axes_only_changes_those_axes():
    g = GcodeInterpreter()
    g._load(["G90", "G92 X50 Y50", "G1 X60 Y70 F6000", "G92 X0", "G1 X5"])

    # After G92 X0 the head believes it is at X0 while Y is still 70.
    assert g.travel_area["minX"] == 0.0
    assert g.travel_area["minY"] == 50.0
    assert g.travel_area["maxY"] == 70.0


def test_g92_without_arguments_resets_position_and_extruder():
    g = GcodeInterpreter()
    g._load(["G90", "M82", "G1 X10 Y10 E5 F6000", "G92", "G1 X1 Y1 E1"])

    # Position was reset to the origin, so the second move stays in 0..1.
    assert g.travel_area["minX"] == 0.0
    assert g.travel_area["minY"] == 0.0
    # Extrusion totals accumulate across G92, only the E reference is reset.
    assert g.extrusionAmount == [6.0]


def test_g28_homes_all_axes():
    g = GcodeInterpreter()
    g._load(["G90", "G92 X50 Y50 Z50", "G1 X60 Y60 Z60 F6000", "G28", "G1 X70 Y70"])

    # The move after G28 starts at the home position.
    assert g.travel_area["minX"] == 0.0
    assert g.travel_area["minY"] == 0.0
    assert g.travel_area["minZ"] == 0.0
    assert g.travel_area["maxZ"] == 60.0


def test_g28_homes_selected_axes_only():
    g = GcodeInterpreter()
    g._load(
        [
            "G90",
            "G92 X50 Y50 Z50",
            "G1 X60 Y60 Z60 F6000",
            "G28 Z0",
            "G1 X55 Y55",
        ]
    )

    # Only Z was homed; X/Y keep their previous coordinates.
    assert g.travel_area["minX"] == 50.0
    assert g.travel_area["minY"] == 50.0
    assert g.travel_area["minZ"] == 0.0
    assert g.travel_area["maxZ"] == 60.0


@pytest.mark.xfail(
    reason="a bare axis flag such as 'G28 Z' has no numeric value, so getCode "
    "returns None and all axes are homed instead of only the given ones",
    strict=True,
)
def test_g28_homes_bare_axis_flag_only():
    g = GcodeInterpreter()
    g._load(["G90", "G92 X50 Y50 Z50", "G1 X60 Y60 Z60 F6000", "G28 Z", "G1 X55 Y55"])

    assert g.travel_area["minX"] == 50.0
    assert g.travel_area["minY"] == 50.0
    assert g.travel_area["minZ"] == 0.0


def test_g20_interprets_inches():
    g = GcodeInterpreter()
    g._load(["G20", "G1 X1 Y1 F60", "G21", "G1 X50"])

    assert g.travel_area["maxX"] == pytest.approx(50.0)
    assert g.travel_area["maxY"] == pytest.approx(25.4)


# -- extrusion accounting ---------------------------------------------------


def test_absolute_extrusion_uses_the_highest_value():
    g = GcodeInterpreter()
    g._load(["M82", "G1 X10 E5", "G1 X20 E8", "G1 X30 E6"])

    # E6 is a retraction, extrusionAmount keeps the maximum reached value.
    assert g.extrusionAmount == [8.0]


def test_relative_extrusion_accumulates():
    g = GcodeInterpreter()
    g._load(["M83", "G1 X10 E5", "G1 X20 E-2", "G1 X30 E3"])

    # 5 - 2 + 3 == 6, the retraction reduces the running total.
    assert g.extrusionAmount == [6.0]


def test_extrusion_is_tracked_per_tool():
    g = GcodeInterpreter()
    g._load(
        [
            "G90",
            "M82",
            "T0",
            "G1 X1 E2",
            "T1",
            "G1 X2 E3",
            "T0",
            "G1 X3 E4",
        ]
    )

    assert g.extrusionAmount == [4.0, 3.0]


def test_tool_change_applies_m218_offset():
    g = GcodeInterpreter()
    g._load(
        ["G90", "M218 T1 X10 Y0", "T1", "G1 X0 Y0 F6000"],
        offsets=[(0, 0), (0, 0)],
    )

    # The tool change moved the reference position to X10, the following
    # absolute move to X0 therefore travels back over that distance.
    assert g.travel_area["maxX"] == 10.0
    assert g.travel_area["minX"] == 0.0


def test_m605_duplication_copies_extrusion_to_all_tools():
    g = GcodeInterpreter()
    g._load(["T1", "T0", "M605 S2", "M83", "G1 X1 E2"])

    assert g.extrusionAmount == [2.0, 2.0]


def test_filament_diameter_slic3r():
    g = GcodeInterpreter()
    g._load(["; filament_diameter = 2.85", "M83", "G1 X1 E10"])

    assert g.extrusionVolume[0] == pytest.approx(10 * math.pi * (2.85 / 2) ** 2 / 1000)


def test_filament_diameter_bambu():
    g = GcodeInterpreter()
    g._load(["; filament_diameter: 1.75", "M83", "G1 X1 E10"])

    assert g.extrusionVolume[0] == pytest.approx(10 * math.pi * (1.75 / 2) ** 2 / 1000)


def test_filament_diameter_simplify3d():
    g = GcodeInterpreter()
    g._load(["; filamentDiameter,3.0", "M83", "G1 X1 E10"])

    assert g.extrusionVolume[0] == pytest.approx(10 * math.pi * 1.5**2 / 1000)


def test_filament_diameter_invalid_value_falls_back_to_zero():
    g = GcodeInterpreter()
    g._load(["; filament_diameter = nope", "M83", "G1 X1 E10"])

    assert g.extrusionVolume == [0.0]


@pytest.mark.xfail(
    reason="the Cura profile string is parsed into byte keys but looked up with "
    "str keys, so the filament diameter is never applied",
    strict=True,
)
def test_filament_diameter_from_cura_profile_string():
    profile = zlib.compress(b"filament_diameter=1.75\bother=value")
    comment = "; CURA_PROFILE_STRING:" + base64.b64encode(profile).decode("ascii")

    g = GcodeInterpreter()
    g._load([comment, "M83", "G1 X1 E10"])

    assert g.extrusionVolume[0] == pytest.approx(10 * math.pi * (1.75 / 2) ** 2 / 1000)


# -- arcs -------------------------------------------------------------------


def test_g3_semicircle_records_the_upper_half():
    g = GcodeInterpreter()
    g._load(["G90", "G1 X10 Y0 F3000", "G3 X-10 Y0 I-10 J0 E1 F1200"])

    assert g.travel_area["maxY"] == 10.0
    assert g.travel_area["minX"] == -10.0


@pytest.mark.xfail(
    reason="G2 arcs whose wrapped angle interval ends at 270 degrees are not "
    "included in the bounding box (see _intersectsAngle/_addArcMinMax)",
    strict=True,
)
def test_g2_semicircle_records_the_lower_half():
    g = GcodeInterpreter()
    g._load(["G90", "G1 X10 Y0 F3000", "G2 X-10 Y0 I-10 J0 E1 F1200"])

    assert g.travel_area["minY"] == -10.0


def test_arc_extrusion_is_counted():
    g = GcodeInterpreter()
    g._load(["G90", "M83", "G1 X10 Y0 F3000", "G3 X-10 Y0 I-10 J0 E2 F1200"])

    assert g.extrusionAmount == [2.0]


# -- dwell, firmware retract ------------------------------------------------


def test_dwell_adds_to_the_print_time():
    g = GcodeInterpreter()
    g._load(["G4 S60", "G4 P60000"])

    assert g.totalMoveTimeMinute == pytest.approx(2.0)


def test_firmware_retract_time_is_estimated():
    g = GcodeInterpreter()
    g._load(["M207 S5 F1500", "M208 S1 F1000", "G10", "G11"])

    # 5/1500 for the retract plus (5 + 1)/1000 for the recover.
    assert g.totalMoveTimeMinute == pytest.approx(0.0033333333 + 0.006)


@pytest.mark.parametrize(
    ["lines"],
    [
        (["G1 X10 F6000"],),
        (["G1 X10 F0"],),
        (["G1 X10 F-1"],),
    ],
)
def test_feedrate_handling_keeps_a_positive_time(lines):
    g = GcodeInterpreter()
    g._load(["G90", *lines])

    assert g.totalMoveTimeMinute >= 0


# -- progress ---------------------------------------------------------------


def test_progress_starts_below_one_and_ends_at_100():
    seen = []
    g = GcodeInterpreter(progress_callback=seen.append)
    g._load(["G1 X1 F3000"] * 2500)

    assert seen == pytest.approx([0.4, 0.8, 100.0])


@pytest.mark.xfail(
    reason="the final progress callback that reports 100% is not wrapped in the "
    "same exception guard as the periodic callbacks",
    strict=True,
)
def test_progress_callback_errors_do_not_abort_the_load():
    def callback(percentage):
        raise RuntimeError("boom")

    g = GcodeInterpreter(progress_callback=callback)
    g._load(["G1 X1 F3000"] * 2500)

    assert g.totalMoveTimeMinute > 0


def test_progress_is_100_after_loading_a_file():
    seen = []
    g = GcodeInterpreter(progress_callback=seen.append)
    g.load(str(FIXTURES / "simple_cube.gcode"))

    assert seen[-1] == 100.0


# -- layers -----------------------------------------------------------------


def test_layer_bounds_include_all_moves_of_the_layer():
    interpreter = load_fixture("simple_cube.gcode")

    for layer in interpreter.layers:
        assert layer["bounds"]["minX"] <= 0.0
        assert layer["bounds"]["maxX"] >= 10.0


@pytest.mark.xfail(
    reason="the move that creates a layer is not recorded in the layer bounds, "
    "so a single-move layer reports infinite bounds",
    strict=True,
)
def test_single_move_layer_has_finite_bounds():
    g = GcodeInterpreter(incl_layers=True)
    g._load(["G1 Z1 F3000", "M83", "G1 X5 Y5 E1"])

    bounds = g.layers[0]["bounds"]
    assert math.isfinite(bounds["minX"])
    assert bounds == {"minX": 5.0, "maxX": 5.0, "minY": 5.0, "maxY": 5.0}


def test_result_contains_layers_only_when_requested():
    with_layers = GcodeInterpreter(incl_layers=True)
    with_layers._load(["M83", "G1 X1 Y1 E1"])

    without_layers = GcodeInterpreter()
    without_layers._load(["M83", "G1 X1 Y1 E1"])

    assert "layers" in with_layers.get_result()
    assert "layers" not in without_layers.get_result()


# -- misc -------------------------------------------------------------------


def test_throttle_is_called_for_every_line():
    seen = []

    def throttle(line_number, read_bytes):
        seen.append((line_number, read_bytes))

    g = GcodeInterpreter()
    g._load(["G1 X1", "G1 Y1"], throttle=throttle)

    assert [line for line, _ in seen] == [1, 2]
    assert all(read_bytes > 0 for _, read_bytes in seen)


def test_abort_raises_analysis_aborted_with_reenqueue_flag():
    g = GcodeInterpreter()
    g.abort(reenqueue=False)

    with pytest.raises(AnalysisAborted) as exc_info:
        g._load(["G1 X1"])

    assert exc_info.value.reenqueue is False


def test_abort_from_throttle_stops_the_load():
    g = GcodeInterpreter()

    def throttle(line_number, read_bytes):
        if line_number == 2:
            g.abort(reenqueue=True)
            raise AnalysisAborted(reenqueue=True)

    with pytest.raises(AnalysisAborted) as exc_info:
        g._load(["G1 X1", "G1 Y1", "G1 Z1"], throttle=throttle)

    assert exc_info.value.reenqueue is True


def test_loading_a_missing_file_is_a_no_op(tmp_path):
    g = GcodeInterpreter()
    g.load(str(tmp_path / "missing.gcode"))

    assert g.filename is None
    assert g.extrusionAmount == [0]


def test_loading_a_file_sets_the_filename():
    g = GcodeInterpreter()
    g.load(str(FIXTURES / "simple_cube.gcode"))

    assert g.filename == str(FIXTURES / "simple_cube.gcode")


@pytest.mark.parametrize(
    ["line", "result"],
    [
        ("G1 X1.5 Y2", 1.5),
        ("G1 X-3.25", -3.25),
        ("G1 X", None),
        ("G1 Xnan", None),
        ("G1 Xinf", None),
        ("G1", None),
    ],
)
def test_get_code_float(line, result):
    assert getCodeFloat(line, "X") == result


def test_get_code_int():
    assert getCodeInt("M218 T3 X1", "T") == 3
    assert getCodeInt("M218 T", "T") is None


# -- geometry helpers -------------------------------------------------------


def test_vector_arithmetic():
    a = Vector3D(1.0, 2.0, 3.0)
    b = Vector3D(4.0, 5.0, 6.0)

    assert a + b == Vector3D(5.0, 7.0, 9.0)
    assert b - a == Vector3D(3.0, 3.0, 3.0)
    assert a * 2 == Vector3D(2.0, 4.0, 6.0)
    assert abs(a - b) == Vector3D(3.0, 3.0, 3.0)


def test_minmax_size_and_area():
    minmax = MinMax3D()
    minmax.record(Vector3D(1.0, 2.0, 3.0))
    minmax.record(Vector3D(4.0, 6.0, 5.0))

    assert minmax.size == Vector3D(3.0, 4.0, 2.0)
    assert minmax.dimensions == {"width": 3.0, "depth": 4.0, "height": 2.0}
    assert minmax.area == {
        "minX": 1.0,
        "minY": 2.0,
        "minZ": 3.0,
        "maxX": 4.0,
        "maxY": 6.0,
        "maxZ": 5.0,
    }


# -- hypothesis properties --------------------------------------------------

_coordinates = st.floats(
    min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False
)


def _move_line(x, y, z, e):
    return f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} E{e:.3f} F3000"


_move_lines = st.builds(
    _move_line, _coordinates, _coordinates, _coordinates, _coordinates
)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(_move_lines, min_size=1, max_size=20))
def test_progress_never_decreases_and_ends_at_100(moves):
    seen = []
    g = GcodeInterpreter(progress_callback=seen.append)
    # Repeat the program so that the interpreter reports intermediate progress
    # every 1000 lines instead of only at the end.
    g._load(["G90", "M82", *moves] * 120)

    assert seen, "the progress callback was never called"
    assert seen == sorted(seen), f"progress went backwards: {seen}"
    assert seen[-1] == 100.0
    assert all(0.0 <= value <= 100.0 for value in seen)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(_move_lines, min_size=0, max_size=25))
def test_print_area_is_contained_in_the_travel_area(moves):
    g = GcodeInterpreter()
    g._load(["G90", "M82", *moves])

    print_area = g.printing_area
    travel_area = g.travel_area
    if print_area["minX"] is None:
        # no extrusion at all, the print area is empty
        assert print_area["maxX"] is None
        return

    for axis in "XYZ":
        assert travel_area[f"min{axis}"] <= print_area[f"min{axis}"]
        assert travel_area[f"max{axis}"] >= print_area[f"max{axis}"]

    for axis in "width", "depth", "height":
        assert g.dimensions[axis] >= 0
        assert g.travel_dimensions[axis] >= 0


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.sampled_from([0.2, 0.3, 0.4, 0.5]), min_size=1, max_size=30))
def test_layer_count_matches_the_z_changes(zs):
    program = ["G90", "M83", "G1 X0 Y0 F6000"]
    program += [f"G1 X10 Y10 Z{z} E1" for z in zs]

    g = GcodeInterpreter(incl_layers=True)
    g._load(program)

    expected = 1 + sum(1 for before, after in zip(zs, zs[1:]) if before != after)
    assert len(g.layers) == expected
    assert [layer["z"] for layer in g.layers] == [
        z for index, z in enumerate(zs) if index == 0 or zs[index - 1] != z
    ]


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.lists(
        st.text(
            alphabet="GMXYZEFRST0123456789.-; ",
            max_size=30,
        ),
        max_size=40,
    )
)
def test_arbitrary_lines_do_not_raise(lines):
    g = GcodeInterpreter(incl_layers=True)
    g._load(lines)

    assert g.extrusionAmount
    for value in g.extrusionAmount:
        assert math.isfinite(value)
