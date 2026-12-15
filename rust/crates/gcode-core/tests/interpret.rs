//! Ports of the Python interpreter tests in `tests/util/test_gcode_interpreter.py`.
//!
//! These prove that the Rust core reproduces the reference behaviour before the
//! Python binding exists. Every expectation here is copied from the Python
//! suite, so a divergence shows up as a failing test on one side.

use std::io::Cursor;
use std::path::PathBuf;

use gcode_core::{
    analyze, analyze_file, Error, Hooks, NoHooks, Options, Outcome, MAX_EXTRUSION_DELTA,
};

const PI: f64 = std::f64::consts::PI;

fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tests/_fixtures/gcode")
}

fn run_lines(lines: &[&str], options: Options) -> Outcome {
    let mut text = String::new();
    for line in lines {
        text.push_str(line);
        text.push('\n');
    }
    run_text(&text, options)
}

fn run_text(text: &str, options: Options) -> Outcome {
    let size = Some(text.len() as u64);
    let mut hooks = NoHooks;
    analyze(
        Cursor::new(text.as_bytes().to_vec()),
        size,
        &options,
        &mut hooks,
    )
    .expect("analysis failed")
}

fn run_file(name: &str, incl_layers: bool) -> Outcome {
    let options = Options {
        incl_layers,
        ..Options::default()
    };
    run_file_with(name, options)
}

fn run_file_with(name: &str, options: Options) -> Outcome {
    let mut hooks = NoHooks;
    analyze_file(&fixtures().join(name), &options, &mut hooks).expect("analysis failed")
}

fn layers() -> Options {
    Options {
        incl_layers: true,
        ..Options::default()
    }
}

fn close(actual: f64, expected: f64) {
    assert!(
        (actual - expected).abs() < 1e-9,
        "expected {expected}, got {actual}"
    );
}

#[derive(Default)]
struct RecordingHooks {
    throttled: Vec<(u64, u64)>,
}

impl Hooks for RecordingHooks {
    fn throttle(&mut self, line_number: u64, read_bytes: u64) -> bool {
        self.throttled.push((line_number, read_bytes));
        true
    }
}

struct FailingThrottle;

impl Hooks for FailingThrottle {
    fn throttle(&mut self, _line_number: u64, _read_bytes: u64) -> bool {
        false
    }
}

#[test]
fn throttle_sees_every_line_with_its_byte_offset() {
    let text = "G1 X1\nG1 Y1\n";
    let mut hooks = RecordingHooks::default();
    analyze(
        Cursor::new(text.as_bytes().to_vec()),
        Some(text.len() as u64),
        &Options::default(),
        &mut hooks,
    )
    .expect("analysis failed");

    assert_eq!(hooks.throttled, vec![(1, 6), (2, 12)]);
}

#[test]
fn a_failing_throttle_stops_the_run() {
    let result = analyze(
        Cursor::new(b"G1 X1\n".to_vec()),
        Some(6),
        &Options::default(),
        &mut FailingThrottle,
    );

    assert!(matches!(result, Err(Error::Throttle)));
}

#[test]
fn simple_cube_fixture_extrusion_and_extents() {
    let outcome = run_file("simple_cube.gcode", true);

    assert_eq!(outcome.extrusion_length, vec![12.0]);
    close(
        outcome.extrusion_volume[0],
        12.0 * PI * (1.75 / 2.0) * (1.75 / 2.0) / 1000.0,
    );
    close(outcome.print.min.x, 0.0);
    close(outcome.print.min.y, 0.0);
    close(outcome.print.min.z, 0.0);
    close(outcome.print.max.x, 10.0);
    close(outcome.print.max.y, 10.0);
    close(outcome.print.max.z, 0.6);
    close(outcome.travel.max.z, 0.6);
    assert!(outcome.total_time > 0.0);
}

