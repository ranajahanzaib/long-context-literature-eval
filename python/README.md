# Python package

The `literature-eval` package provides benchmark contracts, source-span verification, evidence-distance measures and reproducible scoring reports.

Install the locked environment from the repository root with `uv sync --project python --locked`. Run the test suite with `uv run --project python pytest`.

## Scoring and reporting

The included example is invented fixture data. It is suitable for checking the reporting workflow.

```bash
uv run --project python lit-eval audit-contamination python/examples/scoring-fixture.json
uv run --project python lit-eval report python/examples/scoring-fixture.json --output /tmp/score-report.json
```

An evaluation bundle contains a manifest, scored items and comparison questions. The manifest records the dataset revision, benchmark release, scoring version, run kind, phase, split, model identifier, execution configuration, filters and bootstrap settings. Each item contains a question, a passage cluster identifier and an optional prediction. Event sequencing also requires a reference order. The example shows the JSON format.

Supported tasks and primary scores are listed below.

| Task | Primary score |
| --- | --- |
| `single_fact`, `character_alias`, `relationship_tracking`, `object_tracking`, `long_range_callback` | Maximum token F1 over reference and accepted answers |
| `exact_quotation` | Exact string match, including punctuation and case |
| `contradiction_detection` | Normalized exact match |
| `event_sequencing` | F1 over ordered event pairs |
| `evidence_synthesis`, `cross_chapter_reasoning` | Harmonic mean of answer token F1 and evidence-group F1 |
| `abstention` | Correct abstention decision |

Answer normalization uses Unicode compatibility normalization, case folding and word extraction. Unanswerable questions score one for an explicit abstention and zero otherwise. Evidence predictions name required group IDs. Evidence precision, recall and F1 are reported separately. The scorer does not judge free-form interpretations or infer unlisted acceptable answers.

Reports include per-item scores, completion counts, task and evidence-distance breakdowns, and a SHA-256 digest of the canonical input bundle. Failed and missing items count as zero in the primary mean. Secondary metric means include their observation counts. Distance bands use the span between the first and last evidence token boundaries, with cutoffs of 512 and 4,096 tokens.

The primary interval is a seeded percentile bootstrap of the item-weighted mean. The default resamples whole books, preserving passage and question dependence within each book. The optional `book_passage` mode also resamples passage clusters within each selected book. Supply consistent passage cluster IDs for questions based on the same passage. Bounds are null when fewer than two books are available. Small numbers of books make intervals unstable.

The contamination audit checks repeated question IDs and normalized text, shared books or evidence hashes across splits, and near-duplicate questions using word-trigram Jaccard similarity. Findings block report generation. Development runs cannot include test records. Final runs require train and validation comparison records, and measured runs require approved questions matching the declared release. These checks cover the supplied records only and cannot establish external training exposure. Keep the original bundle and complete comparison sets with the report to reproduce it.

## Literary extraction and search

The processor reads the Rust `litproc process` JSON and the original UTF-8 source. It checks the book checksum, segment ranges and segment text hashes before extracting or indexing. Run these commands from the repository root after processing a book.

```bash
uv run --project python lit-eval extract \
  --processed data/processed/illustrative-fixture.json \
  --source data/fixtures/copperfield-excerpt.txt \
  --output data/processed/hypotheses.json

uv run --project python lit-eval index-build \
  --book data/processed/illustrative-fixture.json data/fixtures/copperfield-excerpt.txt \
  --output data/indexes/passages.sqlite

uv run --project python lit-eval search \
  --index data/indexes/passages.sqlite --query "brass key" --limit 10
```

Create the example processed record with `make process-fixture`. Repeat `--book PROCESSED SOURCE` to index multiple books. Search treats words as alternatives, ranks with BM25 and returns source byte ranges, hashes and segment IDs. Use `--book-id` to filter and `--offset` to page through results. The SQLite build must include FTS5 support.

To record a review, select a hypothesis ID from the extraction output and provide a decision and rationale.

```bash
uv run --project python lit-eval review-hypothesis \
  --input data/processed/hypotheses.json \
  --source data/fixtures/copperfield-excerpt.txt \
  --output data/processed/reviewed-hypotheses.json \
  --id HYPOTHESIS_ID --decision approved --reviewer REVIEWER \
  --rationale "Checked the source passage"
```

The versioned rules identify capitalized names, explicit alias phrases and a small English verb vocabulary. Character and relation assignments are provisional and may be incorrect. Pronoun subjects can remain unresolved, and identical names are grouped within a book. Alias hypotheses do not automatically merge entities. Review decisions are appended to the output history, and the source is checked again before recording a decision.

## Benchmark construction and governance

The benchmark store supports provisional relationship questions generated from source-linked relation rules. The source must match the processed book and its registered PG-19 acquisition manifest. Questions with multiple possible objects are flagged for rejection. Duplicate and split checks run before a release is frozen.

