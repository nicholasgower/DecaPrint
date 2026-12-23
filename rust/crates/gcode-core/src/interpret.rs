//! The interpreter loop, a faithful port of `GcodeInterpreter._load`.

use std::borrow::Cow;
use std::io::{BufRead, BufReader};
use std::path::Path;

use memchr::memchr;

use crate::cura;
use crate::parse::{get_float, get_int, has_axis_flag, parse_command, parse_float, text, Command};
use crate::{MinMax, Options, Peak, V3};

const TAU: f64 = std::f64::consts::TAU;
const PI: f64 = std::f64::consts::PI;

/// Smallest and largest filament diameter `M200 D` may select, in mm.
///
/// A value outside the range is ignored, exactly like the Python interpreter: an
/// absurd diameter must not be able to shrink the cross-section used to turn a
/// volume back into a length.
const MIN_VOLUMETRIC_DIAMETER: f64 = 0.1;
const MAX_VOLUMETRIC_DIAMETER: f64 = 25.4;

/// Largest absolute `E` delta that contributes to the extrusion totals, in the
/// unit the file uses: millimetres of filament, or cubic millimetres once
/// volumetric extrusion is active. Retractions are bounded like extrusions.
pub const MAX_EXTRUSION_DELTA: f64 = 1_000_000.0;

/// The filament cross-section in mm² for a diameter in mm.
fn filament_cross_section(diameter: f64) -> f64 {
    let radius = diameter / 2.0;
    PI * radius * radius
}

#[derive(Debug)]
pub enum Error {
    Io(std::io::Error),
    Aborted,
    Throttle,
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(error) => write!(f, "I/O error: {error}"),
            Error::Aborted => write!(f, "analysis aborted"),
            Error::Throttle => write!(f, "the throttle callback failed"),
        }
    }
}

impl std::error::Error for Error {}

impl From<std::io::Error> for Error {
    fn from(error: std::io::Error) -> Self {
        Error::Io(error)
    }
}

/// Callbacks the interpreter makes into its caller.
pub trait Hooks {
    /// Called every 1000 lines with the fraction of the file read so far.
    fn progress(&mut self, _percentage: f64) {}

    /// Called after every line with the 1-based line number and the bytes read
    /// so far, mirroring the Python interpreter's ``throttle`` callback.
    /// Returning false stops the run with [`Error::Throttle`].
    fn throttle(&mut self, _line_number: u64, _read_bytes: u64) -> bool {
        true
    }

    /// Polled once per line. Returning true ends the run with `Error::Aborted`.
    fn abort_requested(&mut self) -> bool {
        false
    }
}

/// Hooks that do nothing, for tests and the example binary.
#[derive(Default)]
pub struct NoHooks;

impl Hooks for NoHooks {}

#[derive(Clone, Copy, Debug)]
pub struct ArcInfo {
    pub start: f64,
    pub end: f64,
    pub center: V3,
    pub radius: f64,
}

#[derive(Clone, Copy, Debug)]
pub struct Layer {
    pub z: f64,
    pub commands: u64,
    pub minmax: MinMax,
    /// Print time attributed to this layer, in minutes.
    pub time: f64,
    /// Bytes of the file read when the layer was created.
    pub filepos: u64,
}

#[derive(Debug)]
pub struct Outcome {
    pub total_time: f64,
    pub extrusion_length: Vec<f64>,
    pub extrusion_volume: Vec<f64>,
    pub filament_diameter: f64,
    pub print: MinMax,
    pub travel: MinMax,
    pub layers: Vec<Layer>,
    pub peak: Peak,
}

pub fn analyze_file(
    path: &Path,
    options: &Options,
    hooks: &mut dyn Hooks,
) -> Result<Outcome, Error> {
    let file = std::fs::File::open(path)?;
    let file_size = file.metadata().ok().map(|metadata| metadata.len());
    let reader = BufReader::with_capacity(1 << 16, file);
    analyze(reader, file_size, options, hooks)
}

