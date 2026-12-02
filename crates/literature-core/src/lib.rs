use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;

pub mod dataset;

pub const PROCESSING_VERSION: &str = "0.1.0";
pub const TOKENIZER: &str = "unicode-whitespace-v1";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Segment {
    pub id: String,
    pub book_id: String,
    pub parent_id: Option<String>,
    pub kind: String,
    pub ordinal: usize,
    pub source_byte_start: usize,
    pub source_byte_end: usize,
    pub normalized_text_start: usize,
    pub normalized_text_end: usize,
    pub token_start: usize,
    pub token_end: usize,
    pub relative_position_ppm: u32,
    pub text_sha256: String,
    pub segmentation_method: String,
    pub processing_version: String,
    pub text: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProcessedBook {
    pub book_id: String,
    pub source_sha256: String,
    pub byte_length: usize,
    pub tokenizer: String,
    pub segments: Vec<Segment>,
}

fn digest(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    Sha256::digest(bytes)
        .iter()
        .flat_map(|byte| {
            [
                HEX[(byte >> 4) as usize] as char,
                HEX[(byte & 15) as usize] as char,
            ]
        })
        .collect()
}

fn stable_id(book_id: &str, kind: &str, start: usize, end: usize) -> String {
    let input = format!("{book_id}\0{kind}\0{start}\0{end}");
    digest(input.as_bytes())[..24].to_string()
}

fn position_ppm(byte_start: usize, byte_len: usize) -> u32 {
    if byte_len == 0 {
        0
    } else {
        ((byte_start as u128 * 1_000_000) / byte_len as u128) as u32
    }
}

/// Deterministically segments UTF-8 source text. Offsets are half-open byte ranges in the
/// immutable input. Normalized offsets intentionally equal source offsets in this version.
pub fn process_text(book_id: &str, text: &str) -> ProcessedBook {
    let mut ranges = Vec::new();
    let mut paragraph_start = 0;
    let mut cursor = 0;
    for line in text.split_inclusive('\n') {
        if line.trim().is_empty() {
            if paragraph_start < cursor {
                ranges.push((paragraph_start, cursor));
            }
            paragraph_start = cursor + line.len();
        }
        cursor += line.len();
    }
    if paragraph_start < text.len() {
        ranges.push((paragraph_start, text.len()));
    }
    if ranges.is_empty() && !text.is_empty() {
        ranges.push((0, text.len()));
    }

    let paragraphs: Vec<Segment> = ranges
        .par_iter()
        .enumerate()
        .map(|(ordinal, (start, end))| {
            let slice = &text[*start..*end];
            let id = stable_id(book_id, "paragraph", *start, *end);
            let token_count = slice.split_whitespace().count();
            Segment {
                id,
                book_id: book_id.to_owned(),
                parent_id: None,
                kind: "paragraph".into(),
                ordinal,
                source_byte_start: *start,
                source_byte_end: *end,
                normalized_text_start: *start,
                normalized_text_end: *end,
                token_start: 0,
                token_end: token_count,
                relative_position_ppm: position_ppm(*start, text.len()),
                text_sha256: digest(slice.as_bytes()),
                segmentation_method: "blank-line-fallback-v1".into(),
                processing_version: PROCESSING_VERSION.into(),
                text: slice.to_owned(),
            }
        })
        .collect();
    let mut segments: Vec<Segment> = Vec::with_capacity(paragraphs.len() * 2);
    let mut global_token = 0usize;
    for mut paragraph in paragraphs {
        paragraph.token_start = global_token;
        global_token += paragraph.token_end;
        paragraph.token_end = global_token;
        let parent = paragraph.id.clone();
        let start = paragraph.source_byte_start;
        let bytes = paragraph.text.as_bytes();
        let mut sentence_start = 0usize;
        let mut local_token = paragraph.token_start;
        let mut sentence_ordinal = 0usize;
        for (i, ch) in paragraph.text.char_indices() {
            let is_end = matches!(ch, '.' | '!' | '?')
                && (i + ch.len_utf8() == bytes.len()
                    || bytes[i + ch.len_utf8()].is_ascii_whitespace());
            if is_end || i + ch.len_utf8() == bytes.len() {
                let end = i + ch.len_utf8();
                let raw = &paragraph.text[sentence_start..end];
                if !raw.trim().is_empty() {
                    let trim_left = raw.len() - raw.trim_start().len();
                    let trim_right = raw.trim_end().len();
                    let s = sentence_start + trim_left;
                    let e = sentence_start + trim_right;
                    let sentence_text = &paragraph.text[s..e];
                    let count = sentence_text.split_whitespace().count();
                    segments.push(Segment {
                        id: stable_id(book_id, "sentence", start + s, start + e),
                        book_id: book_id.to_owned(),
                        parent_id: Some(parent.clone()),
                        kind: "sentence".into(),
                        ordinal: sentence_ordinal,
                        source_byte_start: start + s,
                        source_byte_end: start + e,
                        normalized_text_start: start + s,
                        normalized_text_end: start + e,
                        token_start: local_token,
                        token_end: local_token + count,
                        relative_position_ppm: position_ppm(start + s, text.len()),
                        text_sha256: digest(sentence_text.as_bytes()),
                        segmentation_method: "punctuation-sentence-v1".into(),
                        processing_version: PROCESSING_VERSION.into(),
                        text: sentence_text.to_owned(),
                    });
                    sentence_ordinal += 1;
                    local_token += count;
                }
                sentence_start = end;
            }
        }
        segments.push(paragraph);
    }
    segments.sort_by_key(|s| {
        (
            s.source_byte_start,
            if s.kind == "paragraph" { 0 } else { 1 },
        )
    });
    ProcessedBook {
        book_id: book_id.to_owned(),
        source_sha256: digest(text.as_bytes()),
        byte_length: text.len(),
        tokenizer: TOKENIZER.into(),
        segments,
    }
}

pub fn process_file(book_id: &str, input: &Path, output: &Path) -> Result<ProcessedBook, String> {
    let bytes = fs::read(input).map_err(|e| format!("read {}: {e}", input.display()))?;
    let text = String::from_utf8(bytes).map_err(|e| format!("source is not valid UTF-8: {e}"))?;
    let book = process_text(book_id, &text);
    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("create output directory: {e}"))?;
    }
    let json = serde_json::to_vec_pretty(&book).map_err(|e| format!("serialize: {e}"))?;
    let temp = output.with_extension("json.tmp");
    fs::write(&temp, json).map_err(|e| format!("write {}: {e}", temp.display()))?;
    fs::rename(&temp, output).map_err(|e| format!("finalize {}: {e}", output.display()))?;
    Ok(book)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preserves_utf8_source_offsets_and_stable_ids() {
        let input = "A café.\n\n彼女は言った！";
        let first = process_text("book-1", input);
        let second = process_text("book-1", input);
        assert_eq!(first, second);
        for segment in &first.segments {
            assert_eq!(
                segment.text,
                input
                    .get(segment.source_byte_start..segment.source_byte_end)
                    .unwrap()
            );
        }
        assert!(
            first
                .segments
                .iter()
                .any(|s| s.kind == "sentence" && s.text == "A café.")
        );
    }
    #[test]
    fn empty_text_is_valid_and_has_no_segments() {
        assert!(process_text("empty", "").segments.is_empty());
    }
}
