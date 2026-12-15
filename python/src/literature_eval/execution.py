from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal, Protocol

import sentencepiece as spm
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from .contamination import audit_contamination
from .corpus import CorpusBook, load_verified_book, sha256
from .reporting import EvaluationBundle, RunManifest
from .retrieval import search_index
from .scoring import Prediction

FailureCategory = Literal[
    "source_missing",
    "retrieval_error",
    "retrieval_empty",
    "budget_exceeded",
    "adapter_timeout",
    "adapter_error",
    "invalid_response",
]


class ExecutionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter: Literal["command", "http"]
    adapter_revision: str = Field(min_length=1)
    command: list[str] = Field(default_factory=list)
    endpoint: str | None = None
    context_strategy: Literal["full", "lexical", "lexical_source_order"]
    context_window_tokens: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)
    max_passages: int = Field(default=10, ge=1, le=100)
    timeout_seconds: float = Field(default=120, gt=0, le=3600)
    generation_options: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_adapter(self) -> ExecutionConfig:
        if self.max_output_tokens >= self.context_window_tokens:
            raise ValueError(
                "output reservation must be smaller than the context window"
            )
        if self.adapter == "command" and (not self.command or self.endpoint):
            raise ValueError("command adapter requires a command and no endpoint")
        if self.adapter == "http":
            url = urllib.parse.urlsplit(self.endpoint or "")
            if (
                self.command
                or not url.hostname
                or url.username
                or url.password
                or url.fragment
                or url.query
            ):
                raise ValueError("invalid HTTP adapter endpoint")
            if url.scheme != "https" and not (
                url.scheme == "http"
                and url.hostname in ("localhost", "127.0.0.1", "::1")
            ):
                raise ValueError("HTTP adapter requires HTTPS or a loopback endpoint")
        return self


