from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import sentencepiece as spm
from literature_eval.contracts import EvidenceSpan, Question, ReviewStatus, Split
from literature_eval.corpus import load_verified_book
from literature_eval.execution import (
    CommandAdapter,
    ExecutionConfig,
    ExecutionError,
    HttpAdapter,
    ModelTokenizer,
    assemble_context,
    execute_run,
)
from literature_eval.reporting import EvaluationBundle, RunManifest
from literature_eval.retrieval import build_index
from literature_eval.scoring import ScoringItem
from test_corpus_pipeline import make_book


@pytest.fixture
def setup_run(tmp_path: Path):
    processed, source = make_book(tmp_path, "1", "Mara met Ivo.\n\nLena visited Nora.")
    book = load_verified_book(processed, source)
    sentence = next(s for s in book.segments if s.kind == "sentence")
    training = tmp_path / "training.txt"
    training.write_text(
        "Mara met Ivo. Lena visited Nora. Question Context Answer passages.\n" * 50
    )
    prefix = tmp_path / "tokenizer"
    spm.SentencePieceTrainer.train(
        input=str(training),
        model_prefix=str(prefix),
        vocab_size=64,
        hard_vocab_limit=False,
        model_type="unigram",
        minloglevel=2,
    )
    tokenizer = prefix.with_suffix(".model")
    evidence = EvidenceSpan(
        segment_id=sentence.id,
        source_byte_start=sentence.source_byte_start,
        source_byte_end=sentence.source_byte_end,
        token_start=0,
        token_end=3,
        text_sha256=sentence.text_sha256,
        group_id="group",
    )
    question = Question(
        question_id="q1",
        book_id="1",
        split=Split.VALIDATION,
        task_category="relationship_tracking",
        question="Who did Mara meet?",
        reference_answer="Ivo",
        answerable=True,
        evidence=[evidence],
        construction_method="fixture",
        validation_status=ReviewStatus.APPROVED,
        release_id="release",
    )
    manifest = RunManifest(
        run_id="run",
        dataset_revision="revision",
        benchmark_release="release",
        run_kind="fixture",
        phase="development",
        split=Split.VALIDATION,
        model_id="fixture",
        execution_config={"placeholder": True},
    )
    plan = EvaluationBundle(
        manifest=manifest,
        items=[ScoringItem(question=question, passage_cluster_id="p")],
    )
    index = tmp_path / "index.sqlite"
    build_index([book], index)
    return processed, source, book, tokenizer, plan, index


def config(
    command: list[str], strategy: str = "full", window: int = 512
) -> ExecutionConfig:
    return ExecutionConfig.model_validate(
        {
            "adapter": "command",
            "adapter_revision": "fixture-v1",
            "command": command,
            "context_strategy": strategy,
            "context_window_tokens": window,
            "max_output_tokens": 16,
            "timeout_seconds": 2,
        }
    )


def test_execution_resume_budget_and_retrieval(tmp_path: Path, setup_run) -> None:
    processed, source, book, tokenizer, plan, index = setup_run
    counter = tmp_path / "calls"
    paragraph = next(s for s in book.segments if s.kind == "paragraph")
    script = (
        "import json,sys,pathlib; r=json.load(sys.stdin); "
        f"p=pathlib.Path({str(counter)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x'); "
        f"print(json.dumps({{'answer':'Ivo','evidence_segment_ids':[{paragraph.id!r}]}}))"
    )
    settings = config([sys.executable, "-c", script], "lexical")
    checkpoint = tmp_path / "checkpoint.sqlite"
    args = (plan, settings, tokenizer, {"1": (processed, source)}, index, checkpoint)
    output, receipt = execute_run(*args)
    assert output.items[0].prediction.answer == "Ivo"
    assert output.items[0].prediction.evidence_group_ids == ["group"]
    assert receipt.records[0].input_tokens > 0 and receipt.records[0].failure is None
    assert execute_run(*args)[1] == receipt
    assert counter.read_text() == "x"
    with pytest.raises(ValueError, match="different fingerprint"):
        execute_run(
            plan,
            config([sys.executable, "-c", script], "full"),
            tokenizer,
            {"1": (processed, source)},
            index,
            checkpoint,
        )
    with pytest.raises(ExecutionError, match="budget"):
        assemble_context(
            "Who did Mara meet?",
            book,
            config(["unused"], window=17),
            ModelTokenizer(tokenizer),
            None,
        )