pub fn analyze<R: BufRead>(
    mut reader: R,
    file_size: Option<u64>,
    options: &Options,
    hooks: &mut dyn Hooks,
) -> Result<Outcome, Error> {
    let mut state = State::new(options);
    let mut raw: Vec<u8> = Vec::with_capacity(256);
    let mut line_number: u64 = 0;
    let mut read_bytes: u64 = 0;

    loop {
        raw.clear();
        if reader.read_until(b'\n', &mut raw)? == 0 {
            break;
        }
        if hooks.abort_requested() {
            return Err(Error::Aborted);
        }
        line_number += 1;

        // Python opens the file with errors="replace", so invalid bytes become
        // U+FFFD and still contribute their UTF-8 length to the progress count.
        let line = if raw.is_ascii() {
            Cow::Borrowed(raw.as_slice())
        } else {
            Cow::Owned(String::from_utf8_lossy(&raw).into_owned().into_bytes())
        };
        read_bytes += line.len() as u64;

        if let Some(size) = file_size {
            if size > 0 && line_number.is_multiple_of(1000) {
                hooks.progress(read_bytes as f64 / size as f64);
            }
        }

        state.file_pos = read_bytes;
        state.process(&line);
        if !hooks.throttle(line_number, read_bytes) {
            return Err(Error::Throttle);
        }
    }

    Ok(state.finish())
}

struct State {
    pos: V3,
    file_pos: u64,
    current_e: Vec<f64>,
    total_e: Vec<f64>,
    max_e: Vec<f64>,
    total_volume: Vec<f64>,
    max_volume: Vec<f64>,
    volumetric_seen: bool,
    volumetric_diameter: f64,
    extruder: usize,
    total_time: f64,
    relative_e: bool,
    relative_mode: bool,
    duplication_mode: bool,
    scale: f64,
    firmware_retract_time: f64,
    firmware_retract_distance: f64,
    firmware_recover_time: f64,
    feedrate: f64,
    offsets: Vec<(f64, f64)>,
    print: MinMax,
    travel: MinMax,
    layers: Vec<Layer>,
    layer_z: Option<f64>,
    filament_diameter: f64,
    peak: Peak,
    options: Options,
}

impl State {
    fn new(options: &Options) -> Self {
        let mut offsets = options.offsets.clone();
        while offsets.len() < options.max_extruders {
            offsets.push((0.0, 0.0));
        }

        let mut feedrate = options.speed_x.min(options.speed_y);
        if feedrate == 0.0 {
            feedrate = 2000.0;
        }

        State {
            pos: V3::default(),
            file_pos: 0,
            current_e: vec![0.0],
            total_e: vec![0.0],
            max_e: vec![0.0],
            total_volume: vec![0.0],
            max_volume: vec![0.0],
            volumetric_seen: false,
            volumetric_diameter: 0.0,
            extruder: 0,
            total_time: 0.0,
            relative_e: false,
            relative_mode: false,
            duplication_mode: false,
            scale: 1.0,
            firmware_retract_time: 0.0,
            firmware_retract_distance: 0.0,
            firmware_recover_time: 0.0,
            feedrate,
            offsets,
            print: MinMax::with_bed_z(options.bed_z),
            travel: MinMax::with_bed_z(options.bed_z),
            layers: Vec::new(),
            layer_z: None,
            filament_diameter: 0.0,
            peak: Peak {
                reference: V3 {
                    x: options.speed_x.abs(),
                    y: options.speed_y.abs(),
                    z: options.speed_z.abs(),
                },
                ..Peak::default()
            },
            options: options.clone(),
        }
    }

