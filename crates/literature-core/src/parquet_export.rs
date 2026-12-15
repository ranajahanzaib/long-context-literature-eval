use crate::{ProcessedBook, Segment};
use parquet::data_type::{ByteArray, ByteArrayType, Int64Type};
use parquet::file::properties::WriterProperties;
use parquet::file::writer::SerializedFileWriter;
use parquet::schema::parser::parse_message_type;
use std::fs;
use std::path::Path;
use std::sync::Arc;

const SCHEMA: &str = "
message literature_segments {
  REQUIRED BYTE_ARRAY id (UTF8);
  REQUIRED BYTE_ARRAY book_id (UTF8);
  OPTIONAL BYTE_ARRAY parent_id (UTF8);
  REQUIRED BYTE_ARRAY kind (UTF8);
  REQUIRED INT64 ordinal;
  REQUIRED INT64 source_byte_start;
  REQUIRED INT64 source_byte_end;
  REQUIRED INT64 source_char_start;
  REQUIRED INT64 source_char_end;
  REQUIRED INT64 normalized_text_start;
  REQUIRED INT64 normalized_text_end;
  REQUIRED INT64 normalized_char_start;
  REQUIRED INT64 normalized_char_end;
  REQUIRED INT64 token_start;
  REQUIRED INT64 token_end;
  REQUIRED INT64 relative_position_ppm;
  REQUIRED BYTE_ARRAY text_sha256 (UTF8);
  REQUIRED BYTE_ARRAY segmentation_method (UTF8);
  REQUIRED BYTE_ARRAY processing_version (UTF8);
  REQUIRED BYTE_ARRAY text (UTF8);
}";

fn write_segments<W: std::io::Write + Send>(output: W, segments: &[Segment]) -> Result<(), String> {
    let schema = Arc::new(parse_message_type(SCHEMA).map_err(|e| e.to_string())?);
    let properties = Arc::new(WriterProperties::builder().build());
    let mut writer =
        SerializedFileWriter::new(output, schema, properties).map_err(|e| e.to_string())?;
    for chunk in segments.chunks(8192) {
        let mut group = writer.next_row_group().map_err(|e| e.to_string())?;
        for column in 0..20 {
            let mut col = group
                .next_column()
                .map_err(|e| e.to_string())?
                .ok_or("missing Parquet column")?;
            macro_rules! strings {
                ($field:ident) => {{
                    let values: Vec<ByteArray> = chunk
                        .iter()
                        .map(|s| ByteArray::from(s.$field.as_str()))
                        .collect();
                    col.typed::<ByteArrayType>()
                        .write_batch(&values, None, None)
                }};
            }
            macro_rules! integers {
                ($field:ident) => {{
                    let values: Vec<i64> = chunk.iter().map(|s| s.$field as i64).collect();
                    col.typed::<Int64Type>().write_batch(&values, None, None)
                }};
            }
            let result = match column {
                0 => strings!(id),
                1 => strings!(book_id),
                2 => {
                    let levels: Vec<i16> = chunk
                        .iter()
                        .map(|s| i16::from(s.parent_id.is_some()))
                        .collect();
                    let values: Vec<ByteArray> = chunk
                        .iter()
                        .filter_map(|s| s.parent_id.as_deref().map(ByteArray::from))
                        .collect();
                    col.typed::<ByteArrayType>()
                        .write_batch(&values, Some(&levels), None)
                }
                3 => strings!(kind),
                4 => integers!(ordinal),
                5 => integers!(source_byte_start),
                6 => integers!(source_byte_end),
                7 => integers!(source_char_start),
                8 => integers!(source_char_end),
                9 => integers!(normalized_text_start),
                10 => integers!(normalized_text_end),
                11 => integers!(normalized_char_start),
                12 => integers!(normalized_char_end),
                13 => integers!(token_start),
                14 => integers!(token_end),
                15 => integers!(relative_position_ppm),
                16 => strings!(text_sha256),
                17 => strings!(segmentation_method),
                18 => strings!(processing_version),
                19 => strings!(text),
                _ => unreachable!(),
            };
            result.map_err(|e| e.to_string())?;
            col.close().map_err(|e| e.to_string())?;
        }
        group.close().map_err(|e| e.to_string())?;
    }
    writer.close().map_err(|e| e.to_string())?;
    Ok(())
}

/// Write a columnar segment table using an atomic rename.
pub fn export_parquet(book: &ProcessedBook, output: &Path) -> Result<(), String> {
    if book
        .segments
        .iter()
        .any(|segment| segment.processing_version != crate::PROCESSING_VERSION)
    {
        return Err(
            "reprocess the source with the current processing version before exporting".into(),
        );
    }
    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("create output directory: {e}"))?;
    }
    let (temp, file) = crate::temporary_output(output)?;
    let result = (|| {
        write_segments(file, &book.segments).map_err(|e| format!("write Parquet: {e}"))?;
        fs::rename(&temp, output).map_err(|e| format!("finalize {}: {e}", output.display()))
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use parquet::file::reader::{FileReader, SerializedFileReader};

    #[test]
    fn parquet_round_trip_preserves_rows_and_nullable_parents() {
        let book = crate::process_text("test", "Chapter I\r\n\r\nA café. Next sentence.");
        let mut bytes = Vec::new();
        write_segments(&mut bytes, &book.segments).unwrap();
        let reader = SerializedFileReader::new(bytes::Bytes::from(bytes)).unwrap();
        assert_eq!(
            reader.metadata().file_metadata().num_rows(),
            book.segments.len() as i64
        );
        let rows: Vec<_> = reader
            .get_row_iter(None)
            .unwrap()
            .map(Result::unwrap)
            .collect();
        assert_eq!(rows.len(), book.segments.len());
        assert_eq!(
            rows[0].get_column_iter().nth(2).unwrap().1.to_string(),
            "null"
        );
        assert!(rows.iter().any(|row| row.to_string().contains("café")));
    }

    #[test]
    fn empty_book_produces_readable_parquet() {
        let mut bytes = Vec::new();
        write_segments(&mut bytes, &[]).unwrap();
        let reader = SerializedFileReader::new(bytes::Bytes::from(bytes)).unwrap();
        assert_eq!(reader.metadata().file_metadata().num_rows(), 0);
    }
}