#[test]
fn simple_cube_fixture_layers_match_markers() {
    let outcome = run_file("simple_cube.gcode", true);

    assert_eq!(outcome.layers.len(), 3);
    assert_eq!(
        outcome
            .layers
            .iter()
            .map(|layer| layer.z)
            .collect::<Vec<_>>(),
        vec![0.2, 0.4, 0.6]
    );
    for layer in &outcome.layers {
        close(layer.minmax.min.x, 0.0);
        close(layer.minmax.max.x, 10.0);
        close(layer.minmax.min.y, 0.0);
        close(layer.minmax.max.y, 10.0);
        assert!(layer.commands > 0);
    }
}

#[test]
fn layers_record_their_time_and_file_position() {
    // Byte offsets: 4 + 16 + 9 + 11 = 40. The layer-creating move is
    // attributed to the new layer before its own print time is accounted.
    let outcome = run_text("M83\nG1 Z0.2 E1 F600\nG1 X1 E1\nG1 Z0.4 E1\n", layers());

    assert_eq!(outcome.layers.len(), 2);
    assert_eq!(outcome.layers[0].filepos, 20);
    assert_eq!(outcome.layers[1].filepos, 40);
    close(outcome.layers[0].time, 2.0 / 600.0);
    close(outcome.layers[1].time, 1.0 / 600.0);
    close(
        outcome.layers[0].time + outcome.layers[1].time,
        outcome.total_time,
    );
}

#[test]
fn relative_arcs_fixture() {
    let outcome = run_file("relative_arcs.gcode", true);

    assert_eq!(outcome.extrusion_length, vec![7.0]);
    close(outcome.print.min.x, -10.0);
    close(outcome.print.max.x, 10.0);
    close(outcome.print.max.y, 10.0);
    close(outcome.travel.size().x, 20.0);
    close(outcome.travel.size().y, 20.0);
    close(outcome.travel.size().z, 0.0);
    assert_eq!(outcome.layers.len(), 1);
    close(outcome.layers[0].z, 0.0);
}

#[test]
fn comments_and_metadata_fixture() {
    let outcome = run_file("comments_and_metadata.gcode", true);

    assert_eq!(outcome.extrusion_length, vec![3.0]);
    close(
        outcome.extrusion_volume[0],
        3.0 * PI * (1.75 / 2.0) * (1.75 / 2.0) / 1000.0,
    );
    close(outcome.print.min.x, 5.0);
    close(outcome.print.max.x, 15.0);
    close(outcome.print.max.z, 0.3);
    close(outcome.print.size().x, 10.0);
    close(outcome.print.size().y, 10.0);
    close(outcome.print.size().z, 0.3);
    close(outcome.travel.max.x, 15.0);
    close(outcome.travel.max.y, 15.0);
}

#[test]
fn peak_feedrate_fixture_is_exact() {
    let options = Options {
        speed_x: 6000.0,
        speed_y: 6000.0,
        speed_z: 600.0,
        ..Options::default()
    };
    let outcome = run_file_with("peak_feedrate.gcode", options);

    assert_eq!(outcome.peak.x, 12000.0);
    assert_eq!(outcome.peak.y, 3000.0);
    assert_eq!(outcome.peak.z, 600.0);
    assert_eq!(outcome.peak.e, 1800.0);
    assert_eq!(outcome.peak.reference.x, 6000.0);
    assert_eq!(outcome.peak.reference.y, 6000.0);
    assert_eq!(outcome.peak.reference.z, 600.0);
    assert_eq!(outcome.peak.moves_above_reference, 1);
}

#[test]
fn g0_and_g1_both_contribute() {
    let g0 = run_lines(&["G90", "G0 X10 F6000"], Options::default());
    let g1 = run_lines(&["G90", "G1 X10 F6000"], Options::default());

    assert_eq!(g0.peak.x, 6000.0);
    assert_eq!(g1.peak.x, 6000.0);
}

#[test]
fn diagonal_moves_split_the_feedrate_between_the_axes() {
    let outcome = run_lines(&["G90", "G1 X10 Y10 F6000"], Options::default());

    close(outcome.peak.x, 6000.0 / 2.0_f64.sqrt());
    close(outcome.peak.y, 6000.0 / 2.0_f64.sqrt());
}

