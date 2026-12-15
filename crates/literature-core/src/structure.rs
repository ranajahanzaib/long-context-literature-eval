use crate::{PROCESSING_VERSION, ProcessedBook, Segment, TOKENIZER, digest, stable_id};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::sync::OnceLock;

/// A run of unchanged UTF-8 or one normalization edit. All ranges are half-open.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct NormalizationSpan {
    pub source_byte_start: usize,
    pub source_byte_end: usize,
    pub source_char_start: usize,
    pub source_char_end: usize,
    pub normalized_byte_start: usize,
    pub normalized_byte_end: usize,
    pub normalized_char_start: usize,
    pub normalized_char_end: usize,
    pub unchanged: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct NormalizationMap {
    pub source_bytes: usize,
    pub source_chars: usize,
    pub normalized_bytes: usize,
    pub normalized_chars: usize,
    pub spans: Vec<NormalizationSpan>,
}

impl NormalizationMap {
    /// Translate a normalized UTF-8 boundary to its source byte boundary.
    /// At a removed initial BOM, offset zero maps to the first byte after the BOM.
    pub fn normalized_byte_to_source_byte(&self, offset: usize) -> Option<usize> {
        if offset > self.normalized_bytes {
            return None;
        }
        if offset == self.normalized_bytes {
            return Some(self.source_bytes);
        }
        let index = self
            .spans
            .partition_point(|span| span.normalized_byte_end <= offset);
        let span = self.spans.get(index)?;
        Some(if span.unchanged {
            span.source_byte_start + offset - span.normalized_byte_start
        } else {
            span.source_byte_start
        })
    }

    /// Translate a normalized Unicode scalar boundary to a source scalar boundary.
    pub fn normalized_char_to_source_char(&self, offset: usize) -> Option<usize> {
        if offset > self.normalized_chars {
            return None;
        }
        if offset == self.normalized_chars {
            return Some(self.source_chars);
        }
        let index = self
            .spans
            .partition_point(|span| span.normalized_char_end <= offset);
        let span = self.spans.get(index)?;
        Some(if span.unchanged {
            span.source_char_start + offset - span.normalized_char_start
        } else {
            span.source_char_start
        })
    }

    /// Source boundaries inside a collapsed CRLF or removed BOM map to the edit start.
    pub fn source_byte_to_normalized_byte(&self, offset: usize) -> Option<usize> {
        if offset > self.source_bytes {
            return None;
        }
        if offset == self.source_bytes {
            return Some(self.normalized_bytes);
        }
        let index = self
            .spans
            .partition_point(|span| span.source_byte_end <= offset);
        let span = self.spans.get(index)?;
        Some(if span.unchanged {
            span.normalized_byte_start + offset - span.source_byte_start
        } else {
            span.normalized_byte_start
        })
    }

    pub fn source_char_to_normalized_char(&self, offset: usize) -> Option<usize> {
        if offset > self.source_chars {
            return None;
        }
        if offset == self.source_chars {
            return Some(self.normalized_chars);
        }
        let index = self
            .spans
            .partition_point(|span| span.source_char_end <= offset);
        let span = self.spans.get(index)?;
        Some(if span.unchanged {
            span.normalized_char_start + offset - span.source_char_start
        } else {
            span.normalized_char_start
        })
    }
}

