//! Python binding for `gcode-core`.
//!
//! This crate is the whole Python-visible surface of the native backend: one
//! function, one custom exception, one API version constant. Nothing from Rust
//! that a caller could observe leaks past this file. The Python side talks to
//! it through `src/octoprint/util/_native.py` only.

use std::path::Path;

use gcode_core::{analyze_file, Error, Hooks, MinMax, Options, Outcome};
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyOSError, PyRuntimeError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

/// Bumped whenever the returned dict changes shape. The Python boundary refuses
/// to use an extension whose version it does not know.
const API_VERSION: u32 = 3;

/// How often the abort callback is consulted, in lines.
///
/// Python polls its own flag every line; crossing the FFI per line would cost
/// more than the analysis itself saves. 500 lines is under a millisecond of
/// native work.
const ABORT_POLL_INTERVAL: u64 = 500;

create_exception!(_gcode_core, Aborted, PyException);

#[pyfunction]
#[pyo3(signature = (path, *, speed_x=6000.0, speed_y=6000.0, speed_z=200.0, offsets=None, max_extruders=10, g90_extruder=false, bed_z=0.0, incl_layers=false, progress=None, abort=None))]
#[allow(clippy::too_many_arguments)]
fn analyze(
    py: Python<'_>,
    path: &str,
    speed_x: f64,
    speed_y: f64,
    speed_z: f64,
    offsets: Option<Vec<(f64, f64)>>,
    max_extruders: usize,
    g90_extruder: bool,
    bed_z: f64,
    incl_layers: bool,
    progress: Option<Py<PyAny>>,
    abort: Option<Py<PyAny>>,
) -> PyResult<Py<PyAny>> {
    let options = Options {
        speed_x,
        speed_y,
        speed_z,
        offsets: offsets.unwrap_or_default(),
        max_extruders,
        g90_extruder,
        bed_z,
        incl_layers,
    };

    let mut hooks = Callbacks {
        py,
        progress: progress.as_ref(),
        abort: abort.as_ref(),
        abort_calls: 0,
    };

    // A panic must become an ordinary Python exception so the facade can fall
    // back for this file; PyO3 would otherwise raise a BaseException subclass.
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        analyze_file(Path::new(path), &options, &mut hooks)
    })) {
        Ok(Ok(outcome)) => Ok(outcome_to_python(py, &outcome)?.into_any().unbind()),
        Ok(Err(Error::Aborted)) => Err(Aborted::new_err(())),
        Ok(Err(Error::Io(error))) => Err(PyOSError::new_err(error.to_string())),
        Err(_) => Err(PyRuntimeError::new_err(
            "the native G-code analyzer panicked; see the analysis log",
        )),
    }
}

struct Callbacks<'py> {
    py: Python<'py>,
    progress: Option<&'py Py<PyAny>>,
    abort: Option<&'py Py<PyAny>>,
    abort_calls: u64,
}

impl Hooks for Callbacks<'_> {
    fn progress(&mut self, percentage: f64) {
        if let Some(callback) = self.progress {
            // The Python interpreter ignores callback errors as well; a broken
            // observer must not lose the analysis.
            let _ = callback.bind(self.py).call1((percentage,));
        }
    }

    fn abort_requested(&mut self) -> bool {
        let Some(callback) = self.abort else {
            return false;
        };
        self.abort_calls += 1;
        if !self.abort_calls.is_multiple_of(ABORT_POLL_INTERVAL) {
            return false;
        }
        match callback.bind(self.py).call0() {
            Ok(value) => value.is_truthy().unwrap_or(true),
            Err(_) => true,
        }
    }
}

fn outcome_to_python<'py>(py: Python<'py>, outcome: &Outcome) -> PyResult<Bound<'py, PyDict>> {
    let result = PyDict::new(py);
    result.set_item("total_time", outcome.total_time)?;
    result.set_item("filament_diameter", outcome.filament_diameter)?;
    result.set_item(
        "extrusion_length",
        PyList::new(py, &outcome.extrusion_length)?,
    )?;
    result.set_item(
        "extrusion_volume",
        PyList::new(py, &outcome.extrusion_volume)?,
    )?;
    result.set_item("print", area(&outcome.print))?;
    result.set_item("travel", area(&outcome.travel))?;

    let peak = PyDict::new(py);
    peak.set_item("x", outcome.peak.x)?;
    peak.set_item("y", outcome.peak.y)?;
    peak.set_item("z", outcome.peak.z)?;
    peak.set_item("e", outcome.peak.e)?;
    peak.set_item("movesAboveReference", outcome.peak.moves_above_reference)?;
    let reference = PyDict::new(py);
    reference.set_item("x", outcome.peak.reference.x)?;
    reference.set_item("y", outcome.peak.reference.y)?;
    reference.set_item("z", outcome.peak.reference.z)?;
    peak.set_item("reference", reference)?;
    result.set_item("peak_feedrate", peak)?;

    let layers = PyList::empty(py);
    for layer in &outcome.layers {
        let item = PyDict::new(py);
        item.set_item("z", layer.z)?;
        item.set_item("commands", layer.commands)?;
        item.set_item("bounds", area(&layer.minmax))?;
        item.set_item("time", layer.time)?;
        item.set_item("filepos", layer.filepos)?;
        layers.append(item)?;
    }
    result.set_item("layers", layers)?;

    Ok(result)
}

/// `(min_x, min_y, min_z, max_x, max_y, max_z)`, infinities included: the
/// Python side decides what an empty area means.
fn area(box_: &MinMax) -> (f64, f64, f64, f64, f64, f64) {
    (
        box_.min.x, box_.min.y, box_.min.z, box_.max.x, box_.max.y, box_.max.z,
    )
}

#[pymodule]
fn _gcode_core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", API_VERSION)?;
    module.add("__version__", env!("CARGO_PKG_VERSION"))?;
    module.add_function(wrap_pyfunction!(analyze, module)?)?;
    module.add("Aborted", module.py().get_type::<Aborted>())?;
    Ok(())
}