def test_failures_are_checkpointed_and_retryable(tmp_path: Path, setup_run) -> None:
    processed, source, _, tokenizer, plan, index = setup_run
    bad = config([sys.executable, "-c", "print('invalid')"])
    checkpoint = tmp_path / "failure.sqlite"
    args = (plan, bad, tokenizer, {"1": (processed, source)}, index, checkpoint)
    output, receipt = execute_run(*args)
    assert output.items[0].prediction.status == "failed"
    assert receipt.records[0].failure.category == "invalid_response"
    assert execute_run(*args)[1] == receipt
    assert (
        execute_run(*args, retry_failed=True)[1].records[0].failure.category
        == "invalid_response"
    )
    timeout = bad.model_copy(
        update={
            "command": [sys.executable, "-c", "import time; time.sleep(2)"],
            "timeout_seconds": 0.05,
        }
    )
    with pytest.raises(ExecutionError) as error:
        CommandAdapter(timeout).complete({})
    assert error.value.failure.category == "adapter_timeout"
    missing = execute_run(plan, bad, tokenizer, {}, index, tmp_path / "missing.sqlite")[
        1
    ]
    assert missing.records[0].failure.category == "source_missing"


def test_http_adapter_and_endpoint_validation() -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"answer": data["prompt"]}).encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings = ExecutionConfig(
            adapter="http",
            adapter_revision="fixture",
            endpoint=f"http://127.0.0.1:{server.server_port}",
            context_strategy="full",
            context_window_tokens=100,
            max_output_tokens=10,
        )
        assert HttpAdapter(settings).complete({"prompt": "answer"}).answer == "answer"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    with pytest.raises(ValueError, match="HTTPS"):
        ExecutionConfig(
            adapter="http",
            adapter_revision="v1",
            endpoint="http://example.org",
            context_strategy="full",
            context_window_tokens=100,
            max_output_tokens=10,
        )


def test_execute_cli_writes_reportable_bundle_and_receipt(
    tmp_path: Path, setup_run
) -> None:
    processed, source, _, tokenizer, plan, index = setup_run
    plan_path = tmp_path / "plan.json"
    config_path = tmp_path / "config.json"
    output = tmp_path / "output.json"
    receipt = tmp_path / "receipt.json"
    plan_path.write_text(plan.model_dump_json())
    config_path.write_text(
        config(
            [sys.executable, "-c", "import json; print(json.dumps(dict(answer='Ivo')))"]
        ).model_dump_json()
    )
    executable = str(Path(sys.executable).parent / "lit-eval")
    import subprocess

    subprocess.run(
        [
            executable,
            "execute",
            "--plan",
            str(plan_path),
            "--config",
            str(config_path),
            "--tokenizer",
            str(tokenizer),
            "--book",
            "1",
            str(processed),
            str(source),
            "--checkpoint",
            str(tmp_path / "checkpoint.sqlite"),
            "--output",
            str(output),
            "--receipt",
            str(receipt),
            "--index",
            str(index),
        ],
        check=True,
    )
    assert (
        EvaluationBundle.model_validate_json(output.read_bytes())
        .items[0]
        .prediction.answer
        == "Ivo"
    )
    assert json.loads(receipt.read_text())["records"][0]["failure"] is None


def test_prepare_run_checks_frozen_release(tmp_path: Path, setup_run) -> None:
    _, _, _, _, plan, _ = setup_run
    release = {
        "release_id": "release",
        "questions": [plan.items[0].question.model_dump(mode="json")],
    }
    canonical = json.dumps(
        release, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    frozen = tmp_path / "release.json"
    frozen.write_text(
        json.dumps(
            {"release": release, "sha256": hashlib.sha256(canonical).hexdigest()}
        )
    )
    output = tmp_path / "plan.json"
    command = [
        str(Path(sys.executable).parent / "lit-eval"),
        "prepare-run",
        "--release",
        str(frozen),
        "--run-id",
        "run",
        "--dataset-revision",
        "revision",
        "--model-id",
        "fixture",
        "--phase",
        "development",
        "--split",
        "validation",
        "--output",
        str(output),
    ]
    subprocess.run(command, check=True)
    prepared = EvaluationBundle.model_validate_json(output.read_bytes())
    assert prepared.manifest.run_kind == "measured"
    assert prepared.items[0].question == plan.items[0].question
    frozen.write_text(json.dumps({"release": release, "sha256": "0" * 64}))
    assert subprocess.run(command, capture_output=True, check=False).returncode != 0
