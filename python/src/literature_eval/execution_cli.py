from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from .contracts import Question, ReviewStatus, Split
from .corpus import sha256
from .execution import ExecutionConfig, execute_run
from .reporting import EvaluationBundle, RunManifest
from .scoring import ScoringItem


def add_execution_command(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    prepare = subparsers.add_parser(
        "prepare-run", help="prepare a frozen release for execution"
    )
    prepare.add_argument("--release", type=Path, required=True)
    prepare.add_argument("--comparison", type=Path, action="append", default=[])
    prepare.add_argument(
        "--orders", type=Path, help="JSON mapping question IDs to reference orders"
    )
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--dataset-revision", required=True)
    prepare.add_argument("--model-id", required=True)
    prepare.add_argument("--phase", choices=("development", "final"), required=True)
    prepare.add_argument(
        "--split", choices=tuple(s.value for s in Split), required=True
    )
    prepare.add_argument("--output", type=Path, required=True)
    command = subparsers.add_parser(
        "execute", help="run or resume a verified evaluation plan"
    )
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--config", type=Path, required=True)
    command.add_argument("--tokenizer", type=Path, required=True)
    command.add_argument(
        "--book",
        nargs=3,
        action="append",
        required=True,
        metavar=("ID", "PROCESSED", "SOURCE"),
    )
    command.add_argument("--index", type=Path)
    command.add_argument("--checkpoint", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--receipt", type=Path, required=True)
    command.add_argument("--retry-failed", action="store_true")


def _write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(data + "\n")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def run_execution(args: argparse.Namespace) -> None:
    pairs: list[list[str]] = args.book
    books = {
        ident: (Path(processed), Path(source)) for ident, processed, source in pairs
    }
    if len(books) != len(pairs):
        raise ValueError("duplicate book IDs")
    inputs = {
        args.plan.resolve(),
        args.config.resolve(),
        args.tokenizer.resolve(),
        args.checkpoint.resolve(),
    }
    inputs.update(path.resolve() for pair in books.values() for path in pair)
    if args.index:
        inputs.add(args.index.resolve())
    outputs = [args.output.resolve(), args.receipt.resolve()]
    if len(set(outputs)) != 2 or inputs.intersection(outputs):
        raise ValueError(
            "output and receipt must be distinct from each other and inputs"
        )
    plan = EvaluationBundle.model_validate_json(args.plan.read_bytes())
    config = ExecutionConfig.model_validate_json(args.config.read_bytes())
    result, receipt = execute_run(
        plan,
        config,
        args.tokenizer,
        books,
        args.index,
        args.checkpoint,
        retry_failed=args.retry_failed,
    )
    _write(args.output, result.model_dump_json(indent=2))
    _write(args.receipt, receipt.model_dump_json(indent=2))


def _release(path: Path) -> tuple[str, list[Question]]:
    wrapper = json.loads(path.read_bytes())
    release = wrapper["release"]
    encoded = json.dumps(
        release,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    if sha256(encoded) != wrapper["sha256"]:
        raise ValueError("frozen release checksum mismatch")
    questions = [Question.model_validate(q) for q in release["questions"]]
    if any(
        q.validation_status != ReviewStatus.APPROVED
        or q.release_id != release["release_id"]
        for q in questions
    ):
        raise ValueError("release contains unapproved or mismatched questions")
    return str(release["release_id"]), questions


def prepare_run(args: argparse.Namespace) -> None:
    inputs = {args.release.resolve(), *(path.resolve() for path in args.comparison)}
    if args.orders:
        inputs.add(args.orders.resolve())
    if args.output.resolve() in inputs:
        raise ValueError("plan output must differ from inputs")
    release_id, questions = _release(args.release)
    comparisons = [q for path in args.comparison for q in _release(path)[1]]
    orders = json.loads(args.orders.read_bytes()) if args.orders else {}
    selected = [q for q in questions if q.split == Split(args.split)]
    if not selected:
        raise ValueError("release contains no questions for the requested split")
    manifest = RunManifest(
        run_id=args.run_id,
        dataset_revision=args.dataset_revision,
        benchmark_release=release_id,
        run_kind="measured",
        phase=args.phase,
        split=Split(args.split),
        model_id=args.model_id,
        execution_config={"state": "prepared"},
    )
    items = [
        ScoringItem(
            question=q,
            passage_cluster_id=q.evidence[0].segment_id
            if q.evidence
            else q.question_id,
            reference_order=orders.get(q.question_id),
        )
        for q in selected
    ]
    plan = EvaluationBundle(
        manifest=manifest, items=items, comparison_questions=comparisons
    )
    _write(args.output, plan.model_dump_json(indent=2))