    fn finish(self) -> Outcome {
        let extrusion_volume = if self.volumetric_seen {
            // Every delta was converted at the diameter in effect, so the
            // volume total is the result of the file's own M200 commands.
            self.max_volume
                .iter()
                .map(|volume| volume / 1000.0)
                .collect()
        } else {
            // A purely linear file keeps the historical result: the volume of
            // the maximum extrusion length at the file's filament diameter.
            let area = filament_cross_section(self.filament_diameter);
            self.max_e
                .iter()
                .map(|amount| amount * area / 1000.0)
                .collect()
        };
        Outcome {
            total_time: self.total_time,
            extrusion_length: self.max_e,
            extrusion_volume,
            filament_diameter: self.filament_diameter,
            print: self.print,
            travel: self.travel,
            layers: self.layers,
            peak: self.peak,
        }
    }

    /// Interprets one line of valid UTF-8.
    fn process(&mut self, line: &[u8]) {
        let mut line = line;
        if let Some(index) = memchr(b';', line) {
            self.apply_comment(text(&line[index + 1..]).trim());
            line = &line[..index];
        }

        let Some(command) = parse_command(line) else {
            return;
        };

        match command {
            Command::G(0 | 1, _) => self.linear_move(line),
            Command::G(2, _) => self.arc_move(line, true),
            Command::G(3, _) => self.arc_move(line, false),
            Command::G(4, _) => {
                if let Some(seconds) = get_float(line, b'S') {
                    self.track_time(seconds / 60.0);
                }
                if let Some(milliseconds) = get_float(line, b'P') {
                    self.track_time(milliseconds / 60.0 / 1000.0);
                }
            }
            Command::G(10, _) => self.track_time(self.firmware_retract_time),
            Command::G(11, _) => self.track_time(self.firmware_recover_time),
            Command::G(20, _) => self.scale = 25.4,
            Command::G(21, _) => self.scale = 1.0,
            Command::G(28, _) => {
                let home_x = get_float(line, b'X').is_some() || has_axis_flag(line, 'X');
                let home_y = get_float(line, b'Y').is_some() || has_axis_flag(line, 'Y');
                let home_z = get_float(line, b'Z').is_some() || has_axis_flag(line, 'Z');
                if !home_x && !home_y && !home_z {
                    self.pos = V3::default();
                } else {
                    if home_x {
                        self.pos.x = 0.0;
                    }
                    if home_y {
                        self.pos.y = 0.0;
                    }
                    if home_z {
                        self.pos.z = 0.0;
                    }
                }
            }
            Command::G(90, _) => {
                self.relative_mode = false;
                if self.options.g90_extruder {
                    self.relative_e = false;
                }
            }
            Command::G(91, _) => {
                self.relative_mode = true;
                if self.options.g90_extruder {
                    self.relative_e = true;
                }
            }
            Command::G(92, _) => self.set_position(line),
            Command::M(82, _) => self.relative_e = false,
            Command::M(83, _) => self.relative_e = true,
            Command::M(200, _) => self.set_volumetric_diameter(line),
            Command::M(207, _) => {
                if let (Some(distance), Some(rate)) = (get_float(line, b'S'), get_float(line, b'F'))
                {
                    self.firmware_retract_time = if rate > 0.0 { distance / rate } else { 0.0 };
                    self.firmware_retract_distance = distance;
                }
            }
            Command::M(208, _) => {
                if let (Some(distance), Some(rate)) = (get_float(line, b'S'), get_float(line, b'F'))
                {
                    self.firmware_recover_time = if rate > 0.0 {
                        (self.firmware_retract_distance + distance) / rate
                    } else {
                        0.0
                    };
                }
            }
            Command::M(218, _) => self.set_tool_offset(line),
            Command::M(605, _) => {
                self.duplication_mode = matches!(get_int(line, b'S'), Some(2 | 4 | 5 | 6));
            }
            Command::Tool(tool) => self.select_tool(tool),
            _ => {}
        }

        self.track_command();
    }