#[test]
fn relative_and_absolute_modes_use_the_same_delta() {
    let outcome = run_lines(
        &[
            "G90",
            "G1 X10 F6000",
            "G91",
            "G1 X10 F3000",
            "G90",
            "G1 X30 F1200",
        ],
        Options::default(),
    );

    assert_eq!(outcome.peak.x, 6000.0);
}

#[test]
fn g92_does_not_reset_the_peak() {
    let outcome = run_lines(
        &["G90", "G1 X10 F6000", "G92 X0", "G1 X1 F600"],
        Options::default(),
    );

    assert_eq!(outcome.peak.x, 6000.0);
}

#[test]
fn arc_peak_uses_the_swept_axis_component() {
    let outcome = run_lines(
        &["G90", "G1 X10 Y0 F1200", "G3 X0 Y10 I-10 J0 E1 F6000"],
        Options::default(),
    );

    close(outcome.peak.x, 6000.0);
    close(outcome.peak.y, 6000.0);
}

#[test]
fn pure_extruder_move_uses_the_commanded_feedrate() {
    let outcome = run_lines(&["G90", "G1 E-5 F1800"], Options::default());

    assert_eq!(outcome.peak.e, 1800.0);
    assert_eq!(outcome.peak.x, 0.0);
    assert_eq!(outcome.peak.y, 0.0);
    assert_eq!(outcome.peak.z, 0.0);
}

#[test]
fn moves_above_reference_counts_only_exceeding_moves() {
    let options = Options {
        speed_x: 6000.0,
        speed_y: 6000.0,
        speed_z: 600.0,
        ..Options::default()
    };
    let outcome = run_lines(
        &[
            "G90",
            "G1 X10 Y0 F6000",
            "G1 X10 Y10 F6001",
            "G1 X20 Y10 F12000",
            "G1 Z1 F600",
        ],
        options,
    );

    assert_eq!(outcome.peak.x, 12000.0);
    assert_eq!(outcome.peak.y, 6001.0);
    assert_eq!(outcome.peak.z, 600.0);
    assert_eq!(outcome.peak.moves_above_reference, 2);
}

#[test]
fn zero_reference_means_no_limit() {
    let options = Options {
        speed_x: 0.0,
        speed_y: 0.0,
        speed_z: 0.0,
        ..Options::default()
    };
    let outcome = run_lines(&["G90", "G1 X10 F60000"], options);

    assert_eq!(outcome.peak.reference.x, 0.0);
    assert_eq!(outcome.peak.moves_above_reference, 0);
}

#[test]
fn malformed_lines_do_not_change_the_result() {
    let clean = run_lines(
        &["G90", "M82", "G1 X5 Y5 Z0.3 F6000", "G1 X15 Y5 E1.5"],
        Options::default(),
    );
    let noisy = run_lines(
        &[
            "G90",
            "M82",
            "G1 X5 Y5 Z0.3 F6000",
            "G1 X15 Y5 E1.5",
            "G1 X",
            "G1 Y Z",
            "this is not gcode at all",
            "M117 Done",
            "M73 P50 R6",
        ],
        Options::default(),
    );

    assert_eq!(clean.extrusion_length, noisy.extrusion_length);
    assert_eq!(clean.print.min, noisy.print.min);
    assert_eq!(clean.print.max, noisy.print.max);
    assert_eq!(clean.total_time, noisy.total_time);
}

#[test]
fn absolute_moves_keep_unset_axes() {
    let outcome = run_lines(
        &["G90", "G92 X50 Y50", "G1 X60 Y70 F6000", "G1 X0"],
        Options::default(),
    );

    close(outcome.travel.min.x, 0.0);
    close(outcome.travel.max.x, 60.0);
    close(outcome.travel.min.y, 50.0);
    close(outcome.travel.max.y, 70.0);
}

#[test]
fn relative_moves_add_to_the_current_position() {
    let outcome = run_lines(
        &["G91", "G92 X100 Y100", "G1 X10 Y-10 F6000"],
        Options::default(),
    );

    close(outcome.travel.min.x, 100.0);
    close(outcome.travel.max.x, 110.0);
    close(outcome.travel.min.y, 90.0);
    close(outcome.travel.max.y, 100.0);
}

