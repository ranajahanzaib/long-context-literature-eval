use literature_core::dataset::{
    Split, download_split, process_split_with_parquet, verify_split_offline,
};
use literature_core::parquet_export::export_parquet;
use literature_core::process_file;
use std::path::PathBuf;

fn usage() -> ! {
    eprintln!(
        "Usage:\n  litproc process --book-id ID --input FILE --output FILE [--parquet FILE]\n  litproc download --split SPLIT [--output-dir DIR] [--limit N | --all]\n  litproc verify-split --split SPLIT [--data-dir DIR]\n  litproc process-split --split SPLIT [--data-dir DIR] [--parquet]\n  litproc export-parquet --input JSON --output FILE"
    );
    std::process::exit(2)
}

fn process_command(mut args: impl Iterator<Item = String>) {
    let mut book_id = None;
    let mut input = None;
    let mut output = None;
    let mut parquet = None;
    while let Some(flag) = args.next() {
        let value = args.next().unwrap_or_else(|| usage());
        match flag.as_str() {
            "--book-id" => book_id = Some(value),
            "--input" => input = Some(PathBuf::from(value)),
            "--output" => output = Some(PathBuf::from(value)),
            "--parquet" => parquet = Some(PathBuf::from(value)),
            _ => usage(),
        }
    }
    let book_id = book_id.unwrap_or_else(|| usage());
    let input = input.unwrap_or_else(|| usage());
    let output = output.unwrap_or_else(|| usage());
    if parquet
        .as_ref()
        .is_some_and(|path| literature_core::same_existing_path(&input, path))
    {
        eprintln!("source and Parquet output must be different files");
        std::process::exit(1);
    }
    match process_file(&book_id, &input, &output) {
        Ok(book) => {
            if let Some(path) = parquet {
                if literature_core::same_existing_path(&output, &path) {
                    eprintln!("JSON and Parquet outputs must be different files");
                    std::process::exit(1);
                }
                if let Err(error) = export_parquet(&book, &path) {
                    eprintln!("{error}");
                    std::process::exit(1);
                }
            }
            println!(
                "processed {} bytes into {} segments; source sha256 {}",
                book.byte_length,
                book.segments.len(),
                book.source_sha256
            );
        }
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}

fn download_command(mut args: impl Iterator<Item = String>) {
    let mut split = None;
    let mut output_dir = PathBuf::from("./data/raw");
    let mut limit = None;
    let mut allow_full_train = false;
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--split" => {
                split = Some(
                    Split::parse(&args.next().unwrap_or_else(|| usage())).unwrap_or_else(|error| {
                        eprintln!("{error}");
                        usage()
                    }),
                )
            }
            "--output-dir" => output_dir = PathBuf::from(args.next().unwrap_or_else(|| usage())),
            "--limit" => {
                limit = Some(
                    args.next()
                        .unwrap_or_else(|| usage())
                        .parse::<usize>()
                        .unwrap_or_else(|_| usage()),
                )
            }
            "--all" => allow_full_train = true,
            _ => usage(),
        }
    }
    let split = split.unwrap_or_else(|| usage());
    match download_split(split, &output_dir, limit, allow_full_train) {
        Ok(manifest) => println!(
            "verified {} of {} {} books; manifest: {}/{}-manifest.json",
            manifest.selected_books,
            manifest.expected_split_books,
            split.as_str(),
            output_dir.display(),
            split.as_str()
        ),
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}

fn process_split_command(mut args: impl Iterator<Item = String>) {
    let mut split = None;
    let mut parquet = false;
    let mut data_dir = PathBuf::from("./data");
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--split" => {
                split = Some(
                    Split::parse(&args.next().unwrap_or_else(|| usage())).unwrap_or_else(|error| {
                        eprintln!("{error}");
                        usage()
                    }),
                )
            }
            "--data-dir" => data_dir = PathBuf::from(args.next().unwrap_or_else(|| usage())),
            "--parquet" => parquet = true,
            _ => usage(),
        }
    }
    let split = split.unwrap_or_else(|| usage());
    match process_split_with_parquet(&data_dir, split, parquet) {
        Ok(manifest) => println!(
            "processed {} of {} {} books; output manifest: {}/processed/{}-manifest.json",
            manifest.selected_books,
            manifest.expected_split_books,
            split.as_str(),
            data_dir.display(),
            split.as_str()
        ),
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}

fn verify_split_command(mut args: impl Iterator<Item = String>) {
    let mut split = None;
    let mut data_dir = PathBuf::from("./data");
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--split" => {
                split = Some(
                    Split::parse(&args.next().unwrap_or_else(|| usage())).unwrap_or_else(|error| {
                        eprintln!("{error}");
                        usage()
                    }),
                )
            }
            "--data-dir" => data_dir = PathBuf::from(args.next().unwrap_or_else(|| usage())),
            _ => usage(),
        }
    }
    let split = split.unwrap_or_else(|| usage());
    match verify_split_offline(&data_dir, split) {
        Ok(manifest) => println!(
            "offline verification passed for {} {} books",
            manifest.selected_books,
            split.as_str()
        ),
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}

fn export_parquet_command(mut args: impl Iterator<Item = String>) {
    let mut input = None;
    let mut output = None;
    while let Some(flag) = args.next() {
        let value = PathBuf::from(args.next().unwrap_or_else(|| usage()));
        match flag.as_str() {
            "--input" => input = Some(value),
            "--output" => output = Some(value),
            _ => usage(),
        }
    }
    let input = input.unwrap_or_else(|| usage());
    let output = output.unwrap_or_else(|| usage());
    let result = (|| {
        let bytes = std::fs::read(&input).map_err(|e| format!("read {}: {e}", input.display()))?;
        let book: literature_core::ProcessedBook = serde_json::from_slice(&bytes)
            .map_err(|e| format!("parse {}: {e}", input.display()))?;
        export_parquet(&book, &output)
    })();
    if let Err(error) = result {
        eprintln!("{error}");
        std::process::exit(1);
    }
}

fn main() {
    let mut args = std::env::args().skip(1);
    match args.next().as_deref() {
        Some("process") => process_command(args),
        Some("export-parquet") => export_parquet_command(args),
        Some("download") => download_command(args),
        Some("verify-split") => verify_split_command(args),
        Some("process-split") => process_split_command(args),
        _ => usage(),
    }
}