    fn apply_comment(&mut self, comment: &str) {
        if comment.starts_with("filament_diameter") && comment.contains('=') {
            let value = comment
                .split_once('=')
                .map(|(_, value)| value.trim())
                .unwrap_or("");
            self.filament_diameter = parse_float(value)
                .or_else(|| value.split(',').next().map(str::trim).and_then(parse_float))
                .unwrap_or(0.0);
        } else if comment.starts_with("filament_diameter") && comment.contains(':') {
            let value = comment
                .split_once(':')
                .map(|(_, value)| value.trim())
                .unwrap_or("");
            self.filament_diameter = parse_float(value)
                .or_else(|| value.split(',').next().map(str::trim).and_then(parse_float))
                .unwrap_or(0.0);
        } else if comment.starts_with("CURA_PROFILE_STRING")
            || comment.starts_with("CURA_OCTO_PROFILE_STRING")
        {
            let prefix = if comment.starts_with("CURA_PROFILE_STRING") {
                "CURA_PROFILE_STRING:"
            } else {
                "CURA_OCTO_PROFILE_STRING:"
            };
            if let Some(value) = cura::cura_filament_diameter(comment, prefix) {
                self.filament_diameter = value.unwrap_or(0.0);
            }
        } else if comment.starts_with("filamentDiameter,") {
            let value = comment
                .split_once(',')
                .map(|(_, value)| value.trim())
                .unwrap_or("");
            self.filament_diameter = parse_float(value).unwrap_or(0.0);
        }
    }

    fn target_position(&self, x: Option<f64>, y: Option<f64>, z: Option<f64>) -> V3 {
        V3 {
            x: x.map(|value| value * self.scale)
                .unwrap_or(if self.relative_mode { 0.0 } else { self.pos.x }),
            y: y.map(|value| value * self.scale)
                .unwrap_or(if self.relative_mode { 0.0 } else { self.pos.y }),
            z: z.map(|value| value * self.scale)
                .unwrap_or(if self.relative_mode { 0.0 } else { self.pos.z }),
        }
    }

    fn apply_position(&mut self, target: V3) {
        self.pos = if self.relative_mode {
            V3 {
                x: self.pos.x + target.x,
                y: self.pos.y + target.y,
                z: self.pos.z + target.z,
            }
        } else {
            target
        };
    }

    fn extrude(&mut self, e: Option<f64>) -> f64 {
        let Some(value) = e else {
            return 0.0;
        };

        let delta = if self.relative_mode || self.relative_e {
            value
        } else {
            value - self.current_e[self.extruder]
        };
        // Update the tracked coordinate with the unbounded delta so absolute
        // extrusion (M82) does not drift from the commanded coordinate, and
        // clamp only what contributes to the extrusion totals.
        let bounded = delta.clamp(-MAX_EXTRUSION_DELTA, MAX_EXTRUSION_DELTA);

        // Without M200, E is a length in mm and the volume follows from the
        // filament diameter. With M200 D<d>, E is already a volume in mm³: it
        // is added to the totals as such and the length is derived from the
        // selected diameter, so the cross-section is not applied a second time.
        let (length, volume) = if self.volumetric_diameter > 0.0 {
            self.volumetric_seen = true;
            (
                bounded / filament_cross_section(self.volumetric_diameter),
                bounded,
            )
        } else {
            (
                bounded,
                bounded * filament_cross_section(self.filament_diameter),
            )
        };

        // Firmware duplication copies the first extruder's moves to all the
        // others, so the same delta applies to every one of them.
        let duplicate = self.extruder == 0 && self.current_e.len() > 1 && self.duplication_mode;
        let count = if duplicate { self.current_e.len() } else { 1 };
        for offset in 0..count {
            let index = if duplicate { offset } else { self.extruder };

            self.current_e[index] += delta;
            self.total_e[index] += length;
            if self.total_e[index] > self.max_e[index] {
                self.max_e[index] = self.total_e[index];
            }
            self.total_volume[index] += volume;
            if self.total_volume[index] > self.max_volume[index] {
                self.max_volume[index] = self.total_volume[index];
            }
        }

        length
    }