#[test]
fn g90_and_g91_switch_modes() {
    let outcome = run_lines(
        &[
            "G91",
            "G92 X100 Y100",
            "G1 X10 Y10",
            "G90",
            "G1 X5 Y5",
            "G91",
            "G1 Z2",
        ],
        Options::default(),
    );

    close(outcome.travel.min.x, 5.0);
    close(outcome.travel.max.x, 110.0);
    close(outcome.travel.min.y, 5.0);
    close(outcome.travel.max.y, 110.0);
    close(outcome.travel.max.z, 2.0);
}

#[test]
fn relative_z_only_move_does_not_reset_xy() {
    let outcome = run_lines(
        &["G90", "G1 X10 Y10 Z5 F6000", "G91", "G1 Z1"],
        Options::default(),
    );

    close(outcome.travel.max.z, 6.0);
    close(outcome.travel.max.x, 10.0);
    close(outcome.travel.max.y, 10.0);
}

#[test]
fn g92_with_axes_only_changes_those_axes() {
    let outcome = run_lines(
        &["G90", "G92 X50 Y50", "G1 X60 Y70 F6000", "G92 X0", "G1 X5"],
        Options::default(),
    );

    close(outcome.travel.min.x, 0.0);
    close(outcome.travel.min.y, 50.0);
    close(outcome.travel.max.y, 70.0);
}

#[test]
fn g92_without_arguments_resets_position_and_extruder() {
    let outcome = run_lines(
        &["G90", "M82", "G1 X10 Y10 E5 F6000", "G92", "G1 X1 Y1 E1"],
        Options::default(),
    );

    close(outcome.travel.min.x, 0.0);
    close(outcome.travel.min.y, 0.0);
    assert_eq!(outcome.extrusion_length, vec![6.0]);
}

#[test]
fn g28_homes_all_axes() {
    let outcome = run_lines(
        &[
            "G90",
            "G92 X50 Y50 Z50",
            "G1 X60 Y60 Z60 F6000",
            "G28",
            "G1 X70 Y70",
        ],
        Options::default(),
    );

    close(outcome.travel.min.x, 0.0);
    close(outcome.travel.min.y, 0.0);
    close(outcome.travel.min.z, 0.0);
    close(outcome.travel.max.z, 60.0);
}

#[test]
fn g28_homes_selected_axes_only() {
    let outcome = run_lines(
        &[
            "G90",
            "G92 X50 Y50 Z50",
            "G1 X60 Y60 Z60 F6000",
            "G28 Z0",
            "G1 X55 Y55",
        ],
        Options::default(),
    );

    close(outcome.travel.min.x, 50.0);
    close(outcome.travel.min.y, 50.0);
    close(outcome.travel.min.z, 0.0);
    close(outcome.travel.max.z, 60.0);
}

#[test]
fn g28_homes_bare_axis_flag_only() {
    let outcome = run_lines(
        &[
            "G90",
            "G92 X50 Y50 Z50",
            "G1 X60 Y60 Z60 F6000",
            "G28 Z",
            "G1 X55 Y55",
        ],
        Options::default(),
    );

    close(outcome.travel.min.x, 50.0);
    close(outcome.travel.min.y, 50.0);
    close(outcome.travel.min.z, 0.0);
}

#[test]
fn g20_interprets_inches() {
    let outcome = run_lines(
        &["G20", "G1 X1 Y1 F60", "G21", "G1 X50"],
        Options::default(),
    );

    close(outcome.travel.max.x, 50.0);
    close(outcome.travel.max.y, 25.4);
}

#[test]
fn absolute_extrusion_uses_the_highest_value() {
    let outcome = run_lines(
        &["M82", "G1 X10 E5", "G1 X20 E8", "G1 X30 E6"],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![8.0]);
}

#[test]
fn relative_extrusion_accumulates() {
    let outcome = run_lines(
        &["M83", "G1 X10 E5", "G1 X20 E-2", "G1 X30 E3"],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![6.0]);
}

#[test]
fn extrusion_is_tracked_per_tool() {
    let outcome = run_lines(
        &[
            "G90", "M82", "T0", "G1 X1 E2", "T1", "G1 X2 E3", "T0", "G1 X3 E4",
        ],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![4.0, 3.0]);
}