/// Remove an initial UTF-8 BOM and normalize CRLF and CR to LF.
/// Unchanged Unicode scalars retain their original encoding.
pub fn normalize_text(source: &str) -> (String, NormalizationMap) {
    let mut normalized = String::with_capacity(source.len());
    let mut spans = Vec::new();
    let mut source_byte = 0;
    let mut source_char = 0;
    let mut normalized_char = 0;
    if source.starts_with('\u{feff}') {
        source_byte = '\u{feff}'.len_utf8();
        source_char = 1;
        spans.push(NormalizationSpan {
            source_byte_start: 0,
            source_byte_end: source_byte,
            source_char_start: 0,
            source_char_end: 1,
            normalized_byte_start: 0,
            normalized_byte_end: 0,
            normalized_char_start: 0,
            normalized_char_end: 0,
            unchanged: false,
        });
    }
    while source_byte < source.len() {
        let start_byte = source_byte;
        let start_char = source_char;
        let norm_byte = normalized.len();
        let norm_char = normalized_char;
        let unchanged = source.as_bytes()[source_byte] != b'\r';
        if unchanged {
            while source_byte < source.len() && source.as_bytes()[source_byte] != b'\r' {
                let ch = source[source_byte..].chars().next().unwrap();
                normalized.push(ch);
                source_byte += ch.len_utf8();
                source_char += 1;
                normalized_char += 1;
            }
        } else {
            source_byte += 1;
            source_char += 1;
            if source.as_bytes().get(source_byte) == Some(&b'\n') {
                source_byte += 1;
                source_char += 1;
            }
            normalized.push('\n');
            normalized_char += 1;
        }
        spans.push(NormalizationSpan {
            source_byte_start: start_byte,
            source_byte_end: source_byte,
            source_char_start: start_char,
            source_char_end: source_char,
            normalized_byte_start: norm_byte,
            normalized_byte_end: normalized.len(),
            normalized_char_start: norm_char,
            normalized_char_end: normalized_char,
            unchanged,
        });
    }
    let map = NormalizationMap {
        source_bytes: source.len(),
        source_chars: source_char,
        normalized_bytes: normalized.len(),
        normalized_chars: normalized_char,
        spans,
    };
    (normalized, map)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BoilerplateSpan {
    pub kind: String,
    pub source_byte_start: usize,
    pub source_byte_end: usize,
    pub source_char_start: usize,
    pub source_char_end: usize,
}

fn boilerplate_bounds(text: &str) -> (usize, usize, Vec<(String, usize, usize)>) {
    let mut start = 0;
    let mut end = text.len();
    let mut spans = Vec::new();
    let mut cursor = 0;
    let mut start_marker = None;
    let mut end_marker = None;
    for line in text.split_inclusive('\n') {
        let upper = line.trim().to_ascii_uppercase();
        if upper.starts_with("*** START OF ")
            && upper.contains("GUTENBERG")
            && start_marker.is_none()
        {
            start_marker = Some(cursor + line.len());
        }
        if upper.starts_with("*** END OF ") && upper.contains("GUTENBERG") && end_marker.is_none() {
            end_marker = Some(cursor);
        }
        cursor += line.len();
    }
    if let Some(marker) = start_marker
        && end_marker.is_none_or(|end| marker <= end)
    {
        start = marker;
        spans.push(("gutenberg_header".into(), 0, marker));
    }
    if let Some(marker) = end_marker
        && marker >= start
    {
        end = marker;
        spans.push(("gutenberg_footer".into(), marker, text.len()));
    }
    (start, end, spans)
}

#[derive(Debug)]
struct Heading {
    start: usize,
    line_end: usize,
    kind: &'static str,
    rank: usize,
}

fn headings(text: &str, start: usize, end: usize) -> Vec<Heading> {
    static HEADING: OnceLock<Regex> = OnceLock::new();
    let pattern = HEADING.get_or_init(|| Regex::new(
        r"(?i)^(part|book|chapter|section)\s+(?:[0-9]+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)(?:[ .:—–-]+.*)?$"
    ).unwrap());
    let mut result = Vec::new();
    let mut cursor = start;
    let mut previous_blank = true;
    for line in text[start..end].split_inclusive('\n') {
        let trimmed = line.trim();
        if previous_blank
            && trimmed.len() <= 100
            && let Some(captures) = pattern.captures(trimmed)
        {
            let (kind, rank) = match captures[1].to_ascii_lowercase().as_str() {
                "part" | "book" => ("part", 1),
                "chapter" => ("chapter", 2),
                _ => ("section", 3),
            };
            let leading = line.len() - line.trim_start().len();
            result.push(Heading {
                start: cursor + leading,
                line_end: cursor + line.len(),
                kind,
                rank,
            });
        }
        previous_blank = trimmed.is_empty();
        cursor += line.len();
    }
    result
}

struct Builder<'a> {
    book_id: &'a str,
    source: &'a str,
    text: &'a str,
    map: &'a NormalizationMap,
    char_boundaries: Vec<usize>,
    tokens: Vec<(usize, usize)>,
    segments: Vec<Segment>,
}

