//! Line-level parsing, mirroring `getCode`, `getCodeInt`, `getCodeFloat` and
//! `regex_command` from the Python interpreter.
//!
//! The Python helpers are deliberately quirky: `getCode` looks for the first
//! occurrence of the letter anywhere in the line and then reads up to the next
//! space (`" "`, not any whitespace). This module reproduces that so a line
//! that is ambiguous parses the same way in both implementations.
//!
//! Lines are UTF-8 bytes, because everything this module looks for is ASCII.

use std::borrow::Cow;

use memchr::memchr;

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
pub fn parse_command(line: &[u8]) -> Option<Command> {
    let rest = trim_start(line);
    let letter = *rest.first()?;
    if !matches!(letter, b'G' | b'M' | b'T') {
        return None;
    }

    // A number too large for u64 cannot match any branch anyway; the Python
    // regex would match it and then compare the string, so treat it the same.
    let (digits, number) = leading_number(&rest[1..])?;
    let number = number.unwrap_or(u64::MAX);

    let mut subcode = None;
    if letter != b'T' {
        if let Some((b'.', fraction)) = rest[1 + digits..].split_first() {
            subcode = leading_number(fraction).and_then(|(_, number)| number);
        }
    }

    Some(match letter {
        b'G' => Command::G(number, subcode),
        b'M' => Command::M(number, subcode),
        _ => Command::Tool(number),
    })
}

/// The number of digits `text` starts with and their value, `None` when it does
/// not fit. Returns `None` when there is no digit at all.
fn leading_number(text: &[u8]) -> Option<(usize, Option<u64>)> {
    let digits = text.iter().take_while(|byte| byte.is_ascii_digit()).count();
    if digits == 0 {
        return None;
    }
    let number = text[..digits].iter().try_fold(0u64, |number, byte| {
        number.checked_mul(10)?.checked_add(u64::from(byte - b'0'))
    });
    Some((digits, number))
}

/// `str::trim_start` on bytes. Almost every line starts with its command, so
/// only a line that starts with something else is looked at as text.
fn trim_start(line: &[u8]) -> &[u8] {
    match line.first() {
        Some(byte) if byte.is_ascii_graphic() => line,
        _ => text(line).trim_start().as_bytes(),
    }
}

/// The text of a slice of a line.
///
/// The reader only passes on valid UTF-8, and slices are cut next to ASCII
/// characters, so this never takes the fallback.
pub(crate) fn text(bytes: &[u8]) -> &str {
    std::str::from_utf8(bytes).unwrap_or_default()
}

/// Mirrors `getCodeFloat`.
pub fn get_float(line: &[u8], code: u8) -> Option<f64> {
    let value = code_slice(line, code)?;
    short_decimal(value.trim_ascii_end()).or_else(|| parse_float(text(value)))
}

/// Most digits a number may have to be converted by [`short_decimal`].
const SHORT_DIGITS: usize = 15;

const POWERS_OF_TEN: [f64; SHORT_DIGITS + 1] = [
    1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15,
];

/// Converts a plain decimal such as `-12.345`, which is what slicers write, and
/// returns `None` for everything else, including text that is no number.
///
/// Converting numbers is most of the work of an analysis. With at most 15 digits
/// both the digits and the power of ten are exact in an `f64`, so the division
/// is the only rounding and the result is the one `str::parse` returns.
fn short_decimal(value: &[u8]) -> Option<f64> {
    let (negative, digits) = match value.split_first()? {
        (b'-', rest) => (true, rest),
        _ => (false, value),
    };
    // One more byte than digits, for the decimal point.
    if digits.len() > SHORT_DIGITS + 1 {
        return None;
    }

    let mut number: u64 = 0;
    let mut count = 0;
    let mut point = None;
    for byte in digits {
        match byte {
            b'0'..=b'9' => {
                number = number * 10 + u64::from(byte - b'0');
                count += 1;
            }
            b'.' if point.is_none() => point = Some(count),
            _ => return None,
        }
    }
    if count == 0 || count > SHORT_DIGITS {
        return None;
    }

    let decimals = count - point.unwrap_or(count);
    let parsed = number as f64 / POWERS_OF_TEN[decimals];
    Some(if negative { -parsed } else { parsed })
}

/// Mirrors `getCodeInt`.
pub fn get_int(line: &[u8], code: u8) -> Option<i32> {
    parse_int(text(code_slice(line, code)?))
}

fn code_slice(line: &[u8], code: u8) -> Option<&[u8]> {
    let rest = &line[memchr(code, line)? + 1..];
    let value = &rest[..memchr(b' ', rest).unwrap_or(rest.len())];
    (!value.is_empty()).then_some(value)
}

/// `float(value)` with the same accept/reject set the interpreter needs.
///
/// Differences that matter in practice: Python accepts underscores between
/// digits (`1_000`) and rejects non-finite results, which the caller relies on
/// (`G1 Xinf` is not a coordinate). Rust parses `"nan"` and `"inf"` as well, so
/// both are rejected explicitly.
pub fn parse_float(value: &str) -> Option<f64> {
    let parsed: f64 = without_underscores(value.trim()).parse().ok()?;
    parsed.is_finite().then_some(parsed)
}

fn parse_int(value: &str) -> Option<i32> {
    without_underscores(value.trim()).parse().ok()
}

