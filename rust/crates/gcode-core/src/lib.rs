//! G-code analysis core.
//!
//! This crate mirrors the semantics of `octoprint.util.gcodeInterpreter` in
//! `src/octoprint/util/gcodeInterpreter.py`. It deliberately has no dependency
//! on Python: it can be built, tested and profiled on its own, and the Python
//! binding in `gcode-py` is the only place that knows about CPython.
//!
//! The Python interpreter is the reference. Any behaviour change here must be
//! matched there first, and `tests/util/test_gcode_native.py` compares the two.

pub mod cura;
mod interpret;
pub mod parse;

pub use interpret::{
    analyze, analyze_file, Error, Hooks, Layer, NoHooks, Outcome, MAX_EXTRUSION_DELTA,
};
pub use parse::{get_float, get_int, parse_command, Command};

/// A 3D coordinate, the counterpart of the Python `Vector3D`.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct V3 {
    pub x: f64,
    pub y: f64,
    pub z: f64,
}

/// Tracks the minimum and maximum of recorded coordinates.
///
/// The Python `MinMax3D` starts with an infinite box. Print and travel boxes
/// additionally start their `z` minimum at the bed height.
#[derive(Clone, Copy, Debug)]
pub struct MinMax {
    pub min: V3,
    pub max: V3,
}

impl MinMax {
    /// An empty box: infinite on every axis.
    pub fn empty() -> Self {
        MinMax {
            min: V3 {
                x: f64::INFINITY,
                y: f64::INFINITY,
                z: f64::INFINITY,
            },
            max: V3 {
                x: f64::NEG_INFINITY,
                y: f64::NEG_INFINITY,
                z: f64::NEG_INFINITY,
            },
        }
    }

    /// An empty box whose `z` minimum is the bed height, as used for the
    /// print and travel areas.
    pub fn with_bed_z(bed_z: f64) -> Self {
        let mut box_ = MinMax::empty();
        box_.min.z = bed_z;
        box_
    }

    pub fn record(&mut self, p: V3) {
        if p.x < self.min.x {
            self.min.x = p.x;
        }
        if p.y < self.min.y {
            self.min.y = p.y;
        }
        if p.z < self.min.z {
            self.min.z = p.z;
        }
        if p.x > self.max.x {
            self.max.x = p.x;
        }
        if p.y > self.max.y {
            self.max.y = p.y;
        }
        if p.z > self.max.z {
            self.max.z = p.z;
        }
    }

    /// The Python `MinMax3D.size`: the absolute extent, or zero for an empty
    /// axis.
    pub fn size(&self) -> V3 {
        V3 {
            x: self.extent(self.min.x, self.max.x),
            y: self.extent(self.min.y, self.max.y),
            z: self.extent(self.min.z, self.max.z),
        }
    }

    fn extent(&self, min: f64, max: f64) -> f64 {
        if max >= min {
            (max - min).abs()
        } else {
            0.0
        }
    }
}

/// Peak commanded speed per axis and for the extruder, in mm/min.
///
/// The values are axis velocity components of the commanded feedrate: a move
/// at `F` that only travels X commands `F` on X, a diagonal move splits `F`
/// between the axes. Arcs use the largest component along the swept angle.
/// The reference speeds come from the printer profile and are only used for
/// `moves_above_reference`; a reference of zero means "no limit".
#[derive(Clone, Copy, Debug, Default)]
pub struct Peak {
    pub x: f64,
    pub y: f64,
    pub z: f64,
    pub e: f64,
    pub moves_above_reference: u64,
    pub reference: V3,
}

/// Options for an analysis run, mirroring the keyword arguments of
/// `GcodeInterpreter.load`.
#[derive(Clone, Debug)]
pub struct Options {
    pub speed_x: f64,
    pub speed_y: f64,
    pub speed_z: f64,
    pub offsets: Vec<(f64, f64)>,
    pub max_extruders: usize,
    pub g90_extruder: bool,
    pub bed_z: f64,
    pub incl_layers: bool,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            speed_x: 6000.0,
            speed_y: 6000.0,
            speed_z: 200.0,
            offsets: Vec::new(),
            max_extruders: 10,
            g90_extruder: false,
            bed_z: 0.0,
            incl_layers: false,
        }
    }
}
