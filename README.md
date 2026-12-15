# Long Context — Literature Intelligence Observatory

An open research platform for measuring how language models retrieve, connect, and support claims with evidence distributed across long literary works.

> **Current status:** the repository contains initial Rust, Python, Go, and Next.js foundations. No reviewed benchmark questions, model runs, or measured results are included. The checklist in [PLAN.md](./PLAN.md) records verified progress.

![Long Context — Literature Intelligence Observatory overview](./docs/screenshots/overview.png)

## Research aim

Conventional needle retrieval can test whether a model can locate an isolated fact. This project is designed to test longer narrative capabilities: identity and alias tracking, connections across chapters, event order, evidence synthesis, contradiction detection, and calibrated abstention. Primary benchmark questions will be grounded in source passages and include resolvable offsets so that answers can be independently checked.

PG-19 supplies source books and metadata, not this project's question annotations. Any future annotations are separate original work and will be released with their construction protocol and review status. A target question count is not evidence that questions have been authored or reviewed.

## Dataset and provenance

PG-19 partitions contain 28,602 training, 50 validation, and 100 test books. The test books are reserved for a frozen evaluation suite; they must not be used to tune prompts, retrieval, thresholds, or judges. The upstream release says the corpus is extracted from Project Gutenberg and that its preprocessing removes license boilerplate and substitutes a defined list of offensive terms. Source data are not bundled here.

The PG-19 repository describes its dataset release as Apache-2.0. That does not settle the rights status of every underlying work across jurisdictions. Verify the individual Gutenberg record and applicable local terms before redistribution. Preserve upstream source text as immutable input and record its checksum and provenance.

