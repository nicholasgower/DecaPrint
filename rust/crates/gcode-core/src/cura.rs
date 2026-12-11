//! Cura profile string handling, mirroring `_parseCuraProfileString`.

use base64::Engine;

use crate::parse::parse_float;

/// Upper bound for a decompressed Cura profile string. Real ones are a few
/// kilobytes; anything larger is treated as hostile.
const MAX_PROFILE_BYTES: usize = 1 << 20;

/// Reads `filament_diameter` out of a Cura profile comment.
///
/// The comment is everything after the `;`, already stripped. `prefix` includes
/// the trailing colon, as in the Python implementation.
///
/// Returns `None` when the payload cannot be decoded or the key is absent,
/// `Some(None)` when the key is present but its value is not a float (Python
/// sets the diameter to `0.0` in that case), and `Some(Some(value))` otherwise.
pub fn cura_filament_diameter(comment: &str, prefix: &str) -> Option<Option<f64>> {
    let encoded = comment.get(prefix.len()..)?;

    // Python's base64 decoder ignores characters outside the alphabet, so a
    // trailing newline or space does not break it.
    let filtered: String = encoded
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '/' | '='))
        .collect();
    let decoded = base64::engine::general_purpose::STANDARD
        .decode(filtered)
        .ok()?;
    // Untrusted input: a crafted comment could hold a decompression bomb.
    // Python's zlib.decompress is unbounded; the native path caps the output.
    let inflated =
        miniz_oxide::inflate::decompress_to_vec_zlib_with_limit(&decoded, MAX_PROFILE_BYTES)
            .ok()?;

    let mut found = false;
    let mut value = None;
    for part in inflated.split(|byte| *byte == 0x08) {
        let Some(separator) = part.iter().position(|byte| *byte == b'=') else {
            continue;
        };
        if &part[..separator] == b"filament_diameter" {
            found = true;
            value = std::str::from_utf8(&part[separator + 1..])
                .ok()
                .and_then(parse_float);
        }
    }

    if found {
        Some(value)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn profile(payload: &str) -> String {
        use base64::engine::general_purpose::STANDARD;
        let compressed = miniz_oxide::deflate::compress_to_vec_zlib(payload.as_bytes(), 6);
        format!("CURA_PROFILE_STRING:{}", STANDARD.encode(compressed))
    }

    #[test]
    fn reads_filament_diameter() {
        let comment = profile("filament_diameter=1.75\x08other=value");
        assert_eq!(
            cura_filament_diameter(&comment, "CURA_PROFILE_STRING:"),
            Some(Some(1.75))
        );
    }

    #[test]
    fn missing_key_or_bad_payload_is_none() {
        let comment = profile("other=value");
        assert_eq!(
            cura_filament_diameter(&comment, "CURA_PROFILE_STRING:"),
            None
        );
        assert_eq!(
            cura_filament_diameter("CURA_PROFILE_STRING:!!!", "CURA_PROFILE_STRING:"),
            None
        );
    }

    #[test]
    fn unparseable_value_is_some_none() {
        let comment = profile("filament_diameter=nope\x08other=value");
        assert_eq!(
            cura_filament_diameter(&comment, "CURA_PROFILE_STRING:"),
            Some(None)
        );
    }

    #[test]
    fn decompression_bomb_is_rejected() {
        // 2 MiB of compressible data against the 1 MiB cap.
        let payload = "a".repeat(2 * 1024 * 1024);
        let comment = profile(&payload);
        assert_eq!(
            cura_filament_diameter(&comment, "CURA_PROFILE_STRING:"),
            None
        );
    }
}