    fn set_volumetric_diameter(&mut self, line: &[u8]) {
        // D0 returns to linear extrusion, a positive D selects the filament
        // diameter E refers to as a volume. Without D the current mode and
        // diameter are kept. One diameter applies to all tools; per-tool M200
        // variants are not modeled.
        let Some(diameter) = get_float(line, b'D') else {
            return;
        };

        if diameter == 0.0 {
            self.volumetric_diameter = 0.0;
        } else if (MIN_VOLUMETRIC_DIAMETER..=MAX_VOLUMETRIC_DIAMETER).contains(&diameter) {
            self.volumetric_diameter = diameter;
        }
        // Out of range: ignored, the current mode and diameter are kept.
    }

    fn linear_move(&mut self, line: &[u8]) {
        let x = get_float(line, b'X');
        let y = get_float(line, b'Y');
        let z = get_float(line, b'Z');
        let e = get_float(line, b'E');
        let f = get_float(line, b'F');

        let is_move = x.is_some() || y.is_some() || z.is_some();
        let old = self.pos;
        let target = self.target_position(x, y, z);
        self.apply_position(target);

        if let Some(feedrate) = f {
            if feedrate != 0.0 {
                self.feedrate = feedrate;
            }
        }

        let e = self.extrude(e);

        if is_move {
            self.travel.record(old);
            self.travel.record(self.pos);
            if e > 0.0 {
                self.print.record(old);
                self.print.record(self.pos);
            }
        }

        let dx = old.x - self.pos.x;
        let dy = old.y - self.pos.y;
        let dz = old.z - self.pos.z;
        let length = (dx * dx + dy * dy + dz * dz).sqrt();
        self.peak
            .record_linear(dx, dy, dz, e, self.feedrate, length);
        let move_time = (length / self.feedrate).abs();
        let extrude_time = (e / self.feedrate).abs();

        // Process the layer before accounting the time, as Python does, so the
        // move into a new layer is attributed to that layer.
        if e != 0.0 {
            self.track_layer(self.pos, None);
        }
        self.track_time(move_time.max(extrude_time));
    }

    fn arc_move(&mut self, line: &[u8], clockwise: bool) {
        let x = get_float(line, b'X');
        let y = get_float(line, b'Y');
        let z = get_float(line, b'Z');
        let e = get_float(line, b'E');
        let i = get_float(line, b'I');
        let j = get_float(line, b'J');
        let r = get_float(line, b'R');
        let f = get_float(line, b'F');

        let is_move =
            x.is_some() || y.is_some() || z.is_some() || i.is_some() || j.is_some() || r.is_some();

        let old = self.pos;
        let target = self.target_position(x, y, z);
        self.apply_position(target);

        if let Some(feedrate) = f {
            if feedrate != 0.0 {
                self.feedrate = feedrate;
            }
        }

        let e = self.extrude(e);

        let i = i.unwrap_or(0.0);
        let j = j.unwrap_or(0.0);
        let radius = r.unwrap_or((i * i + j * j).sqrt());
        let center = V3 {
            x: old.x + i,
            y: old.y + j,
            z: old.z,
        };

        let mut start_angle = (old.y - center.y).atan2(old.x - center.x);
        let mut end_angle = (self.pos.y - center.y).atan2(self.pos.x - center.x);
        let mut arc_angle = end_angle - start_angle;

        if clockwise {
            std::mem::swap(&mut start_angle, &mut end_angle);
            arc_angle = -arc_angle;
        }
        if start_angle < 0.0 {
            start_angle += TAU;
        }
        if end_angle < 0.0 {
            end_angle += TAU;
        }
        if arc_angle < 0.0 {
            arc_angle += TAU;
        }

        let arc = ArcInfo {
            start: start_angle,
            end: end_angle,
            center,
            radius,
        };

        if is_move {
            self.travel.record(old);
            self.travel.record(self.pos);
            add_arc_bounds(&mut self.travel, arc);
            if e > 0.0 {
                self.print.record(old);
                self.print.record(self.pos);
                add_arc_bounds(&mut self.print, arc);
            }
        }

        let dz = old.z - self.pos.z;
        let arc_length = (dz * dz + (arc_angle * radius) * (arc_angle * radius)).sqrt();
        self.peak.record_arc(
            dz,
            e,
            self.feedrate,
            arc_length,
            start_angle,
            arc_angle,
            radius,
        );
        let move_time = (arc_length / self.feedrate).abs();
        let extrude_time = (e / self.feedrate).abs();

        if e != 0.0 {
            self.track_layer(self.pos, Some(arc));
        }
        self.track_time(move_time.max(extrude_time));
    }

