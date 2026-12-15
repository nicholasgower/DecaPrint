//! Line-level parsing, mirroring `getCode`, `getCodeInt`, `getCodeFloat` and
//! `regex_command` from the Python interpreter.
//!
//! The Python helpers are deliberately quirky: `getCode` looks for the first
//! occurrence of the letter anywhere in the line and then reads up to the next
//! space (`" "`, not any whitespace). This module reproduces that so a line
//! that is ambiguous parses the same way in both implementations.

/// A command found at the start of a line, mirroring `regex_command`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Command {
    G(u64, Option<u64>),
    M(u64, Option<u64>),
    Tool(u64),
}

/// Parses the command at the start of a line.
///
/// Mirrors `^\s*(([GM]\d+)(\.(\d+))?|T(\d+))`. Returns `None` when the line
/// does not start with a command, exactly like `regex_command.search`.
pub fn parse_command(line: &str) -> Option<Command> {
    let rest = line.trim_start();
    let bytes = rest.as_bytes();
    let letter = *bytes.first()?;
    if !matches!(letter, b'G' | b'M' | b'T') {
        return None;
    }

    let mut index = 1;
    let digits_start = index;
    while index < bytes.len() && bytes[index].is_ascii_digit() {
        index += 1;
    }
    if index == digits_start {
        return None;
    }
    // A number too large for u64 cannot match any branch anyway; the Python
    // regex would match it and then compare the string, so treat it the same.
    let number: u64 = rest[digits_start..index].parse().unwrap_or(u64::MAX);

    let mut subcode = None;
    if letter != b'T' && index < bytes.len() && bytes[index] == b'.' {
        let sub_start = index + 1;
        let mut sub_end = sub_start;
        while sub_end < bytes.len() && bytes[sub_end].is_ascii_digit() {
            sub_end += 1;
        }
        if sub_end > sub_start {
            subcode = rest[sub_start..sub_end].parse().ok();
        }
    }

    Some(match letter {
        b'G' => Command::G(number, subcode),
        b'M' => Command::M(number, subcode),
        _ => Command::Tool(number),
    })
}

/// Mirrors `getCodeFloat`.
pub fn get_float(line: &str, code: char) -> Option<f64> {
    let value = code_slice(line, code)?;
    parse_float(value)
}

/// Mirrors `getCodeInt`.
pub fn get_int(line: &str, code: char) -> Option<i32> {
    let value = code_slice(line, code)?;
    parse_int(value)
}

fn code_slice(line: &str, code: char) -> Option<&str> {
    let index = line.find(code)?;
    let start = index + code.len_utf8();
    let end = line[start..]
        .find(' ')
        .map(|offset| start + offset)
        .unwrap_or(line.len());
    if start >= end {
        return None;
    }
    Some(&line[start..end])
}

/// `float(value)` with the same accept/reject set the interpreter needs.
///
/// Differences that matter in practice: Python accepts underscores between
/// digits (`1_000`) and rejects non-finite results, which the caller relies on
/// (`G1 Xinf` is not a coordinate). Rust parses `"nan"` and `"inf"` as well, so
/// both are rejected explicitly.
pub fn parse_float(value: &str) -> Option<f64> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return None;
    }
    let cleaned;
    let text = if trimmed.contains('_') {
        cleaned = trimmed.replace('_', "");
        cleaned.as_str()
    } else {
        trimmed
    };
    let parsed: f64 = text.parse().ok()?;
    if parsed.is_finite() {
        Some(parsed)
    } else {
        None
    }
}

fn parse_int(value: &str) -> Option<i32> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return None;
    }
    let cleaned;
    let text = if trimmed.contains('_') {
        cleaned = trimmed.replace('_', "");
        cleaned.as_str()
    } else {
        trimmed
    };
    text.parse().ok()
}

/// Mirrors `_hasAxisFlag`: a bare axis letter as a whitespace separated token.
pub fn has_axis_flag(line: &str, axis: char) -> bool {
    line.to_uppercase().split_whitespace().any(|token| {
        let mut chars = token.chars();
        chars.next() == Some(axis) && chars.next().is_none()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_commands() {
        assert_eq!(parse_command("G1 X1"), Some(Command::G(1, None)));
        assert_eq!(parse_command("  g1 X1"), None);
        assert_eq!(parse_command("G01 X1"), Some(Command::G(1, None)));
        assert_eq!(parse_command("G28.1"), Some(Command::G(28, Some(1))));
        assert_eq!(parse_command("M117 Done"), Some(Command::M(117, None)));
        assert_eq!(parse_command("M200 D1.75"), Some(Command::M(200, None)));
        assert_eq!(parse_command("T0"), Some(Command::Tool(0)));
        assert_eq!(parse_command("this is not gcode"), None);
        assert_eq!(parse_command("; G1 X1"), None);
        assert_eq!(parse_command("G"), None);
        assert_eq!(parse_command(""), None);
    }

    #[test]
    fn parses_floats_like_python() {
        assert_eq!(get_float("G1 X1.5 Y2", 'X'), Some(1.5));
        assert_eq!(get_float("G1 X-3.25", 'X'), Some(-3.25));
        assert_eq!(get_float("G1 X", 'X'), None);
        assert_eq!(get_float("G1", 'X'), None);
        assert_eq!(get_float("G1 Xnan", 'X'), None);
        assert_eq!(get_float("G1 Xinf", 'X'), None);
        assert_eq!(get_float("G1 X1_000", 'X'), Some(1000.0));
        assert_eq!(get_float("G1 X+1.5", 'X'), Some(1.5));
        assert_eq!(get_float("M200 D1.75", 'D'), Some(1.75));
        assert_eq!(get_float("M200", 'D'), None);
    }

    #[test]
    fn parses_ints_like_python() {
        assert_eq!(get_int("M218 T3 X1", 'T'), Some(3));
        assert_eq!(get_int("M218 T-1", 'T'), Some(-1));
        assert_eq!(get_int("M218 T", 'T'), None);
        assert_eq!(get_int("M218 T3.0", 'T'), None);
    }

    #[test]
    fn axis_flags_are_whole_tokens() {
        assert!(has_axis_flag("G28 Z", 'Z'));
        assert!(!has_axis_flag("G28 Z0", 'Z'));
        assert!(!has_axis_flag("G28 XYZ", 'X'));
    }
}
