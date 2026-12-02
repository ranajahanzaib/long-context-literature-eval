.PHONY: setup dev api test lint build rust-test rust-lint go-test python-test web-test process-fixture data-download data-process data-verify benchmark-validate

setup:
	cargo fetch --locked
	uv sync --project python --locked
	cd apps/web && pnpm install --frozen-lockfile

dev:
	cd apps/web && pnpm dev

api:
	go run ./services/api

test: rust-test go-test python-test web-test

lint: rust-lint
	test -z "$$(gofmt -l services/api/*.go)"
	go vet ./...
	uv run --project python ruff check python/src python/tests
	uv run --project python mypy python/src/literature_eval
	cd apps/web && pnpm lint

build:
	cargo build --workspace --release
	go build ./services/api
	cd apps/web && pnpm build

rust-test:
	RUSTDOC=$$(rustup which rustdoc) cargo test --workspace

rust-lint:
	cargo fmt --all -- --check
	cargo clippy --workspace --all-targets -- -D warnings

process-fixture:
	cargo run --release -p literature_core -- process --book-id illustrative-fixture --input data/fixtures/copperfield-excerpt.txt --output ./data/processed/illustrative-fixture.json

data-download:
	test -n "$(SPLIT)" || (echo 'Set SPLIT to train, validation, or test.' >&2; exit 2)
	@if test -n "$(LIMIT)"; then cargo run --release -p literature_core -- download --split "$(SPLIT)" --limit "$(LIMIT)"; elif test "$(SPLIT)" = "train"; then cargo run --release -p literature_core -- download --split "$(SPLIT)" --limit 100; else cargo run --release -p literature_core -- download --split "$(SPLIT)"; fi

data-process:
	test -n "$(SPLIT)" || (echo 'Set SPLIT to a split with a local download manifest.' >&2; exit 2)
	cargo run --release -p literature_core -- process-split --split "$(SPLIT)"

data-verify:
	test -n "$(SPLIT)" || (echo 'Set SPLIT to a split with a local download manifest.' >&2; exit 2)
	cargo run --release -p literature_core -- verify-split --split "$(SPLIT)"

benchmark-validate:
	test -n "$(INPUT)" || (echo 'Set INPUT to one candidate question JSON object.' >&2; exit 2)
	uv run --project python lit-eval validate-question "$(INPUT)"

python-test:
	uv run --project python pytest

go-test:
	go test ./...

web-test:
	cd apps/web && pnpm exec tsc --noEmit && pnpm lint && pnpm test