    fn set_position(&mut self, line: &[u8]) {
        let x = get_float(line, b'X');
        let y = get_float(line, b'Y');
        let z = get_float(line, b'Z');
        let e = get_float(line, b'E');

        if e.is_none() && x.is_none() && y.is_none() && z.is_none() {
            self.current_e[self.extruder] = 0.0;
            self.pos = V3::default();
            return;
        }
        if let Some(e) = e {
            self.current_e[self.extruder] = e;
        }
        if let Some(x) = x {
            self.pos.x = x;
        }
        if let Some(y) = y {
            self.pos.y = y;
        }
        if let Some(z) = z {
            self.pos.z = z;
        }
    }

    fn set_tool_offset(&mut self, line: &[u8]) {
        let tool = get_int(line, b'T');
        let in_range = match tool {
            Some(tool) => tool >= 0 && (tool as usize) < self.options.max_extruders,
            None => true,
        };
        if !in_range {
            return;
        }

        let tool = tool.map(|tool| tool as usize).unwrap_or(self.extruder);
        let current = self.offsets[tool];
        let x = get_float(line, b'X').unwrap_or(current.0);
        let y = get_float(line, b'Y').unwrap_or(current.1);
        self.offsets[tool] = (x, y);

        if tool == self.extruder {
            self.change_tool_offset(current, (x, y));
        }
    }

    fn select_tool(&mut self, tool: u64) {
        if tool >= self.options.max_extruders as u64 {
            return;
        }
        let tool = tool as usize;
        if tool == self.extruder {
            return;
        }

        let old_offset = self
            .offsets
            .get(self.extruder)
            .copied()
            .unwrap_or((0.0, 0.0));
        let new_offset = self.offsets.get(tool).copied().unwrap_or((0.0, 0.0));
        self.change_tool_offset(old_offset, new_offset);
        self.extruder = tool;

        if self.current_e.len() <= tool {
            self.current_e.resize(tool + 1, 0.0);
        }
        if self.max_e.len() <= tool {
            self.max_e.resize(tool + 1, 0.0);
        }
        if self.total_e.len() <= tool {
            self.total_e.resize(tool + 1, 0.0);
        }
        if self.max_volume.len() <= tool {
            self.max_volume.resize(tool + 1, 0.0);
        }
        if self.total_volume.len() <= tool {
            self.total_volume.resize(tool + 1, 0.0);
        }
    }

    fn change_tool_offset(&mut self, old_offset: (f64, f64), new_offset: (f64, f64)) {
        self.pos.x -= old_offset.0;
        self.pos.y -= old_offset.1;
        self.pos.x += new_offset.0;
        self.pos.y += new_offset.1;
    }

    fn track_layer(&mut self, pos: V3, arc: Option<ArcInfo>) {
        if !self.options.incl_layers {
            return;
        }

        let new_layer = match self.layer_z {
            None => true,
            Some(z) => z != pos.z,
        };
        if new_layer {
            self.layer_z = Some(pos.z);
            self.layers.push(Layer {
                z: pos.z,
                commands: 1,
                minmax: MinMax::empty(),
                time: 0.0,
                filepos: self.file_pos,
            });
        }

        if let Some(layer) = self.layers.last_mut() {
            layer.minmax.record(pos);
            if let Some(arc) = arc {
                add_arc_bounds(&mut layer.minmax, arc);
            }
        }
    }