#[test]
fn tool_change_applies_m218_offset() {
    let options = Options {
        offsets: vec![(0.0, 0.0), (0.0, 0.0)],
        ..Options::default()
    };
    let outcome = run_lines(&["G90", "M218 T1 X10 Y0", "T1", "G1 X0 Y0 F6000"], options);

    close(outcome.travel.max.x, 10.0);
    close(outcome.travel.min.x, 0.0);
}

#[test]
fn m605_duplication_copies_extrusion_to_all_tools() {
    let outcome = run_lines(
        &["T1", "T0", "M605 S2", "M83", "G1 X1 E2"],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![2.0, 2.0]);
}

#[test]
fn filament_diameter_slic3r() {
    let outcome = run_lines(
        &["; filament_diameter = 2.85", "M83", "G1 X1 E10"],
        Options::default(),
    );

    close(
        outcome.extrusion_volume[0],
        10.0 * PI * (2.85 / 2.0) * (2.85 / 2.0) / 1000.0,
    );
}

#[test]
fn filament_diameter_bambu() {
    let outcome = run_lines(
        &["; filament_diameter: 1.75", "M83", "G1 X1 E10"],
        Options::default(),
    );

    close(
        outcome.extrusion_volume[0],
        10.0 * PI * (1.75 / 2.0) * (1.75 / 2.0) / 1000.0,
    );
}

#[test]
fn filament_diameter_simplify3d() {
    let outcome = run_lines(
        &["; filamentDiameter,3.0", "M83", "G1 X1 E10"],
        Options::default(),
    );

    close(outcome.extrusion_volume[0], 10.0 * PI * 1.5 * 1.5 / 1000.0);
}

#[test]
fn filament_diameter_invalid_value_falls_back_to_zero() {
    let outcome = run_lines(
        &["; filament_diameter = nope", "M83", "G1 X1 E10"],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_volume, vec![0.0]);
}

// -- volumetric extrusion ---------------------------------------------------

fn cross_section(diameter: f64) -> f64 {
    let radius = diameter / 2.0;
    PI * radius * radius
}

#[test]
fn volumetric_extrusion_fixture() {
    let outcome = run_file("volumetric_extrusion.gcode", true);

    // 2 + 3 + 3 mm³ at 1.75 mm and 2 mm³ at 3 mm, plus 2 mm of linear filament.
    let expected_length = 8.0 / cross_section(1.75) + 2.0 / cross_section(3.0) + 2.0;
    let expected_volume = (10.0 + 2.0 * cross_section(1.75)) / 1000.0;

    close(outcome.extrusion_length[0], expected_length);
    close(outcome.extrusion_volume[0], expected_volume);
    close(outcome.print.size().x, 10.0);
    close(outcome.print.size().y, 10.0);
    close(outcome.print.size().z, 0.2);
    assert_eq!(outcome.layers.len(), 1);
}

#[test]
fn volumetric_e_is_a_volume_not_a_length() {
    let outcome = run_lines(
        &["G90", "M82", "M200 D1.75", "G1 X10 E2.0 F1800"],
        Options::default(),
    );

    close(outcome.extrusion_length[0], 2.0 / cross_section(1.75));
    // 2 mm³ is 0.002 cm³; the cross-section must not be applied a second time.
    close(outcome.extrusion_volume[0], 2.0 / 1000.0);
}

#[test]
fn m200_d0_switches_back_to_linear_at_that_line() {
    let volumetric = run_lines(
        &["G90", "M82", "M200 D1.75", "G1 X10 E2.0", "G1 X20 E4.0"],
        Options::default(),
    );
    let linear = run_lines(
        &[
            "G90",
            "M82",
            "M200 D1.75",
            "G1 X10 E2.0",
            "M200 D0",
            "G1 X20 E4.0",
        ],
        Options::default(),
    );

    close(volumetric.extrusion_length[0], 4.0 / cross_section(1.75));
    // The first move stays volumetric, the second is 2 mm of filament.
    close(linear.extrusion_length[0], 2.0 / cross_section(1.75) + 2.0);
}