impl<'a> Builder<'a> {
    fn new(book_id: &'a str, source: &'a str, text: &'a str, map: &'a NormalizationMap) -> Self {
        let mut char_boundaries: Vec<_> = text.char_indices().map(|(i, _)| i).collect();
        char_boundaries.push(text.len());
        let mut tokens = Vec::new();
        let mut token_start = None;
        for (i, ch) in text.char_indices() {
            if ch.is_whitespace() {
                if let Some(start) = token_start.take() {
                    tokens.push((start, i));
                }
            } else if token_start.is_none() {
                token_start = Some(i);
            }
        }
        if let Some(start) = token_start {
            tokens.push((start, text.len()));
        }
        Self {
            book_id,
            source,
            text,
            map,
            char_boundaries,
            tokens,
            segments: Vec::new(),
        }
    }

    fn add(
        &mut self,
        kind: &str,
        ordinal: usize,
        parent: Option<&str>,
        start: usize,
        end: usize,
        method: &str,
    ) -> String {
        let source_start = self.map.normalized_byte_to_source_byte(start).unwrap();
        let source_end = self.map.normalized_byte_to_source_byte(end).unwrap();
        let char_start = self.char_boundaries.binary_search(&start).unwrap();
        let char_end = self.char_boundaries.binary_search(&end).unwrap();
        let id = stable_id(self.book_id, kind, source_start, source_end);
        let raw = &self.source[source_start..source_end];
        let token_start = self.tokens.partition_point(|(_, e)| *e <= start);
        let token_end = self.tokens.partition_point(|(s, _)| *s < end);
        self.segments.push(Segment {
            id: id.clone(),
            book_id: self.book_id.into(),
            parent_id: parent.map(str::to_owned),
            kind: kind.into(),
            ordinal,
            source_byte_start: source_start,
            source_byte_end: source_end,
            source_char_start: self.map.normalized_char_to_source_char(char_start).unwrap(),
            source_char_end: self.map.normalized_char_to_source_char(char_end).unwrap(),
            normalized_text_start: start,
            normalized_text_end: end,
            normalized_char_start: char_start,
            normalized_char_end: char_end,
            token_start,
            token_end,
            relative_position_ppm: if self.source.is_empty() {
                0
            } else {
                ((source_start as u128 * 1_000_000) / self.source.len() as u128) as u32
            },
            text_sha256: digest(raw.as_bytes()),
            segmentation_method: method.into(),
            processing_version: PROCESSING_VERSION.into(),
            text: raw.into(),
        });
        id
    }

    fn add_paragraphs(&mut self, start: usize, end: usize, parent: &str, ordinal: &mut usize) {
        let mut cursor = start;
        let mut paragraph_start = start;
        let mut ranges = Vec::new();
        for line in self.text[start..end].split_inclusive('\n') {
            if line.trim().is_empty() {
                if paragraph_start < cursor {
                    ranges.push((paragraph_start, cursor));
                }
                paragraph_start = cursor + line.len();
            }
            cursor += line.len();
        }
        if paragraph_start < end {
            ranges.push((paragraph_start, end));
        }
        for (s, e) in ranges {
            let raw = &self.text[s..e];
            let left = raw.len() - raw.trim_start().len();
            let right = raw.trim_end().len();
            if left >= right {
                continue;
            }
            let p_start = s + left;
            let p_end = s + right;
            let paragraph = self.add(
                "paragraph",
                *ordinal,
                Some(parent),
                p_start,
                p_end,
                "blank-line-v2",
            );
            *ordinal += 1;
            let slice = &self.text[p_start..p_end];
            let mut sentence_ranges = Vec::new();
            let mut sentence_start = 0;
            for (i, ch) in slice.char_indices() {
                let next = i + ch.len_utf8();
                let boundary = matches!(ch, '.' | '!' | '?')
                    && (next == slice.len()
                        || slice[next..]
                            .chars()
                            .next()
                            .is_some_and(char::is_whitespace));
                if boundary || next == slice.len() {
                    let raw = &slice[sentence_start..next];
                    let left = raw.len() - raw.trim_start().len();
                    let right = raw.trim_end().len();
                    if left < right {
                        sentence_ranges.push((
                            p_start + sentence_start + left,
                            p_start + sentence_start + right,
                        ));
                    }
                    sentence_start = next;
                }
            }
            for (index, (s, e)) in sentence_ranges.into_iter().enumerate() {
                let sentence = self.add(
                    "sentence",
                    index,
                    Some(&paragraph),
                    s,
                    e,
                    "punctuation-sentence-v2",
                );
                let first = self.tokens.partition_point(|(_, end)| *end <= s);
                let last = self.tokens.partition_point(|(start, _)| *start < e);
                for token_index in first..last {
                    let (ts, te) = self.tokens[token_index];
                    self.add(
                        "token",
                        token_index - first,
                        Some(&sentence),
                        ts.max(s),
                        te.min(e),
                        TOKENIZER,
                    );
                }
            }
        }
    }
}

