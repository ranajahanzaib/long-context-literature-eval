# Local research API

Start the service with `make api`. It binds to loopback at `127.0.0.1:8080` by default. Set `API_ADDRESS` to another loopback address and `LITERATURE_DATA_DIR` to the data root as needed. The service does not load environment files automatically.

Set distinct `LITERATURE_API_READ_TOKEN` and `LITERATURE_API_ADMIN_TOKEN` values in the process environment. Either may be omitted. Research routes return 503 when access is unconfigured. Send the token in the `Authorization: Bearer TOKEN` header. Readers can access train and validation records. Administrators can also access test records and create planned experiment requests. A release containing test records is restricted in full. Keep tokens and benchmark material private. Loopback binding does not replace deployment-specific security controls.

Health, aggregate status and the schema are public on the local service. The schema is available at `/api/v1/openapi.json`.

## Routes

All paths below are relative to `/api/v1`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/corpus` | List books from processing manifests |
| GET | `/corpus/{book_id}` | Book provenance and counts |
| GET | `/corpus/{book_id}/segments` | Segment metadata and offsets |
| GET | `/evidence/{book_id}/{segment_id}` | Passage checked against the source checksum and byte range |
| GET | `/benchmarks` | List frozen releases |
| GET | `/benchmarks/{release_id}` | Release contents and provenance |
| GET | `/benchmarks/{release_id}/questions` | List release questions |
| GET | `/benchmarks/{release_id}/questions/{question_id}` | Question and evidence references |
| GET | `/experiments` | List stored runs and planned requests |
| GET | `/experiments/{id}` | Stored run bundle or planned request |
| POST | `/experiments` | Store a planned request, administrator only |
| GET | `/analysis` | List stored reports |
| GET | `/analysis/{id}` | Retrieve a report |
| GET | `/exports/{resource}/{id}` | Download corpus, benchmark, experiment or analysis JSON |

List responses contain `items`, `total`, `limit` and `offset`. The default limit is 50 and the maximum is 200. Use `split` and `q` where supported. Segment lists also accept `kind` and question lists accept `book_id`. Segment search matches text, while list entries omit the text. Retrieve a passage through the evidence route.

## Local artifacts

The service reads operator-managed files under the data root.

- Processing manifests live in `processed/*-manifest.json`, with books in `processed/{split}/{book_id}.json` and source text in `raw/{split}/{book_id}.txt`.
- Frozen exports from `lit-eval bench-export` live in `benchmarks/{release_id}.json`. Their checksums are verified on read.
- Result bundles from `lit-eval execute` live in `experiments/runs/{run_id}.json`.
- Reports from `lit-eval report` live in `analysis/{run_id}.json`.
- Requests created through the API live in `experiments/requests/{run_id}.json`.

Use IDs containing letters, digits, underscores or hyphens, starting with a letter or digit. The service never accepts filesystem paths from callers. Files are supplied by a trusted local operator. Store these directories outside version control and restrict filesystem access.

## Planned experiments

Send a JSON request to `POST /api/v1/experiments` with administrator credentials. For example

```json
{
  "run_id": "validation-01",
  "dataset_revision": "revision-1",
  "benchmark_release": "release-validation",
  "model_id": "model-revision",
  "phase": "development",
  "split": "validation",
  "execution_config": {"context_strategy": "lexical"}
}
```

The release must contain approved questions for the requested split. Final requests require the test split and `comparison_releases` containing train and validation releases. A successful request returns 201 with state `planned`. It records the request for an operator and does not start execution. Use the [execution workflow](../python/README.md#experiment-execution) to prepare and run the experiment, then place the result bundle in the runs directory. Duplicate IDs return 409.

Errors use a JSON `error` field. Restricted resources return 404 to readers. Invalid credentials return 401, and an authenticated reader attempting creation receives 403.
