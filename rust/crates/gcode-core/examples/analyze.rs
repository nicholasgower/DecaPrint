//! Print the analysis outcome as tab separated key/value lines.
//!
//! Used by the differential harness before the Python binding exists, and for
//! quick manual checks:
//!
//! ```text
//! cargo run --example analyze -- tests/filemanager/_files/bp_case.gcode --layers
//! ```

use std::path::PathBuf;

use gcode_core::{analyze_file, NoHooks, Options};

fn main() {
    let mut arguments = std::env::args().skip(1);
    let path = arguments.next().expect("usage: analyze <file> [--layers]");
    let incl_layers = arguments.any(|argument| argument == "--layers");

    let options = Options {
        incl_layers,
        ..Options::default()
    };
    let mut hooks = NoHooks;
    let outcome = analyze_file(&PathBuf::from(path), &options, &mut hooks)
        .unwrap_or_else(|error| panic!("analysis failed: {error}"));

    println!("total_time\t{:?}", outcome.total_time);
    println!("filament_diameter\t{:?}", outcome.filament_diameter);
    for (index, value) in outcome.extrusion_length.iter().enumerate() {
        println!("extrusion_length\t{index}\t{value:?}");
    }
    for (index, value) in outcome.extrusion_volume.iter().enumerate() {
        println!("extrusion_volume\t{index}\t{value:?}");
    }
    print_area("print_area", &outcome.print);
    print_area("travel_area", &outcome.travel);
    println!(
        "peak_feedrate\t{:?}\t{:?}\t{:?}\t{:?}\t{}\t{:?}\t{:?}\t{:?}",
        outcome.peak.x,
        outcome.peak.y,
        outcome.peak.z,
        outcome.peak.e,
        outcome.peak.moves_above_reference,
        outcome.peak.reference.x,
        outcome.peak.reference.y,
        outcome.peak.reference.z
    );
    for (index, layer) in outcome.layers.iter().enumerate() {
        println!(
            "layer\t{index}\t{:?}\t{}\t{:?}\t{:?}\t{:?}\t{:?}\t{:?}\t{}",
            layer.z,
            layer.commands,
            layer.minmax.min.x,
            layer.minmax.max.x,
            layer.minmax.min.y,
            layer.minmax.max.y,
            layer.time,
            layer.filepos
        );
    }
}

fn print_area(label: &str, box_: &gcode_core::MinMax) {
    println!(
        "{label}\t{:?}\t{:?}\t{:?}\t{:?}\t{:?}\t{:?}",
        box_.min.x, box_.min.y, box_.min.z, box_.max.x, box_.max.y, box_.max.z
    );
}
