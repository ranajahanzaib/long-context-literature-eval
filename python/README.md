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
