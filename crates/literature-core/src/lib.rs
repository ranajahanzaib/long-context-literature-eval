use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::ErrorKind;
use std::path::Path;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

pub mod dataset;
pub mod parquet_export;
mod structure;

pub use structure::{
    BoilerplateSpan, NormalizationMap, NormalizationSpan, normalize_text, process_text,
};

pub const PROCESSING_VERSION: &str = "0.2.0";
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
    #[serde(default)]
    pub source_char_start: usize,
    #[serde(default)]
    pub source_char_end: usize,
    /// Half-open UTF-8 byte offsets in the normalized text.
    pub normalized_text_start: usize,
    pub normalized_text_end: usize,
    #[serde(default)]
    pub normalized_char_start: usize,
    #[serde(default)]
    pub normalized_char_end: usize,
    pub token_start: usize,
    pub token_end: usize,
    pub relative_position_ppm: u32,
    pub text_sha256: String,
    pub segmentation_method: String,
    pub processing_version: String,
    /// Exact source text, including original line endings.
    pub text: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProcessedBook {
    pub book_id: String,
    pub source_sha256: String,
    pub byte_length: usize,
    pub tokenizer: String,
    #[serde(default)]
    pub normalization: NormalizationMap,
    #[serde(default)]
    pub boilerplate: Vec<BoilerplateSpan>,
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

// Create a new temporary file without overwriting any existing source or output.
pub(crate) fn temporary_output(output: &Path) -> Result<(PathBuf, File), String> {
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    loop {
        let mut name = output.as_os_str().to_os_string();
        name.push(format!(
            ".{}.{}.tmp",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::Relaxed)
        ));
        let path = PathBuf::from(name);
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(file) => return Ok((path, file)),
            Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(format!("create {}: {error}", path.display())),
        }
    }
}

pub fn same_existing_path(first: &Path, second: &Path) -> bool {
    matches!((fs::canonicalize(first), fs::canonicalize(second)), (Ok(a), Ok(b)) if a == b)
}

pub fn process_file(book_id: &str, input: &Path, output: &Path) -> Result<ProcessedBook, String> {
    if same_existing_path(input, output) {
        return Err("source and output must be different files".into());
    }
    let bytes = fs::read(input).map_err(|e| format!("read {}: {e}", input.display()))?;
    let text = String::from_utf8(bytes).map_err(|e| format!("source is not valid UTF-8: {e}"))?;
    let book = process_text(book_id, &text);
    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("create output directory: {e}"))?;
    }
    let json = serde_json::to_vec_pretty(&book).map_err(|e| format!("serialize: {e}"))?;
    let (temp, mut file) = temporary_output(output)?;
    let result = (|| {
        use std::io::Write;
        file.write_all(&json)
            .map_err(|e| format!("write {}: {e}", temp.display()))?;
        drop(file);
        fs::rename(&temp, output).map_err(|e| format!("finalize {}: {e}", output.display()))
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temp);
    }
    result?;
    Ok(book)
}