fn without_underscores(value: &str) -> Cow<'_, str> {
    if memchr(b'_', value.as_bytes()).is_some() {
        Cow::Owned(value.replace('_', ""))
    } else {
        Cow::Borrowed(value)
    }
}

/// Mirrors `_hasAxisFlag`: a bare axis letter as a whitespace separated token.
pub fn has_axis_flag(line: &[u8], axis: char) -> bool {
    text(line).to_uppercase().split_whitespace().any(|token| {
        let mut chars = token.chars();
        chars.next() == Some(axis) && chars.next().is_none()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_commands() {
        assert_eq!(parse_command(b"G1 X1"), Some(Command::G(1, None)));
        assert_eq!(parse_command(b"  g1 X1"), None);
        assert_eq!(parse_command(b"G01 X1"), Some(Command::G(1, None)));
        assert_eq!(parse_command(b"G28.1"), Some(Command::G(28, Some(1))));
        assert_eq!(parse_command(b"M117 Done"), Some(Command::M(117, None)));
        assert_eq!(parse_command(b"M200 D1.75"), Some(Command::M(200, None)));
        assert_eq!(parse_command(b"T0"), Some(Command::Tool(0)));
        assert_eq!(parse_command(b"this is not gcode"), None);
        assert_eq!(parse_command(b"; G1 X1"), None);
        assert_eq!(parse_command(b"G"), None);
        assert_eq!(parse_command(b""), None);
    }

    #[test]
    fn parses_floats_like_python() {
        assert_eq!(get_float(b"G1 X1.5 Y2", b'X'), Some(1.5));
        assert_eq!(get_float(b"G1 X-3.25", b'X'), Some(-3.25));
        assert_eq!(get_float(b"G1 X", b'X'), None);
        assert_eq!(get_float(b"G1", b'X'), None);
        assert_eq!(get_float(b"G1 Xnan", b'X'), None);
        assert_eq!(get_float(b"G1 Xinf", b'X'), None);
        assert_eq!(get_float(b"G1 X1_000", b'X'), Some(1000.0));
        assert_eq!(get_float(b"G1 X+1.5", b'X'), Some(1.5));
        assert_eq!(get_float(b"M200 D1.75", b'D'), Some(1.75));
        assert_eq!(get_float(b"M200", b'D'), None);
    }

    #[test]
    fn short_decimals_are_bit_identical_to_the_standard_parser() {
        let mut seed: u64 = 494;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            seed >> 11
        };
        for _ in 0..200_000 {
            let digits = 1 + (next() % 15) as u32;
            let number = next() % 10u64.pow(digits);
            let mut value = format!("{number:0width$}", width = digits as usize);
            value.insert((next() % (u64::from(digits) + 1)) as usize, '.');
            if next() % 2 == 0 {
                value.insert(0, '-');
            }
            let expected: f64 = value.parse().unwrap();
            let actual = short_decimal(value.as_bytes()).unwrap();
            assert_eq!(actual.to_bits(), expected.to_bits(), "{value}");
        }
    }

    #[test]
    fn only_plain_short_decimals_take_the_short_path() {
        assert_eq!(
            short_decimal(b"-0").map(f64::to_bits),
            Some((-0.0f64).to_bits())
        );
        assert_eq!(short_decimal(b"123456789012345"), Some(123456789012345.0));
        for value in [
            "",
            "-",
            ".",
            "-.",
            "1.2.3",
            "+1",
            "--1",
            "1e3",
            "1_0",
            "inf",
            " 1",
            "1-",
            "1234567890123456",
        ] {
            assert_eq!(short_decimal(value.as_bytes()), None, "{value}");
        }
        assert_eq!(get_float(b"G1 X+1.5", b'X'), Some(1.5));
        assert_eq!(get_float(b"G1 X1e3\r\n", b'X'), Some(1000.0));
        assert_eq!(get_float(b"G1 X1.2.3", b'X'), None);
        assert_eq!(
            get_float(b"G1 X0.12345678901234567890", b'X'),
            Some(0.123_456_789_012_345_68)
        );
    }

    #[test]
    fn non_ascii_text_parses_like_ascii() {
        let line = "\u{a0}G1 X1.5\u{a0} Y2 \u{e9}".as_bytes();
        assert_eq!(parse_command(line), Some(Command::G(1, None)));
        assert_eq!(get_float(line, b'X'), Some(1.5));
        assert_eq!(get_float("G1 X\u{e9}1".as_bytes(), b'X'), None);
    }

    #[test]
    fn numbers_that_do_not_fit_match_no_command() {
        let line = b"T99999999999999999999999";
        assert_eq!(parse_command(line), Some(Command::Tool(u64::MAX)));
        assert_eq!(
            parse_command(b"G1.99999999999999999999999"),
            Some(Command::G(1, None))
        );
    }

    #[test]
    fn parses_ints_like_python() {
        assert_eq!(get_int(b"M218 T3 X1", b'T'), Some(3));
        assert_eq!(get_int(b"M218 T-1", b'T'), Some(-1));
        assert_eq!(get_int(b"M218 T", b'T'), None);
        assert_eq!(get_int(b"M218 T3.0", b'T'), None);
    }

    #[test]
    fn axis_flags_are_whole_tokens() {
        assert!(has_axis_flag(b"G28 Z", 'Z'));
        assert!(!has_axis_flag(b"G28 Z0", 'Z'));
        assert!(!has_axis_flag(b"G28 XYZ", 'X'));
    }
}
