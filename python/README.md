# Python package

The `literature-eval` package provides validated benchmark question and evidence contracts, source-span verification, and evidence-distance utilities. It does not generate benchmark questions or call model providers.

Install the locked environment from the repository root with `uv sync --project python --locked`. Validate a candidate question with `uv run --project python lit-eval validate-question path/to/question.json`. Run the test suite with `uv run --project python pytest`.