Sources: [PG-19 repository](https://github.com/google-deepmind/pg19), [TensorFlow Datasets PG-19 catalog](https://www.tensorflow.org/datasets/catalog/pg19), and [PG-19 paper](https://arxiv.org/abs/1911.05507).

## Architecture direction

```mermaid
flowchart LR
  A[Official PG-19 source] --> B[Immutable source + provenance]
  B --> C[Rust parallel segmentation + byte offsets]
  C --> D[Parquet analytical corpus]
  C --> E[Evidence grounded question candidates]
  E --> F[Human review + frozen releases]
  D --> G[Lexical / dense retrieval]
  F --> H[Model adapters + context assembly]
  G --> H
  H --> I[Scoring + failure records]
  I --> J[Statistics + reproducible exports]
  J --> K[Research interface]
```

## Current implementation

- `crates/literature-core`: deterministic literary segmentation with stable IDs, SHA-256 checksums, source and normalized offsets, token offsets, relative positions, and optional Parquet export.
- `litproc`: local CLI that converts an input text file into a JSON record. It does not alter or overwrite the input.
- `litproc download`: selectively downloads official PG-19 split objects from the DeepMind GCS bucket; resumes partial files, validates size and upstream MD5, and records immutable object generations in a split manifest. An unlimited training download requires the explicit `--all` flag.
- `litproc process-split`: verifies each source against the acquisition manifest and uses Rayon to write processed JSON records and a split-level processing manifest.
- `python/src/literature_eval`: validated question/evidence contracts, source-span verification, evidence-distance measures, task scoring, contamination checks, reproducible statistical reports, source-linked extraction, and lexical passage indexing.
- `services/api`: loopback-only status and authenticated research endpoints for corpus, evidence, releases, experiments, reports and JSON exports.
- `apps/web`: responsive research overview and authenticated workspace for corpus, evidence, benchmarks, experiments, analysis and exports.
- `Makefile`, Rust/Cargo, Python/uv, and frontend/pnpm lockfiles; CI runs the currently implemented checks without fetching PG-19 or model weights.
- `data/manifests/pg19-splits.json`: upstream split counts and provenance note. It is not a per-book download manifest and does not claim checksums for unavailable files.

The current tokenizer is intentionally named `unicode-whitespace-v1`; it is a reproducible whitespace token counter, not a linguistic tokenizer and not a substitute for model-specific tokenizers. Sentence boundaries are a deterministic punctuation heuristic. Numbered heading detection is heuristic. Model execution supports pluggable adapters and lexical retrieval. Dense retrieval remains unimplemented. The downloader supports complete official splits, but a complete training split has not been acquired for this project.

## Interface & Screenshots

Running the Go API (`make api`) alongside the Next.js observatory (`make dev`) surfaces local corpus status and the research workspace. Configure API credentials and sign in at `/research` to browse available records. See the [web guide](apps/web/README.md) for setup and workflows.

| View                   | Preview                                                                          | What it shows                                                                                                                                                                                           |
| :--------------------- | :------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Corpus status**      | ![Corpus partitions and live local status](./docs/screenshots/corpus-status.png) | Official PG-19 partition counts (`28,602` train, `50` validation, `100` frozen test) alongside live local API status (`100 PG-19 books are processed locally`, `0` approved questions, `0` model runs). |
| **Measurement method** | ![Measurement dimensions](./docs/screenshots/methodology.png)                    | Core evaluation dimensions separated into evidence span, query position, token distance, reasoning hops, and context coverage.                                                                          |
| **Build status**       | ![Verified implementation stages](./docs/screenshots/build-status.png)           | Auditable implementation progress across the Rust processing core, PG-19 ingest, benchmark review, and evaluation stages.                                                                               |

## Local setup and processing

Requires Make, a current stable Rust toolchain and Cargo, Go 1.27.1 or later, Python 3.12 with uv, and Node.js 22 with pnpm 10. Dependencies are resolved from the checked-in Cargo, uv, and pnpm lockfiles.

```bash
make setup
make test
make dev
make api # in a second terminal; optional for the current web view

# Get and process the frozen official test partition only (100 books, ~41 MB).
make data-download SPLIT=test
make data-process SPLIT=test
make data-verify SPLIT=test

cargo run --release -p literature_core -- process \
  --book-id local-example \
  --input /path/to/book.txt \
  --output ./data/processed/local-example.json \
  --parquet ./data/processed/local-example.parquet
```

Each downloaded manifest stores its parsed title, publication year, and Gutenberg URL for every book. `make data-verify SPLIT=test` checks the local metadata catalog hash, book identities, object names, source lengths, and MD5 checksums without network access. Training downloads default to a bounded 100-book subset; set `LIMIT=N` to choose another size. Full training acquisition requires invoking the binary with `--all` explicitly. Use your own legally acquired text for local processing. The `--book-id` is a local identifier, and output records include the input checksum. Output writes use a temporary file and atomic rename. Invalid UTF-8 fails with an error instead of silently replacing bytes. `make process-fixture` runs against a tiny invented software fixture; it is clearly not PG-19 or a benchmark item. The `litproc process` command above processes one text file without modifying its source.

### Literary hierarchy and offsets

The processor emits a book root, detected parts, chapters and sections, then paragraphs, sentences and whitespace tokens. Standalone numbered headings after a blank line are recognized, including Roman numerals and numbers written from one to ten. Book headings are treated as parts. Missing levels are skipped. Heading detection and punctuation-based sentence boundaries are deterministic heuristics and can require review for unusual layouts.

An initial UTF-8 BOM is removed from the normalized view and CRLF or CR line endings become LF. The original source remains unchanged. Segment text and checksums refer to the original source. Byte and Unicode scalar offsets are half-open, and normalized text offsets are UTF-8 byte offsets. The JSON normalization map records unchanged runs and edits, with source and normalized byte and scalar ranges. Boundaries inside a collapsed CRLF map to the start of the edit. A normalized boundary at the start of a BOM-prefixed file maps to the source boundary after the BOM.

When Gutenberg start or end markers are present, the corresponding header or footer is recorded with source offsets and excluded from the literary hierarchy. Sources that already lack these markers have no boilerplate records.

Use `process-split --split test --parquet` to write one Parquet segment table per book alongside JSON and record its path in the processing manifest. Existing JSON from the current processing version can also be exported with `export-parquet --input book.json --output book.parquet`. Each row contains the segment identity, parent, kind, ordinal, source and normalized offsets, token range, position, checksum, method, version and source text. The JSON record retains normalization and boilerplate metadata.

The API binds only to loopback and defaults to `127.0.0.1:8080`. Research routes require configured bearer credentials. See the [API guide](docs/api.md) for routes, access controls and artifact locations. It does not start automatically with the frontend. Set `LITERATURE_DATA_DIR` in the process environment to point at a local data root. The repository includes `.env.example` as a reference; the application does not load `.env` files automatically. The frontend reads corpus status through its same-origin route and reports when the local API is offline.

For an isolated clean-cache run of setup, tests, lint, build and offline checksum verification, see [clean environment verification](docs/clean-environment-verification.md).

## Python benchmark contracts

Install the locked environment with `uv sync --project python --locked`. Validate a single question JSON object with `uv run --project python lit-eval validate-question question.json`. `Question` records require an official split and evidence for answerable items; approved items require a release ID. Evidence verification is available as a Python function. The distance utility uses this project's current whitespace token offsets, not any model tokenizer.

## Literary extraction and search

The Python pipeline proposes character, alias, event and relation hypotheses from verified source-linked sentences. Review decisions retain the reviewer, rationale and time. A SQLite full-text index searches paragraph passages with BM25 ranking. See [extraction and search commands](python/README.md#literary-extraction-and-search) for the workflow and limitations.

## Benchmark governance

The local benchmark store generates source-grounded provisional questions, supports human review and freezes approved releases with split-restricted access and checksums. See the [benchmark workflow](python/README.md#benchmark-construction-and-governance) for setup and the filesystem trust boundary.

## Statistical reports

Run `uv run --project python lit-eval report python/examples/scoring-fixture.json` to inspect an invented fixture report. The report includes task scores, clustered bootstrap intervals, completion counts and contamination checks. See [Python reporting documentation](python/README.md) for scoring rules and input requirements.

## Context distance and evaluation design

The intended protocol reports evidence-span distance, evidence-to-query or evidence-to-answer distance, token and byte distances, normalized document position, number of reasoning hops, and context-window coverage as separate measures. A single averaged “distance” obscures different retrieval and reasoning requirements. Scores and confidence intervals will only be published for complete, identified experiment records with dataset revision, question release, model identifier, scoring version, and execution configuration.

## Method references

- [Lost in the Middle](https://arxiv.org/abs/2307.03172): position-sensitive retrieval under long contexts.
- [LongBench](https://arxiv.org/abs/2308.14508) and [LongBench v2](https://arxiv.org/abs/2412.15204): broad long-context task evaluation.
- [Needle in a Haystack](https://github.com/gkamradt/LLMTest_NeedleInAHaystack): isolated evidence retrieval stress tests.

These are methodological references, not sources of results for this project.

## Limitations

Selective official split acquisition, source-verified processing, literary hierarchy extraction, and segment Parquet export are implemented. Benchmark governance and resumable experiment execution are implemented. Released benchmark annotations and dense retrieval remain unavailable. The interface must not be interpreted as measured research output. The old literary corpus contains historical language and biases; model performance on it does not by itself establish general long-context ability.

## Security and deployment

This is a local research prototype. The Go API accepts loopback binds only, while the unauthenticated Next.js `/api/status` route proxies local artifact counts. Research routes require a signed-in session. Research routes require bearer credentials and restrict test records to administrators. Do not expose the web application or API to an untrusted network without reviewing deployment-specific data access.

## Contributing & Citation

See [CONTRIBUTING.md](./CONTRIBUTING.md) for development checks and pull-request guidance, and [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) for community standards.

If you use the software, cite it using [CITATION.cff](./CITATION.cff).

## License & Custom Work

[![Hire me](https://img.shields.io/badge/Open%20to%20work-work%40withrana.com-brightgreen)](mailto:work@withrana.com) [![LinkedIn](https://img.shields.io/badge/LinkedIn-workwithrana-0A66C2?style=flat&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/workwithrana)
[![Upwork](https://img.shields.io/badge/Upwork-Hire%20Me-14A800?style=flat&logo=upwork&logoColor=white)](https://www.upwork.com/freelancers/~01bbcf6edb91a8df5f)
[![Contra](https://img.shields.io/badge/Contra-Hire%20Me-000000?style=flat)](https://contra.com/ranajahanzaib/)

**License:** MIT, see [LICENSE](LICENSE). Free for personal, academic, and commercial use. Dataset text is not included and is subject to separate conditions.

**Author:** Rana Jahanzaib

**Need this built for your stack?** Email me what you're working on: work@withrana.com