/// Build a source-linked hierarchy. Missing heading levels are never fabricated.
pub fn process_text(book_id: &str, source: &str) -> ProcessedBook {
    let (text, normalization) = normalize_text(source);
    let (start, end, boilerplate_ranges) = boilerplate_bounds(&text);
    let boilerplate = boilerplate_ranges
        .into_iter()
        .map(|(kind, s, e)| {
            let bs = if s == 0 {
                0
            } else {
                normalization.normalized_byte_to_source_byte(s).unwrap()
            };
            let be = normalization.normalized_byte_to_source_byte(e).unwrap();
            let cs = text[..s].chars().count();
            let ce = text[..e].chars().count();
            BoilerplateSpan {
                kind,
                source_byte_start: bs,
                source_byte_end: be,
                source_char_start: if s == 0 {
                    0
                } else {
                    normalization.normalized_char_to_source_char(cs).unwrap()
                },
                source_char_end: normalization.normalized_char_to_source_char(ce).unwrap(),
            }
        })
        .collect();
    let mut builder = Builder::new(book_id, source, &text, &normalization);
    if !text[start..end].trim().is_empty() {
        let root = builder.add("book", 0, None, start, end, "gutenberg-hierarchy-v1");
        let headings = headings(&text, start, end);
        let mut stack: Vec<(usize, String)> = Vec::new();
        let mut counts = [0usize; 4];
        let mut paragraph_ordinal = 0;
        let mut cursor = start;
        for (index, heading) in headings.iter().enumerate() {
            let parent = stack.last().map_or(root.as_str(), |(_, id)| id.as_str());
            builder.add_paragraphs(cursor, heading.start, parent, &mut paragraph_ordinal);
            while stack.last().is_some_and(|(rank, _)| *rank >= heading.rank) {
                stack.pop();
            }
            let parent = stack.last().map_or(root.as_str(), |(_, id)| id.as_str());
            let heading_end = headings[index + 1..]
                .iter()
                .find(|next| next.rank <= heading.rank)
                .map_or(end, |next| next.start);
            let id = builder.add(
                heading.kind,
                counts[heading.rank],
                Some(parent),
                heading.start,
                heading_end,
                "standalone-heading-v1",
            );
            counts[heading.rank] += 1;
            stack.push((heading.rank, id));
            cursor = heading.line_end;
        }
        let parent = stack.last().map_or(root.as_str(), |(_, id)| id.as_str());
        builder.add_paragraphs(cursor, end, parent, &mut paragraph_ordinal);
    }
    builder.segments.sort_by_key(|segment| {
        (
            segment.normalized_text_start,
            match segment.kind.as_str() {
                "book" => 0,
                "part" => 1,
                "chapter" => 2,
                "section" => 3,
                "paragraph" => 4,
                "sentence" => 5,
                _ => 6,
            },
        )
    });
    let segments = builder.segments;
    ProcessedBook {
        book_id: book_id.into(),
        source_sha256: digest(source.as_bytes()),
        byte_length: source.len(),
        tokenizer: TOKENIZER.into(),
        normalization,
        boilerplate,
        segments,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalization_maps_utf8_and_line_endings_in_both_directions() {
        let source = "\u{feff}é\r\n猫\rZ\n";
        let (text, map) = normalize_text(source);
        assert_eq!(text, "é\n猫\nZ\n");
        assert_eq!(map.source_bytes, source.len());
        assert_eq!(map.source_chars, source.chars().count());
        assert_eq!(map.normalized_chars, text.chars().count());
        for (byte, _) in text
            .char_indices()
            .chain(std::iter::once((text.len(), '\0')))
        {
            let source_byte = map.normalized_byte_to_source_byte(byte).unwrap();
            assert!(source.is_char_boundary(source_byte));
            assert_eq!(map.source_byte_to_normalized_byte(source_byte), Some(byte));
            let normalized_char = text[..byte].chars().count();
            let source_char = map.normalized_char_to_source_char(normalized_char).unwrap();
            assert_eq!(source[..source_byte].chars().count(), source_char);
            assert_eq!(
                map.source_char_to_normalized_char(source_char),
                Some(normalized_char)
            );
        }
        assert_eq!(map.source_byte_to_normalized_byte(0), Some(0));
        assert_eq!(map.source_byte_to_normalized_byte(6), Some(2));
        assert_eq!(map.normalized_byte_to_source_byte(text.len() + 1), None);
        assert_eq!(
            map.source_char_to_normalized_char(map.source_chars + 1),
            None
        );
    }

    #[test]
    fn hierarchy_links_and_offsets_preserve_original_source() {
        let source = "\u{feff}License\r\n*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\r\n\r\nPART I\r\n\r\nCHAPTER 1\r\n\r\nSECTION 1\r\n\r\nA café. 猫 waits!\r\n\r\nCHAPTER 2\r\n\r\nEnd.\r\n*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\r\nLicense";
        let book = process_text("book", source);
        assert_eq!(book, process_text("book", source));
        assert_eq!(book.boilerplate.len(), 2);
        assert_eq!(book.boilerplate[0].source_byte_start, 0);
        assert!(source[book.boilerplate[1].source_byte_start..].starts_with("*** END"));
        let (normalized, _) = normalize_text(source);
        for segment in &book.segments {
            assert_eq!(
                segment.text,
                source[segment.source_byte_start..segment.source_byte_end]
            );
            assert_eq!(
                segment.source_char_start,
                source[..segment.source_byte_start].chars().count()
            );
            assert_eq!(
                segment.source_char_end,
                source[..segment.source_byte_end].chars().count()
            );
            assert_eq!(
                segment.normalized_char_start,
                normalized[..segment.normalized_text_start].chars().count()
            );
            assert_eq!(
                segment.normalized_char_end,
                normalized[..segment.normalized_text_end].chars().count()
            );
            if let Some(parent_id) = &segment.parent_id {
                let parent = book.segments.iter().find(|s| &s.id == parent_id).unwrap();
                assert!(parent.source_byte_start <= segment.source_byte_start);
                assert!(parent.source_byte_end >= segment.source_byte_end);
            }
        }
        for kind in [
            "book",
            "part",
            "chapter",
            "section",
            "paragraph",
            "sentence",
            "token",
        ] {
            assert!(book.segments.iter().any(|s| s.kind == kind), "{kind}");
        }
        let section = book.segments.iter().find(|s| s.kind == "section").unwrap();
        let chapter = book
            .segments
            .iter()
            .find(|s| Some(&s.id) == section.parent_id.as_ref())
            .unwrap();
        assert_eq!(chapter.kind, "chapter");
        assert!(
            !book
                .segments
                .iter()
                .any(|s| s.kind == "token" && s.text == "License")
        );
    }

    #[test]
    fn unstructured_and_empty_inputs_do_not_invent_headings() {
        assert!(process_text("empty", "").segments.is_empty());
        assert!(process_text("blank", " \r\n ").segments.is_empty());
        let book = process_text("plain", "A café.\n\n彼女は言った！");
        assert!(
            book.segments
                .iter()
                .any(|s| s.kind == "sentence" && s.text == "A café.")
        );
        assert!(
            !book
                .segments
                .iter()
                .any(|s| matches!(s.kind.as_str(), "part" | "chapter" | "section"))
        );
        let root = book.segments.iter().find(|s| s.kind == "book").unwrap();
        assert!(root.parent_id.is_none());
    }

    #[test]
    fn heading_levels_can_be_skipped_and_sibling_ranges_do_not_overlap() {
        let book = process_text(
            "plain",
            "CHAPTER I\n\nFirst.\n\nSECTION I\n\nInside.\n\nCHAPTER II\n\nSecond.",
        );
        let chapters: Vec<_> = book
            .segments
            .iter()
            .filter(|s| s.kind == "chapter")
            .collect();
        assert_eq!(chapters.len(), 2);
        assert_eq!(chapters[0].source_byte_end, chapters[1].source_byte_start);
        let section = book.segments.iter().find(|s| s.kind == "section").unwrap();
        assert_eq!(section.parent_id.as_ref(), Some(&chapters[0].id));
    }
}