#[test]
fn m200_d0_without_volumetric_mode_keeps_linear() {
    let outcome = run_lines(
        &[
            "; filament_diameter = 1.75",
            "G90",
            "M82",
            "M200 D0",
            "G1 X10 E5.0",
        ],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![5.0]);
    close(
        outcome.extrusion_volume[0],
        5.0 * cross_section(1.75) / 1000.0,
    );
}

#[test]
fn m200_without_d_keeps_the_previous_diameter() {
    let outcome = run_lines(
        &["G90", "M82", "M200 D2.85", "M200", "G1 X10 E3.0"],
        Options::default(),
    );

    close(outcome.extrusion_length[0], 3.0 / cross_section(2.85));
}

#[test]
fn m200_diameter_applies_to_all_tools() {
    let outcome = run_lines(
        &["G90", "M82", "M200 D1.75", "T1", "G1 E2.0", "T0", "G1 E2.0"],
        Options::default(),
    );

    let expected_length = 2.0 / cross_section(1.75);
    close(outcome.extrusion_length[0], expected_length);
    close(outcome.extrusion_length[1], expected_length);
    close(outcome.extrusion_volume[0], 2.0 / 1000.0);
    close(outcome.extrusion_volume[1], 2.0 / 1000.0);
}

#[test]
fn m200_diameter_change_applies_to_the_following_moves() {
    let outcome = run_lines(
        &[
            "G90",
            "M82",
            "M200 D1.75",
            "G1 X10 E2.0",
            "M200 D3.0",
            "G1 X20 E4.0",
        ],
        Options::default(),
    );

    close(
        outcome.extrusion_length[0],
        2.0 / cross_section(1.75) + 2.0 / cross_section(3.0),
    );
    close(outcome.extrusion_volume[0], 4.0 / 1000.0);
}

#[test]
fn absurd_volumetric_diameter_is_ignored() {
    for diameter in ["0.0000001", "1000", "-1.75"] {
        let line = format!("M200 D{diameter}");
        let outcome = run_lines(&["G90", "M82", &line, "G1 X10 E5.0"], Options::default());

        // The command is ignored, so the extrusion stays linear.
        assert_eq!(outcome.extrusion_length, vec![5.0]);
        assert!(outcome.extrusion_volume[0].is_finite());
    }
}

#[test]
fn absurd_volumetric_e_deltas_stay_finite() {
    let outcome = run_lines(
        &["G90", "M82", "M200 D0.1", "G1 X10 E1e300", "G1 X20 E2e300"],
        Options::default(),
    );

    // Each delta is bounded before it is converted to a length.
    let expected = 2.0 * MAX_EXTRUSION_DELTA / cross_section(0.1);
    let length = outcome.extrusion_length[0];
    assert!(length.is_finite());
    assert!((length - expected).abs() / expected < 1e-12);
    close(
        outcome.extrusion_volume[0],
        2.0 * MAX_EXTRUSION_DELTA / 1000.0,
    );
}

#[test]
fn absolute_volumetric_e_clamp_does_not_drift_the_coordinate() {
    let outcome = run_lines(
        &[
            "G90",
            "M82",
            "M200 D1.75",
            "G1 E2000000",
            "G1 E2000000",
            "G1 E2000005",
        ],
        Options::default(),
    );

    // The repeated coordinate is one bounded delta, then a normal 5 mm³ move.
    let expected_volume = MAX_EXTRUSION_DELTA + 5.0;
    close(
        outcome.extrusion_length[0],
        expected_volume / cross_section(1.75),
    );
    close(outcome.extrusion_volume[0], expected_volume / 1000.0);
}

#[test]
fn extreme_linear_e_delta_is_clamped() {
    let outcome = run_lines(
        &[
            "; filament_diameter = 1.75",
            "G90",
            "M82",
            "G1 E2000000",
            "G1 E2000000",
            "G1 E2000005",
        ],
        Options::default(),
    );

    let expected_length = MAX_EXTRUSION_DELTA + 5.0;
    close(outcome.extrusion_length[0], expected_length);
    close(
        outcome.extrusion_volume[0],
        expected_length * cross_section(1.75) / 1000.0,
    );
}