Initialize a private store, then register trusted acquisition manifests as a curator. Commands prompt for passwords. For noninteractive use, set `LIT_BENCHMARK_PASSWORD` and, when adding an account, `LIT_BENCHMARK_NEW_PASSWORD` in the process environment.

```bash
lit-eval bench-init --store private/bench.sqlite --user curator
lit-eval bench-user --store private/bench.sqlite --user curator --name researcher --role developer
lit-eval bench-register --store private/bench.sqlite --user curator --manifest data/raw/train-manifest.json
lit-eval bench-generate --store private/bench.sqlite --user researcher \
  --manifest data/raw/train-manifest.json --processed data/processed/train/123.json \
  --source data/raw/train/123.txt
lit-eval bench-review --store private/bench.sqlite --user researcher --split train
lit-eval bench-freeze --store private/bench.sqlite --user curator --release release-1 --split train
lit-eval bench-export --store private/bench.sqlite --user researcher --release release-1 --output release-1.json
```

Use the actual book ID and paths from the acquisition manifest. The review terminal shows the proposed answer, source passage and validation findings. Approve or reject with a rationale, skip, or quit. `bench-list` lists accessible candidates and decisions. Frozen releases contain approved questions, source provenance, review records and a checksum. Release IDs cannot be reused. The export is created with owner-only permissions.

Developers can access train and validation records and releases only. Curators register the trusted split catalog, manage accounts and access the frozen test split. Keep the database and exports on a private filesystem. These are application-level controls for a local trusted host. Anyone with direct database access can bypass them, so do not grant untrusted users filesystem access to the store. Review the acquisition manifests before registering them. The catalog prevents later relabeling of registered books.

## Experiment execution

Prepare a plan from a checksum-verified frozen export. Use a private directory for plans, checkpoints, results and receipts because they contain benchmark material. For final runs, provide both train and validation exports using repeated `--comparison`. Development plans cannot include test records. For event sequencing, provide `--orders` with a JSON object mapping question IDs to reference event lists.

```bash
uv run --project python lit-eval prepare-run \
  --release private/release-validation.json --run-id validation-01 \
  --dataset-revision DATASET_REVISION --model-id MODEL_REVISION \
  --phase development --split validation --output private/plan.json
```

Supply a SentencePiece model file that matches the model's actual tokenizer and a configuration such as the following. The context window includes the reserved output tokens. Set the adapter revision to the version of the implementation serving the request.

```json
{
  "adapter": "command",
  "adapter_revision": "adapter-revision-1",
  "command": ["/absolute/path/to/model-adapter"],
  "context_strategy": "lexical",
  "context_window_tokens": 8192,
  "max_output_tokens": 256,
  "max_passages": 10,
  "timeout_seconds": 120,
  "generation_options": {}
}
```

```bash
uv run --project python lit-eval execute \
  --plan private/plan.json --config private/execution.json \
  --tokenizer private/tokenizer.model \
  --book BOOK_ID data/processed/BOOK_ID.json data/raw/BOOK_ID.txt \
  --index data/indexes/passages.sqlite --checkpoint private/checkpoint.sqlite \
  --output private/results.json --receipt private/receipt.json

uv run --project python lit-eval report private/results.json --output private/report.json
```

Repeat `--book ID PROCESSED SOURCE` for each book. The `full` strategy includes the complete book and fails if it exceeds the input budget. The `lexical` strategy selects verified passages in search rank order, while `lexical_source_order` puts the selected candidates in document order. Both admit whole passages that fit the budget. Lexical strategies require a passage index. The budget includes the prompt and question, and reserves space for output.

### Adapter protocol

A command adapter reads one JSON request from standard input and writes one JSON response to standard output. An HTTP adapter uses the same JSON in a POST request. Configure it with `"adapter": "http"` and an `endpoint` instead of `command`. HTTPS is required except on loopback. Set `LIT_MODEL_TOKEN` in the environment for an optional bearer token. Keep credentials out of the configuration.

The request contains `model_id`, `prompt`, `input_token_ids`, `max_output_tokens` and `generation_options`. The adapter must use the supplied token IDs without adding prompt tokens, and honor the output limit. The tokenizer artifact and adapter must agree on token IDs and special-token handling. The response contains `answer`, `abstained`, `ordered_items` and `evidence_segment_ids`; fields may be omitted when empty. Cite the passage IDs displayed in the prompt. An abstention must have no answer or ordered items.

Each question is checkpointed separately. Repeating the same command resumes the run; a changed plan, source, index, tokenizer or configuration requires a new run ID or checkpoint. Use `--retry-failed` to retry failures marked retryable. Receipts record token counts, selected passage IDs and structured failure categories. The checkpoint uses a local SQLite database and a Unix file lock to prevent concurrent writers. The adapter is supplied by the operator, and the included tests use local fixtures.
