use base64::Engine;
use md5::{Digest, Md5};
use reqwest::blocking::{Client, Response};
use reqwest::header::{CONTENT_RANGE, RANGE};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::Path;
use std::time::Duration;

const OBJECTS_API: &str = "https://storage.googleapis.com/storage/v1/b/deepmind-gutenberg/o";
const BUCKET: &str = "deepmind-gutenberg";
const METADATA_URL: &str =
    "https://raw.githubusercontent.com/google-deepmind/pg19/master/metadata.csv";
const PAGE_SIZE: &str = "1000";

#[derive(Debug, Clone, Copy, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Split {
    Train,
    Validation,
    Test,
}

impl Split {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "train" => Ok(Self::Train),
            "validation" => Ok(Self::Validation),
            "test" => Ok(Self::Test),
            _ => Err(format!(
                "unsupported PG-19 split {value:?}; choose train, validation, or test"
            )),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Train => "train",
            Self::Validation => "validation",
            Self::Test => "test",
        }
    }

    pub fn expected_books(self) -> usize {
        match self {
            Self::Train => 28_602,
            Self::Validation => 50,
            Self::Test => 100,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GcsObject {
    pub name: String,
    pub size: String,
    pub md5_hash: String,
    pub generation: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct ObjectPage {
    items: Option<Vec<GcsObject>>,
    next_page_token: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadEntry {
    pub book_id: String,
    pub object_name: String,
    pub generation: String,
    pub expected_bytes: u64,
    pub md5_base64: String,
    pub local_file: String,
    pub status: String,
    pub metadata: BookMetadata,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BookMetadata {
    pub title: String,
    pub publication_year: Option<i32>,
    pub gutenberg_url: String,
}

pub fn parse_metadata(bytes: &[u8]) -> Result<HashMap<String, BookMetadata>, String> {
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(false)
        .flexible(false)
        .from_reader(bytes);
    let mut records = HashMap::new();
    for (row_index, row) in reader.records().enumerate() {
        let row =
            row.map_err(|error| format!("parse metadata CSV row {}: {error}", row_index + 1))?;
        if row.len() != 4 {
            return Err(format!(
                "metadata row {} must have four columns",
                row_index + 1
            ));
        }
        let id = row.get(0).unwrap_or_default().trim();
        let title = row.get(1).unwrap_or_default().trim();
        let year_text = row.get(2).unwrap_or_default().trim();
        let url = row.get(3).unwrap_or_default().trim();
        if id.is_empty() || !id.bytes().all(|byte| byte.is_ascii_digit()) || title.is_empty() {
            return Err(format!(
                "metadata row {} has an invalid book ID or title",
                row_index + 1
            ));
        }
        let publication_year = if year_text.is_empty() {
            None
        } else {
            Some(year_text.parse::<i32>().map_err(|error| {
                format!("metadata row {} has invalid year: {error}", row_index + 1)
            })?)
        };
        if !url.starts_with("http://www.gutenberg.org/ebooks/")
            && !url.starts_with("https://www.gutenberg.org/ebooks/")
        {
            return Err(format!(
                "metadata row {} has an unexpected Gutenberg URL",
                row_index + 1
            ));
        }
        let metadata = BookMetadata {
            title: title.to_owned(),
            publication_year,
            gutenberg_url: url.to_owned(),
        };
        if records.insert(id.to_owned(), metadata).is_some() {
            return Err(format!("metadata contains duplicate book ID {id}"));
        }
    }
    if records.is_empty() {
        return Err("metadata CSV contains no book records".into());
    }
    Ok(records)
}

#[derive(Debug, Serialize, Deserialize)]
pub struct DownloadManifest {
    pub dataset: String,
    pub split: Split,
    pub upstream_revision: String,
    pub expected_split_books: usize,
    pub selected_books: usize,
    pub complete_split: bool,
    pub metadata_source: String,
    pub metadata_sha256: String,
    pub books: Vec<DownloadEntry>,
    pub duplicate_content_groups: Vec<Vec<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessedEntry {
    pub book_id: String,
    pub source_generation: String,
    pub source_md5_base64: String,
    pub source_bytes: u64,
    pub source_sha256: String,
    pub processed_file: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parquet_file: Option<String>,
    pub segment_count: usize,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ProcessingManifest {
    pub dataset: String,
    pub split: Split,
    pub upstream_revision: String,
    pub processing_version: String,
    pub tokenizer: String,
    pub expected_split_books: usize,
    pub selected_books: usize,
    pub complete_split: bool,
    pub books: Vec<ProcessedEntry>,
}

fn http_client() -> Result<Client, String> {
    Client::builder()
        .connect_timeout(Duration::from_secs(15))
        .timeout(Duration::from_secs(900))
        .user_agent(concat!(
            "literature-intelligence-observatory/",
            env!("CARGO_PKG_VERSION")
        ))
        .build()
        .map_err(|error| format!("initialize HTTP client: {error}"))
}

pub fn list_split_objects(client: &Client, split: Split) -> Result<Vec<GcsObject>, String> {
    let mut page_token: Option<String> = None;
    let mut objects = Vec::new();
    loop {
        let mut request = client.get(OBJECTS_API).query(&[
            ("prefix", format!("{}/", split.as_str())),
            ("maxResults", PAGE_SIZE.to_owned()),
        ]);
        if let Some(token) = &page_token {
            request = request.query(&[("pageToken", token)]);
        }
        let page: ObjectPage = request
            .send()
            .and_then(Response::error_for_status)
            .map_err(|error| format!("list PG-19 {} objects: {error}", split.as_str()))?
            .json()
            .map_err(|error| format!("parse PG-19 object listing: {error}"))?;
        for object in page.items.unwrap_or_default() {
            let prefix = format!("{}/", split.as_str());
            let Some(stem) = object
                .name
                .strip_prefix(&prefix)
                .and_then(|name| name.strip_suffix(".txt"))
            else {
                continue;
            };
            if stem.is_empty() || !stem.bytes().all(|byte| byte.is_ascii_digit()) {
                continue;
            }
            if object.md5_hash.is_empty()
                || object.generation.is_empty()
                || object.size.parse::<u64>().is_err()
            {
                return Err(format!(
                    "upstream object {} lacks size, MD5, or generation metadata",
                    object.name
                ));
            }
            objects.push(object);
        }
        page_token = page.next_page_token;
        if page_token.is_none() {
            break;
        }
    }
    objects.sort_by(|left, right| left.name.cmp(&right.name));
    let ids = objects
        .iter()
        .map(|item| item.name.as_str())
        .collect::<std::collections::HashSet<_>>();
    if ids.len() != objects.len() {
        return Err(format!(
            "duplicate object names returned for {} split",
            split.as_str()
        ));
    }
    Ok(objects)
}

fn file_matches(path: &Path, expected_md5: &str, expected_bytes: u64) -> Result<bool, String> {
    let metadata = match fs::metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(format!("inspect {}: {error}", path.display())),
    };
    if metadata.len() != expected_bytes {
        return Ok(false);
    }
    let mut file = File::open(path).map_err(|error| format!("open {}: {error}", path.display()))?;
    let mut hasher = Md5::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let count = file
            .read(&mut buffer)
            .map_err(|error| format!("read {}: {error}", path.display()))?;
        if count == 0 {
            break;
        }
        hasher.update(&buffer[..count]);
    }
    Ok(base64::engine::general_purpose::STANDARD.encode(hasher.finalize()) == expected_md5)
}

fn percent_encode_path_segment(value: &str) -> String {
    value
        .bytes()
        .map(|byte| {
            if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~') {
                (byte as char).to_string()
            } else {
                format!("%{byte:02X}")
            }
        })
        .collect()
}

fn request_object(client: &Client, object: &GcsObject, offset: u64) -> Result<Response, String> {
    let encoded_name = percent_encode_path_segment(&object.name);
    let url =
        format!("https://storage.googleapis.com/download/storage/v1/b/{BUCKET}/o/{encoded_name}");
    let mut request = client
        .get(url)
        .query(&[("alt", "media"), ("generation", object.generation.as_str())]);
    if offset > 0 {
        request = request.header(RANGE, format!("bytes={offset}-"));
    }
    let response = request
        .send()
        .map_err(|error| format!("download {}: {error}", object.name))?;
    let status = response.status();
    if offset > 0 && status.is_success() && status.as_u16() == 206 {
        let range = response
            .headers()
            .get(CONTENT_RANGE)
            .and_then(|value| value.to_str().ok())
            .unwrap_or("");
        if !range.starts_with(&format!("bytes {offset}-")) {
            return Err(format!(
                "server returned mismatched range {range:?} for {}",
                object.name
            ));
        }
        return Ok(response);
    }
    if offset > 0 && status.is_success() && status.as_u16() == 200 {
        return Ok(response);
    }
    response
        .error_for_status()
        .map_err(|error| format!("download {}: {error}", object.name))
}

fn download_object(
    client: &Client,
    object: &GcsObject,
    destination: &Path,
) -> Result<String, String> {
    let expected_bytes = object
        .size
        .parse::<u64>()
        .map_err(|error| format!("invalid size for {}: {error}", object.name))?;
    let _ = base64::engine::general_purpose::STANDARD
        .decode(&object.md5_hash)
        .map_err(|error| format!("invalid MD5 metadata for {}: {error}", object.name))?;
    if file_matches(destination, &object.md5_hash, expected_bytes)? {
        return Ok("verified-existing".into());
    }
    if destination.exists() {
        eprintln!(
            "Re-fetching corrupt or incomplete file {}",
            destination.display()
        );
    }
    let part_path = destination.with_extension("txt.part");
    if let Some(parent) = part_path.parent() {
        fs::create_dir_all(parent)
            .map_err(|error| format!("create {}: {error}", parent.display()))?;
    }
    let mut offset = fs::metadata(&part_path)
        .map(|metadata| metadata.len())
        .unwrap_or(0);
    if offset == expected_bytes && file_matches(&part_path, &object.md5_hash, expected_bytes)? {
        if destination.exists() {
            fs::remove_file(destination)
                .map_err(|error| format!("replace invalid {}: {error}", destination.display()))?;
        }
        fs::rename(&part_path, destination)
            .map_err(|error| format!("finalize {}: {error}", destination.display()))?;
        return Ok("resumed-verified".into());
    }
    if offset >= expected_bytes {
        fs::remove_file(&part_path)
            .map_err(|error| format!("remove oversize partial {}: {error}", part_path.display()))?;
        offset = 0;
    }
    let response = request_object(client, object, offset)?;
    let append = offset > 0 && response.status().as_u16() == 206;
    let mut options = OpenOptions::new();
    options.create(true).write(true);
    if append {
        options.append(true);
    } else {
        options.truncate(true);
    }
    let mut file = options
        .open(&part_path)
        .map_err(|error| format!("open partial {}: {error}", part_path.display()))?;
    let mut response = response;
    io::copy(&mut response, &mut file)
        .map_err(|error| format!("write download {}: {error}", part_path.display()))?;
    file.flush()
        .map_err(|error| format!("flush {}: {error}", part_path.display()))?;
    drop(file);
    if !file_matches(&part_path, &object.md5_hash, expected_bytes)? {
        let actual_size = fs::metadata(&part_path)
            .map(|metadata| metadata.len())
            .unwrap_or(0);
        if actual_size >= expected_bytes {
            return Err(format!(
                "checksum or byte-length verification failed for {} (got {actual_size}, expected {expected_bytes}); partial retained for inspection",
                object.name
            ));
        }
        return Err(format!(
            "partial download for {} is {actual_size} of {expected_bytes} bytes; run again to resume",
            object.name
        ));
    }
    if destination.exists() {
        fs::remove_file(destination)
            .map_err(|error| format!("replace invalid {}: {error}", destination.display()))?;
    }
    fs::rename(&part_path, destination)
        .map_err(|error| format!("finalize {}: {error}", destination.display()))?;
    Ok("downloaded-verified".into())
}

fn write_metadata(client: &Client, output_dir: &Path) -> Result<String, String> {
    let destination = output_dir.join("metadata.csv");
    if destination.exists()
        && fs::metadata(&destination)
            .map(|m| m.len() > 0)
            .unwrap_or(false)
    {
        let bytes = fs::read(&destination).map_err(|error| format!("read metadata: {error}"))?;
        return Ok(super::digest(&bytes));
    }
    let bytes = client
        .get(METADATA_URL)
        .send()
        .and_then(Response::error_for_status)
        .map_err(|error| format!("download PG-19 metadata: {error}"))?
        .bytes()
        .map_err(|error| format!("read PG-19 metadata: {error}"))?;
    let temp_path = output_dir.join("metadata.csv.part");
    fs::write(&temp_path, &bytes).map_err(|error| format!("write metadata: {error}"))?;
    fs::rename(temp_path, destination).map_err(|error| format!("finalize metadata: {error}"))?;
    Ok(super::digest(&bytes))
}

pub fn download_split(
    split: Split,
    output_dir: &Path,
    limit: Option<usize>,
    allow_full_train: bool,
) -> Result<DownloadManifest, String> {
    if split == Split::Train && limit.is_none() && !allow_full_train {
        return Err("full training download is disabled by default; set --limit N for a subset or pass --all explicitly".into());
    }
    if limit == Some(0) {
        return Err("--limit must be greater than zero".into());
    }
    fs::create_dir_all(output_dir)
        .map_err(|error| format!("create data root {}: {error}", output_dir.display()))?;
    let client = http_client()?;
    let metadata_sha256 = write_metadata(&client, output_dir)?;
    let metadata_bytes = fs::read(output_dir.join("metadata.csv"))
        .map_err(|error| format!("read downloaded metadata: {error}"))?;
    let metadata_records = parse_metadata(&metadata_bytes)?;
    let mut objects = list_split_objects(&client, split)?;
    if let Some(limit) = limit {
        objects.truncate(limit);
    }
    if objects.is_empty() {
        return Err(format!("no PG-19 objects found for {}", split.as_str()));
    }
    let expected_count = if limit.is_none() {
        split.expected_books()
    } else {
        objects.len()
    };
    if limit.is_none() && objects.len() != expected_count {
        return Err(format!(
            "upstream listing returned {} {} books, expected {expected_count}; refusing to label it complete",
            objects.len(),
            split.as_str()
        ));
    }
    for object in &objects {
        let id = object
            .name
            .strip_prefix(&format!("{}/", split.as_str()))
            .and_then(|name| name.strip_suffix(".txt"))
            .unwrap_or_default();
        if !metadata_records.contains_key(id) {
            return Err(format!(
                "PG-19 {} object {} is absent from the complete metadata catalog",
                split.as_str(),
                object.name
            ));
        }
    }
    let mut entries = Vec::with_capacity(objects.len());
    let mut duplicate_hashes: HashMap<String, Vec<String>> = HashMap::new();
    let total_bytes: u64 = objects
        .iter()
        .filter_map(|object| object.size.parse::<u64>().ok())
        .sum();
    let mut completed_bytes = 0u64;
    for (index, object) in objects.iter().enumerate() {
        let id = object
            .name
            .strip_prefix(&format!("{}/", split.as_str()))
            .and_then(|name| name.strip_suffix(".txt"))
            .ok_or_else(|| format!("unexpected object name {}", object.name))?;
        let destination = output_dir.join(split.as_str()).join(format!("{id}.txt"));
        let status = download_object(&client, object, &destination)?;
        let expected_bytes = object
            .size
            .parse::<u64>()
            .map_err(|error| format!("invalid size for {}: {error}", object.name))?;
        completed_bytes += expected_bytes;
        duplicate_hashes
            .entry(object.md5_hash.clone())
            .or_default()
            .push(object.name.clone());
        entries.push(DownloadEntry {
            book_id: id.to_owned(),
            object_name: object.name.clone(),
            generation: object.generation.clone(),
            expected_bytes,
            md5_base64: object.md5_hash.clone(),
            local_file: destination.to_string_lossy().into_owned(),
            status,
            metadata: metadata_records
                .get(id)
                .expect("metadata identity checked")
                .clone(),
        });
        eprint!(
            "\r{}/{} books · {}/{} bytes",
            index + 1,
            objects.len(),
            completed_bytes,
            total_bytes
        );
    }
    eprintln!();
    let duplicate_content_groups = duplicate_hashes
        .into_values()
        .filter(|names| names.len() > 1)
        .collect();
    let manifest = DownloadManifest {
        dataset: "PG-19".into(),
        split,
        upstream_revision: "google-deepmind/deepmind-gutenberg".into(),
        expected_split_books: split.expected_books(),
        selected_books: entries.len(),
        complete_split: limit.is_none(),
        metadata_source: METADATA_URL.into(),
        metadata_sha256,
        books: entries,
        duplicate_content_groups,
    };
    let manifest_path = output_dir.join(format!("{}-manifest.json", split.as_str()));
    let temp_path = manifest_path.with_extension("json.part");
    let json = serde_json::to_vec_pretty(&manifest)
        .map_err(|error| format!("serialize manifest: {error}"))?;
    fs::write(&temp_path, json)
        .map_err(|error| format!("write manifest {}: {error}", temp_path.display()))?;
    fs::rename(&temp_path, &manifest_path)
        .map_err(|error| format!("finalize manifest {}: {error}", manifest_path.display()))?;
    Ok(manifest)
}

/// Verify a downloaded split entirely from local files, without making network requests.
pub fn verify_split_offline(data_dir: &Path, split: Split) -> Result<DownloadManifest, String> {
    let raw_root = data_dir.join("raw");
    let manifest_path = raw_root.join(format!("{}-manifest.json", split.as_str()));
    let bytes = fs::read(&manifest_path)
        .map_err(|error| format!("read {}: {error}", manifest_path.display()))?;
    let manifest: DownloadManifest = serde_json::from_slice(&bytes)
        .map_err(|error| format!("parse {}: {error}", manifest_path.display()))?;
    if manifest.split != split || manifest.expected_split_books != split.expected_books() {
        return Err(
            "download manifest split or official count does not match the requested split".into(),
        );
    }
    if manifest.complete_split && manifest.selected_books != split.expected_books() {
        return Err("complete split manifest has an unexpected number of books".into());
    }
    let metadata_path = raw_root.join("metadata.csv");
    let metadata_bytes = fs::read(&metadata_path)
        .map_err(|error| format!("read {}: {error}", metadata_path.display()))?;
    if super::digest(&metadata_bytes) != manifest.metadata_sha256 {
        return Err("metadata.csv SHA-256 does not match the download manifest".into());
    }
    let metadata = parse_metadata(&metadata_bytes)?;
    let mut seen = std::collections::HashSet::new();
    for entry in &manifest.books {
        if entry.book_id.is_empty() || !entry.book_id.bytes().all(|byte| byte.is_ascii_digit()) {
            return Err(format!("invalid book ID in manifest: {:?}", entry.book_id));
        }
        if !seen.insert(entry.book_id.as_str()) {
            return Err(format!("duplicate book ID in manifest: {}", entry.book_id));
        }
        let expected_object = format!("{}/{}.txt", split.as_str(), entry.book_id);
        if entry.object_name != expected_object {
            return Err(format!("book {} object identity mismatch", entry.book_id));
        }
        if metadata.get(&entry.book_id) != Some(&entry.metadata) {
            return Err(format!(
                "book {} metadata differs from metadata.csv",
                entry.book_id
            ));
        }
        let source = raw_root
            .join(split.as_str())
            .join(format!("{}.txt", entry.book_id));
        if !file_matches(&source, &entry.md5_base64, entry.expected_bytes)? {
            return Err(format!(
                "book {} source is missing or fails its size/MD5 check",
                entry.book_id
            ));
        }
    }
    if manifest.selected_books != manifest.books.len() {
        return Err("selected book count differs from manifest entries".into());
    }
    Ok(manifest)
}

pub fn process_split(data_dir: &Path, split: Split) -> Result<ProcessingManifest, String> {
    process_split_with_parquet(data_dir, split, false)
}

pub fn process_split_with_parquet(
    data_dir: &Path,
    split: Split,
    parquet: bool,
) -> Result<ProcessingManifest, String> {
    use rayon::prelude::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    let raw_root = data_dir.join("raw");
    let manifest_path = raw_root.join(format!("{}-manifest.json", split.as_str()));
    let manifest_bytes = fs::read(&manifest_path).map_err(|error| {
        format!(
            "read split download manifest {}: {error}",
            manifest_path.display()
        )
    })?;
    let manifest: DownloadManifest = serde_json::from_slice(&manifest_bytes).map_err(|error| {
        format!(
            "parse split download manifest {}: {error}",
            manifest_path.display()
        )
    })?;
    if manifest.split != split {
        return Err(format!(
            "manifest split is {}, requested {}",
            manifest.split.as_str(),
            split.as_str()
        ));
    }
    if manifest.expected_split_books != split.expected_books() {
        return Err(format!(
            "manifest has an unexpected official count for {} split",
            split.as_str()
        ));
    }
    if manifest.complete_split && manifest.selected_books != split.expected_books() {
        return Err(format!(
            "manifest claims a complete {} split but lists {} books",
            split.as_str(),
            manifest.selected_books
        ));
    }
    let mut ids = std::collections::HashSet::new();
    for entry in &manifest.books {
        if entry.book_id.is_empty() || !entry.book_id.bytes().all(|byte| byte.is_ascii_digit()) {
            return Err(format!(
                "unsafe/non-numeric book ID in manifest: {:?}",
                entry.book_id
            ));
        }
        if !ids.insert(entry.book_id.as_str()) {
            return Err(format!(
                "duplicate book ID in download manifest: {}",
                entry.book_id
            ));
        }
    }

    let output_root = data_dir.join("processed").join(split.as_str());
    fs::create_dir_all(&output_root).map_err(|error| {
        format!(
            "create processed split directory {}: {error}",
            output_root.display()
        )
    })?;
    let completed = AtomicUsize::new(0);
    let results: Vec<ProcessedEntry> = manifest
        .books
        .par_iter()
        .map(|entry| {
            let source = raw_root
                .join(split.as_str())
                .join(format!("{}.txt", entry.book_id));
            if !file_matches(&source, &entry.md5_base64, entry.expected_bytes)
                .map_err(|error| format!("{}: {error}", entry.book_id))?
            {
                return Err(format!(
                    "{}: source missing or checksum mismatch at {}",
                    entry.book_id,
                    source.display()
                ));
            }
            let bytes = fs::read(&source)
                .map_err(|error| format!("{}: read source: {error}", entry.book_id))?;
            let text = String::from_utf8(bytes.clone())
                .map_err(|error| format!("{}: invalid UTF-8 source: {error}", entry.book_id))?;
            let book = crate::process_text(&entry.book_id, &text);
            let destination = output_root.join(format!("{}.json", entry.book_id));
            let encoded = serde_json::to_vec(&book)
                .map_err(|error| format!("{}: serialize processed book: {error}", entry.book_id))?;
            let temp_path = destination.with_extension("json.part");
            fs::write(&temp_path, encoded)
                .map_err(|error| format!("{}: write output: {error}", entry.book_id))?;
            fs::rename(&temp_path, &destination)
                .map_err(|error| format!("{}: finalize output: {error}", entry.book_id))?;
            let parquet_file = if parquet {
                let path = output_root.join(format!("{}.parquet", entry.book_id));
                crate::parquet_export::export_parquet(&book, &path)
                    .map_err(|error| format!("{}: {error}", entry.book_id))?;
                Some(path.to_string_lossy().into_owned())
            } else {
                None
            };
            let count = completed.fetch_add(1, Ordering::Relaxed) + 1;
            eprintln!("processed {count}/{} books", manifest.books.len());
            Ok(ProcessedEntry {
                book_id: entry.book_id.clone(),
                source_bytes: book.byte_length as u64,
                source_generation: entry.generation.clone(),
                source_md5_base64: entry.md5_base64.clone(),
                source_sha256: book.source_sha256,
                processed_file: destination.to_string_lossy().into_owned(),
                parquet_file,
                segment_count: book.segments.len(),
            })
        })
        .collect::<Result<_, String>>()?;
    let mut books = results;
    books.sort_by(|left, right| left.book_id.cmp(&right.book_id));
    let processing_manifest = ProcessingManifest {
        dataset: manifest.dataset,
        split,
        upstream_revision: manifest.upstream_revision,
        processing_version: crate::PROCESSING_VERSION.into(),
        tokenizer: crate::TOKENIZER.into(),
        expected_split_books: split.expected_books(),
        selected_books: books.len(),
        complete_split: manifest.complete_split,
        books,
    };
    let output_manifest = data_dir
        .join("processed")
        .join(format!("{}-manifest.json", split.as_str()));
    let temp_manifest = output_manifest.with_extension("json.part");
    let encoded = serde_json::to_vec_pretty(&processing_manifest)
        .map_err(|error| format!("serialize processing manifest: {error}"))?;
    fs::write(&temp_manifest, encoded)
        .map_err(|error| format!("write processing manifest: {error}"))?;
    fs::rename(&temp_manifest, &output_manifest)
        .map_err(|error| format!("finalize processing manifest: {error}"))?;
    Ok(processing_manifest)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn split_names_are_explicit_and_counts_match_official_partitions() {
        assert_eq!(Split::parse("test").unwrap().expected_books(), 100);
        assert_eq!(Split::parse("validation").unwrap().expected_books(), 50);
        assert_eq!(Split::parse("train").unwrap().expected_books(), 28_602);
        assert!(Split::parse("all").is_err());
    }
    #[test]
    fn path_encoder_escapes_object_name_slashes() {
        assert_eq!(
            percent_encode_path_segment("test/10146.txt"),
            "test%2F10146.txt"
        );
    }
    #[test]
    fn md5_checksum_uses_cloud_storage_base64_encoding() {
        assert_eq!(
            base64::engine::general_purpose::STANDARD.encode(Md5::digest(b"abc")),
            "kAFQmDzST7DWlj99KOF/cg=="
        );
    }
    #[test]
    fn metadata_records_are_parsed_and_duplicate_ids_rejected() {
        let parsed =
            parse_metadata(b"123,The Book,1899,http://www.gutenberg.org/ebooks/123\n").unwrap();
        assert_eq!(parsed["123"].title, "The Book");
        assert_eq!(parsed["123"].publication_year, Some(1899));
        assert!(parse_metadata(b"123,The Book,1899,http://www.gutenberg.org/ebooks/123\n123,Other,1900,http://www.gutenberg.org/ebooks/123\n").is_err());
    }
    #[test]
    fn full_training_download_requires_an_explicit_override() {
        let temp = std::env::temp_dir().join(format!("pg19-no-train-{}", std::process::id()));
        let error = download_split(Split::Train, &temp, None, false).unwrap_err();
        assert!(error.contains("disabled by default"));
    }
    #[test]
    fn processing_writes_parquet_and_records_its_path() {
        let temp = std::env::temp_dir().join(format!("pg19-parquet-{}", std::process::id()));
        let raw = temp.join("raw");
        fs::create_dir_all(raw.join("test")).unwrap();
        let text = b"CHAPTER I\r\n\r\nA short sentence.";
        fs::write(raw.join("test/123.txt"), text).unwrap();
        let manifest = DownloadManifest {
            dataset: "PG-19".into(),
            split: Split::Test,
            upstream_revision: "fixture".into(),
            expected_split_books: 100,
            selected_books: 1,
            complete_split: false,
            metadata_source: "fixture".into(),
            metadata_sha256: "0".repeat(64),
            books: vec![DownloadEntry {
                book_id: "123".into(),
                object_name: "test/123.txt".into(),
                generation: "1".into(),
                expected_bytes: text.len() as u64,
                md5_base64: base64::engine::general_purpose::STANDARD.encode(Md5::digest(text)),
                local_file: "unused".into(),
                status: "verified".into(),
                metadata: BookMetadata {
                    title: "Fixture".into(),
                    publication_year: None,
                    gutenberg_url: "https://www.gutenberg.org/ebooks/123".into(),
                },
            }],
            duplicate_content_groups: vec![],
        };
        fs::write(
            raw.join("test-manifest.json"),
            serde_json::to_vec(&manifest).unwrap(),
        )
        .unwrap();
        let result = process_split_with_parquet(&temp, Split::Test, true).unwrap();
        assert_eq!(result.books.len(), 1);
        let path = Path::new(result.books[0].parquet_file.as_ref().unwrap());
        let file = File::open(path).unwrap();
        let reader = parquet::file::reader::SerializedFileReader::new(file).unwrap();
        use parquet::file::reader::FileReader;
        assert_eq!(
            reader.metadata().file_metadata().num_rows(),
            result.books[0].segment_count as i64
        );
        assert!(temp.join("processed/test-manifest.json").exists());
        fs::remove_dir_all(temp).unwrap();
    }

    #[test]
    fn processing_rejects_untrusted_manifest_paths() {
        let temp = std::env::temp_dir().join(format!("pg19-path-check-{}", std::process::id()));
        let raw = temp.join("raw");
        fs::create_dir_all(&raw).unwrap();
        let manifest = DownloadManifest {
            dataset: "PG-19".into(),
            split: Split::Test,
            upstream_revision: "test-fixture".into(),
            expected_split_books: 100,
            selected_books: 1,
            complete_split: false,
            metadata_source: "fixture".into(),
            metadata_sha256: "0".repeat(64),
            books: vec![DownloadEntry {
                book_id: "../../outside".into(),
                object_name: "test/1.txt".into(),
                generation: "1".into(),
                expected_bytes: 1,
                md5_base64: "AA==".into(),
                local_file: "/etc/passwd".into(),
                status: "fixture".into(),
                metadata: BookMetadata {
                    title: "Fixture title".into(),
                    publication_year: Some(1900),
                    gutenberg_url: "https://www.gutenberg.org/ebooks/1".into(),
                },
            }],
            duplicate_content_groups: vec![],
        };
        fs::write(
            raw.join("test-manifest.json"),
            serde_json::to_vec(&manifest).unwrap(),
        )
        .unwrap();
        let error = process_split(&temp, Split::Test).unwrap_err();
        assert!(error.contains("unsafe/non-numeric book ID"));
        let _ = fs::remove_dir_all(temp);
    }
}