#[test]
fn g3_semicircle_records_the_upper_half() {
    let outcome = run_lines(
        &["G90", "G1 X10 Y0 F3000", "G3 X-10 Y0 I-10 J0 E1 F1200"],
        Options::default(),
    );

    close(outcome.travel.max.y, 10.0);
    close(outcome.travel.min.x, -10.0);
}

#[test]
fn g2_semicircle_records_the_lower_half() {
    let outcome = run_lines(
        &["G90", "G1 X10 Y0 F3000", "G2 X-10 Y0 I-10 J0 E1 F1200"],
        Options::default(),
    );

    close(outcome.travel.min.y, -10.0);
}

#[test]
fn arc_extrusion_is_counted() {
    let outcome = run_lines(
        &[
            "G90",
            "M83",
            "G1 X10 Y0 F3000",
            "G3 X-10 Y0 I-10 J0 E2 F1200",
        ],
        Options::default(),
    );

    assert_eq!(outcome.extrusion_length, vec![2.0]);
}

#[test]
fn dwell_adds_to_the_print_time() {
    let outcome = run_lines(&["G4 S60", "G4 P60000"], Options::default());

    close(outcome.total_time, 2.0);
}

#[test]
fn firmware_retract_time_is_estimated() {
    let outcome = run_lines(
        &["M207 S5 F1500", "M208 S1 F1000", "G10", "G11"],
        Options::default(),
    );

    close(outcome.total_time, 5.0 / 1500.0 + 6.0 / 1000.0);
}

#[test]
fn feedrate_handling_keeps_a_positive_time() {
    for line in ["G1 X10 F6000", "G1 X10 F0", "G1 X10 F-1"] {
        let outcome = run_lines(&["G90", line], Options::default());
        assert!(outcome.total_time >= 0.0);
    }
}

#[test]
fn progress_is_reported_every_thousand_lines() {
    struct Collector {
        seen: Vec<f64>,
    }
    impl Hooks for Collector {
        fn progress(&mut self, percentage: f64) {
            self.seen.push(percentage);
        }
    }

    let mut text = String::new();
    for _ in 0..2500 {
        text.push_str("G1 X1 F3000\n");
    }
    let mut collector = Collector { seen: Vec::new() };
    analyze(
        Cursor::new(text.clone().into_bytes()),
        Some(text.len() as u64),
        &Options::default(),
        &mut collector,
    )
    .expect("analysis failed");

    assert_eq!(collector.seen.len(), 2);
    close(collector.seen[0], 0.4);
    close(collector.seen[1], 0.8);
}

#[test]
fn abort_stops_the_load() {
    struct AbortAfter {
        remaining: usize,
    }
    impl Hooks for AbortAfter {
        fn abort_requested(&mut self) -> bool {
            if self.remaining == 0 {
                return true;
            }
            self.remaining -= 1;
            false
        }
    }

    let mut hooks = AbortAfter { remaining: 1 };
    let result = analyze(
        Cursor::new(b"G1 X1\nG1 Y1\nG1 Z1\n".to_vec()),
        None,
        &Options::default(),
        &mut hooks,
    );

    assert!(matches!(result, Err(gcode_core::Error::Aborted)));
}

#[test]
fn single_move_layer_has_finite_bounds() {
    let outcome = run_lines(&["G1 Z1 F3000", "M83", "G1 X5 Y5 E1"], layers());

    assert_eq!(outcome.layers.len(), 1);
    let layer = outcome.layers[0];
    assert!(layer.minmax.min.x.is_finite());
    close(layer.minmax.min.x, 5.0);
    close(layer.minmax.max.x, 5.0);
    close(layer.minmax.min.y, 5.0);
    close(layer.minmax.max.y, 5.0);
}

#[test]
fn layers_are_only_tracked_when_requested() {
    let with_layers = run_lines(&["M83", "G1 X1 Y1 E1"], layers());
    let without_layers = run_lines(&["M83", "G1 X1 Y1 E1"], Options::default());

    assert_eq!(with_layers.layers.len(), 1);
    assert!(without_layers.layers.is_empty());
}