class AdapterReply(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    answer: str = ""
    abstained: bool = False
    ordered_items: list[str] = Field(default_factory=list)
    evidence_segment_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_reply(self) -> AdapterReply:
        if not self.abstained and not (self.answer.strip() or self.ordered_items):
            raise ValueError("response must include an answer or an abstention")
        if self.abstained and (self.answer or self.ordered_items):
            raise ValueError("abstention cannot include an answer")
        return self


class Failure(BaseModel):
    category: FailureCategory
    detail: str
    retryable: bool


class ExecutionRecord(BaseModel):
    question_id: str
    input_tokens: int = 0
    segment_ids: list[str] = Field(default_factory=list)
    prediction: Prediction
    failure: Failure | None = None


class ExecutionReceipt(BaseModel):
    fingerprint: str
    tokenizer_sha256: str
    records: list[ExecutionRecord]


class ExecutionError(Exception):
    def __init__(self, category: FailureCategory, detail: str, retryable: bool = False):
        super().__init__(detail)
        self.failure = Failure(category=category, detail=detail, retryable=retryable)


class ModelAdapter(Protocol):
    def complete(self, request: dict[str, object]) -> AdapterReply: ...


def _reply(data: bytes) -> AdapterReply:
    if len(data) > 1_000_000:
        raise ExecutionError("invalid_response", "adapter response exceeds size limit")
    try:
        return AdapterReply.model_validate_json(data)
    except ValueError as error:
        raise ExecutionError(
            "invalid_response", "adapter returned invalid JSON or fields"
        ) from error


class CommandAdapter:
    def __init__(self, config: ExecutionConfig):
        self.config = config

    def complete(self, request: dict[str, object]) -> AdapterReply:
        try:
            result = subprocess.run(
                self.config.command,
                input=json.dumps(request).encode(),
                capture_output=True,
                timeout=self.config.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ExecutionError(
                "adapter_timeout", "command timed out", True
            ) from error
        except OSError as error:
            raise ExecutionError(
                "adapter_error", "command could not be started", True
            ) from error
        if result.returncode:
            raise ExecutionError(
                "adapter_error", f"command exited with status {result.returncode}", True
            )
        return _reply(result.stdout)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: object, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> None:
        return None


class HttpAdapter:
    def __init__(self, config: ExecutionConfig):
        self.config = config

    def complete(self, request: dict[str, object]) -> AdapterReply:
        headers = {"Content-Type": "application/json"}
        if token := os.environ.get("LIT_MODEL_TOKEN"):
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(
            self.config.endpoint or "",
            json.dumps(request).encode(),
            headers,
            method="POST",
        )
        try:
            with urllib.request.build_opener(_NoRedirect()).open(
                req, timeout=self.config.timeout_seconds
            ) as response:
                data = response.read(1_000_001)
        except TimeoutError as error:
            raise ExecutionError(
                "adapter_timeout", "request timed out", True
            ) from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise ExecutionError(
                    "adapter_timeout", "request timed out", True
                ) from error
            raise ExecutionError(
                "adapter_error", "HTTP request failed", True
            ) from error
        except OSError as error:
            raise ExecutionError(
                "adapter_error", "HTTP request failed", True
            ) from error
        return _reply(data)


class ModelTokenizer:
    def __init__(self, path: Path):
        self.sha256 = sha256(path.read_bytes())
        self.processor = spm.SentencePieceProcessor(model_file=str(path))

    def encode(self, text: str) -> list[int]:
        return list(self.processor.encode(text, out_type=int))


def _prompt(question: str, passages: list[tuple[str, str]]) -> str:
    context = "\n\n".join(
        f"[{ident}]\n{text}" if ident else text for ident, text in passages
    )
    return (
        "Answer using the supplied passages. Return JSON with answer, abstained, "
        "ordered_items and evidence_segment_ids. Cite only passage IDs shown in the context. "
        "Use an empty answer and abstained=true when the answer is unavailable."
        f"\n\nContext:\n{context}\n\nQuestion: {question}\nAnswer:"
    )


def assemble_context(
    question: str,
    book: CorpusBook,
    config: ExecutionConfig,
    tokenizer: ModelTokenizer,
    index: Path | None,
) -> tuple[str, list[int], list[str]]:
    budget = config.context_window_tokens - config.max_output_tokens
    paragraphs = sorted(
        (s for s in book.segments if s.kind == "paragraph"),
        key=lambda s: (s.source_byte_start, s.id),
    )
    if config.context_strategy == "full":
        selected = [(s.id, s.text) for s in paragraphs]
        root = next((s for s in book.segments if s.kind == "book"), None)
        if root and paragraphs:
            selected = []
            raw = root.text.encode()
            cursor = root.source_byte_start
            for paragraph in paragraphs:
                if (
                    paragraph.source_byte_start < cursor
                    or paragraph.source_byte_end > root.source_byte_end
                ):
                    raise ValueError("paragraphs overlap or exceed the book segment")
                gap = raw[
                    cursor - root.source_byte_start : paragraph.source_byte_start
                    - root.source_byte_start
                ].decode()
                if gap.strip():
                    selected.append(("", gap))
                selected.append((paragraph.id, paragraph.text))
                cursor = paragraph.source_byte_end
            gap = raw[cursor - root.source_byte_start :].decode()
            if gap.strip():
                selected.append(("", gap))
    else:
        if index is None:
            raise ValueError("lexical context requires an index")
        try:
            hits = search_index(
                index, question, book_id=book.book_id, limit=config.max_passages
            ).hits
        except (OSError, ValueError, sqlite3.Error) as error:
            raise ExecutionError(
                "retrieval_error", "passage index could not be queried"
            ) from error
        by_id = {s.id: s for s in paragraphs}
        selected = []
        for hit in hits:
            segment = by_id.get(hit.segment_id)
            if (
                segment is None
                or hit.source_sha256 != book.source_sha256
                or hit.text_sha256 != segment.text_sha256
                or hit.text != segment.text
            ):
                raise ExecutionError(
                    "retrieval_error",
                    "retrieval index does not match the verified book",
                )
            selected.append((segment.id, segment.text))
        if config.context_strategy == "lexical_source_order":
            order = {s.id: s.source_byte_start for s in paragraphs}
            selected.sort(key=lambda pair: (order[pair[0]], pair[0]))
    if not selected:
        raise ExecutionError("retrieval_empty", "no passages were selected")
    if config.context_strategy == "full":
        prompt = _prompt(question, selected)
        tokens = tokenizer.encode(prompt)
        if len(tokens) > budget:
            raise ExecutionError(
                "budget_exceeded", "full context exceeds the input budget"
            )
        return prompt, tokens, [ident for ident, _ in selected if ident]
    accepted: list[tuple[str, str]] = []
    for passage in selected:
        if len(tokenizer.encode(_prompt(question, [*accepted, passage]))) <= budget:
            accepted.append(passage)
    if not accepted:
        raise ExecutionError(
            "budget_exceeded", "no retrieved passage fits the input budget"
        )
    prompt = _prompt(question, accepted)
    return prompt, tokenizer.encode(prompt), [ident for ident, _ in accepted]


@contextmanager
def _checkpoint(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dbfd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(dbfd)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS results (run_id TEXT NOT NULL, question_id TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(run_id, question_id));
            """)
            yield db
    finally:
        os.close(fd)


def execute_run(
    plan: EvaluationBundle,
    config: ExecutionConfig,
    tokenizer_path: Path,
    books: dict[str, tuple[Path, Path]],
    index: Path | None,
    checkpoint: Path,
    *,
    retry_failed: bool = False,
) -> tuple[EvaluationBundle, ExecutionReceipt]:
    if plan.manifest.run_kind not in ("measured", "fixture") or any(
        item.prediction is not None for item in plan.items
    ):
        raise ValueError(
            "execution requires a measured or fixture plan without predictions"
        )
    audit = audit_contamination(
        [item.question for item in plan.items] + plan.comparison_questions,
        near_duplicate_threshold=plan.manifest.near_duplicate_threshold,
    )
    if not audit.passed:
        raise ValueError("execution plan failed contamination checks")
    if len({item.question.question_id for item in plan.items}) != len(plan.items):
        raise ValueError("duplicate question IDs")
    if config.context_strategy != "full" and index is None:
        raise ValueError("lexical context requires an index")
    tokenizer = ModelTokenizer(tokenizer_path)
    verified: dict[str, CorpusBook] = {}
    for ident, (processed, source) in books.items():
        book = load_verified_book(processed, source)
        if ident != book.book_id:
            raise ValueError("book mapping identity mismatch")
        verified[ident] = book
    for item in plan.items:
        evidence_book = verified.get(item.question.book_id)
        if evidence_book is None:
            continue
        segments = {segment.id: segment for segment in evidence_book.segments}
        source_data = books[item.question.book_id][1].read_bytes()
        for span in item.question.evidence:
            segment = segments.get(span.segment_id)
            if (
                segment is None
                or span.source_byte_start < segment.source_byte_start
                or span.source_byte_end > segment.source_byte_end
                or sha256(source_data[span.source_byte_start : span.source_byte_end])
                != span.text_sha256
            ):
                raise ValueError("question evidence does not match the verified source")
    config_data = config.model_dump(mode="json")
    execution_config = {
        **config_data,
        "tokenizer_sha256": tokenizer.sha256,
        "book_sha256": {
            key: book.source_sha256 for key, book in sorted(verified.items())
        },
        "processed_sha256": {
            key: sha256(pair[0].read_bytes()) for key, pair in sorted(books.items())
        },
        "index_sha256": sha256(index.read_bytes()) if index else None,
    }
    manifest = RunManifest.model_validate(
        {**plan.manifest.model_dump(), "execution_config": execution_config}
    )
    plan = EvaluationBundle.model_validate({**plan.model_dump(), "manifest": manifest})
    fingerprint = sha256(
        json.dumps(
            plan.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode()
    )
    adapter: ModelAdapter = (
        CommandAdapter(config) if config.adapter == "command" else HttpAdapter(config)
    )
    records = []
    with _checkpoint(checkpoint) as db:
        row = db.execute(
            "SELECT fingerprint FROM runs WHERE id = ?", (manifest.run_id,)
        ).fetchone()
        if row and row[0] != fingerprint:
            raise ValueError("checkpoint run ID has a different fingerprint")
        with db:
            db.execute(
                "INSERT OR IGNORE INTO runs VALUES (?, ?)",
                (manifest.run_id, fingerprint),
            )
        for item in plan.items:
            question = item.question
            saved = db.execute(
                "SELECT payload FROM results WHERE run_id = ? AND question_id = ?",
                (manifest.run_id, question.question_id),
            ).fetchone()
            if saved:
                record = ExecutionRecord.model_validate_json(saved[0])
                if (
                    record.failure is None
                    or not retry_failed
                    or not record.failure.retryable
                ):
                    records.append(record)
                    continue
            input_tokens = 0
            segment_ids: list[str] = []
            try:
                current_book = verified.get(question.book_id)
                if current_book is None:
                    raise ExecutionError(
                        "source_missing", "verified book is unavailable"
                    )
                prompt, tokens, segment_ids = assemble_context(
                    question.question, current_book, config, tokenizer, index
                )
                input_tokens = len(tokens)
                reply = adapter.complete(
                    {
                        "model_id": manifest.model_id,
                        "prompt": prompt,
                        "input_token_ids": tokens,
                        "max_output_tokens": config.max_output_tokens,
                        "generation_options": config.generation_options,
                    }
                )
                if (
                    len(
                        tokenizer.encode(" ".join([reply.answer, *reply.ordered_items]))
                    )
                    > config.max_output_tokens
                ):
                    raise ExecutionError(
                        "invalid_response", "answer exceeds the output budget"
                    )
                groups: dict[str, list[str]] = {}
                segments = {s.id: s for s in current_book.segments}
                for span in question.evidence:
                    sid: str | None = span.segment_id
                    visited: set[str] = set()
                    while sid is not None and sid in segments and sid not in visited:
                        visited.add(sid)
                        if sid in segment_ids:
                            groups.setdefault(sid, []).append(span.group_id)
                            break
                        sid = segments[sid].parent_id
                predicted_groups = sorted(
                    {
                        group
                        for sid in reply.evidence_segment_ids
                        for group in groups.get(sid, [f"unknown:{sid}"])
                    }
                )
                prediction = Prediction(
                    answer=reply.answer,
                    abstained=reply.abstained,
                    ordered_items=reply.ordered_items,
                    evidence_group_ids=predicted_groups,
                )
                record = ExecutionRecord(
                    question_id=question.question_id,
                    input_tokens=input_tokens,
                    segment_ids=segment_ids,
                    prediction=prediction,
                )
            except ExecutionError as error:
                record = ExecutionRecord(
                    question_id=question.question_id,
                    input_tokens=input_tokens,
                    segment_ids=segment_ids,
                    failure=error.failure,
                    prediction=Prediction(
                        status="failed", failure_reason=error.failure.category
                    ),
                )
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO results VALUES (?, ?, ?)",
                    (manifest.run_id, question.question_id, record.model_dump_json()),
                )
            records.append(record)
    output = EvaluationBundle.model_validate(
        {
            **plan.model_dump(),
            "items": [
                {**item.model_dump(), "prediction": record.prediction}
                for item, record in zip(plan.items, records, strict=True)
            ],
        }
    )
    return output, ExecutionReceipt(
        fingerprint=fingerprint, tokenizer_sha256=tokenizer.sha256, records=records
    )