    fn track_time(&mut self, minutes: f64) {
        self.total_time += minutes;
        if let Some(layer) = self.layers.last_mut() {
            layer.time += minutes;
        }
    }

    fn track_command(&mut self) {
        if !self.options.incl_layers {
            return;
        }
        if let Some(layer) = self.layers.last_mut() {
            layer.commands += 1;
        }
    }
}

impl Peak {
    fn record(&mut self, vx: f64, vy: f64, vz: f64, ve: f64) {
        self.x = self.x.max(vx);
        self.y = self.y.max(vy);
        self.z = self.z.max(vz);
        self.e = self.e.max(ve);

        if (self.reference.x > 0.0 && vx > self.reference.x)
            || (self.reference.y > 0.0 && vy > self.reference.y)
            || (self.reference.z > 0.0 && vz > self.reference.z)
        {
            self.moves_above_reference += 1;
        }
    }

    fn record_linear(&mut self, dx: f64, dy: f64, dz: f64, e: f64, feedrate: f64, length: f64) {
        let speed = feedrate.abs();
        if length > 0.0 {
            self.record(
                dx.abs() / length * speed,
                dy.abs() / length * speed,
                dz.abs() / length * speed,
                e.abs() / length * speed,
            );
        } else {
            // No axis travel: a pure extruder move runs at F.
            let ve = if e != 0.0 { speed } else { 0.0 };
            self.record(0.0, 0.0, 0.0, ve);
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn record_arc(
        &mut self,
        dz: f64,
        e: f64,
        feedrate: f64,
        length: f64,
        start: f64,
        sweep: f64,
        radius: f64,
    ) {
        let speed = feedrate.abs();
        if length > 0.0 {
            let horizontal_speed = (sweep * radius) / length * speed;
            self.record(
                horizontal_speed * peak_abs_sin(start, sweep),
                horizontal_speed * peak_abs_cos(start, sweep),
                dz.abs() / length * speed,
                e.abs() / length * speed,
            );
        } else {
            let ve = if e != 0.0 { speed } else { 0.0 };
            self.record(0.0, 0.0, 0.0, ve);
        }
    }
}

/// The largest `abs(sin(angle))` over `[start, start + sweep]`.
///
/// Between two consecutive odd multiples of pi/2, `abs(sin)` is monotonic, so
/// the maximum is either 1.0 or the larger endpoint.
fn peak_abs_sin(start: f64, sweep: f64) -> f64 {
    let first = ((start - PI / 2.0) / PI).ceil() * PI + PI / 2.0;
    if first <= start + sweep {
        return 1.0;
    }
    start.sin().abs().max((start + sweep).sin().abs())
}

/// The counterpart of [`peak_abs_sin`] for `abs(cos(angle))`.
fn peak_abs_cos(start: f64, sweep: f64) -> f64 {
    let first = (start / PI).ceil() * PI;
    if first <= start + sweep {
        return 1.0;
    }
    start.cos().abs().max((start + sweep).cos().abs())
}

fn add_arc_bounds(box_: &mut MinMax, arc: ArcInfo) {
    let start_degrees = arc.start.to_degrees();
    let end_degrees = arc.end.to_degrees();

    if intersects_angle(start_degrees, end_degrees, 0.0) {
        box_.max.x = box_.max.x.max(arc.center.x + arc.radius);
    }
    if intersects_angle(start_degrees, end_degrees, 90.0) {
        box_.max.y = box_.max.y.max(arc.center.y + arc.radius);
    }
    if intersects_angle(start_degrees, end_degrees, 180.0) {
        box_.min.x = box_.min.x.min(arc.center.x - arc.radius);
    }
    if intersects_angle(start_degrees, end_degrees, 270.0) {
        box_.min.y = box_.min.y.min(arc.center.y - arc.radius);
    }
}

fn intersects_angle(start: f64, end: f64, angle: f64) -> bool {
    if end < start {
        angle >= start || angle <= end
    } else {
        start <= angle && angle <= end
    }
}
