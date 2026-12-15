from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from .benchmark_cli import add_benchmark_commands, run_benchmark
from .contamination import audit_contamination
from .contracts import EvidenceSpan, Question
from .corpus_cli import add_commands, run_command
from .distance import measure_distances
from .execution_cli import add_execution_command, prepare_run, run_execution
from .reporting import EvaluationBundle, build_report


def _read_json(path: str) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("input JSON must contain an object")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="lit-eval",
        description="Validate benchmark records, inspect distances and report scores.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser(
        "validate-question", help="validate a question JSON object"
    )
    validate.add_argument("input")
    distance = subparsers.add_parser(
        "distance", help="calculate explicit context-distance measures"
    )
    distance.add_argument(
        "input",
        help="JSON with evidence, document_token_count, query_token_position, and optional answer_token_position/context_window",
    )
    report = subparsers.add_parser(
        "report", help="score a run and produce a reproducible report"
    )
    report.add_argument("input", help="evaluation bundle JSON")
    report.add_argument("--output", help="write JSON to this path instead of stdout")
    audit = subparsers.add_parser(
        "audit-contamination", help="inspect split leakage findings"
    )
    audit.add_argument("input", help="evaluation bundle JSON")
    add_commands(subparsers)
    add_benchmark_commands(subparsers)
    add_execution_command(subparsers)
    args = parser.parse_args()
    if args.command == "validate-question":
        record = Question.model_validate(_read_json(args.input))
        print(json.dumps(record.model_dump(mode="json"), ensure_ascii=False, indent=2))
    elif args.command in ("report", "audit-contamination"):
        try:
            bundle = EvaluationBundle.model_validate(_read_json(args.input))
            if args.command == "audit-contamination":
                result = audit_contamination(
                    [item.question for item in bundle.items]
                    + bundle.comparison_questions,
                    near_duplicate_threshold=bundle.manifest.near_duplicate_threshold,
                )
                print(result.model_dump_json(indent=2))
                if not result.passed:
                    raise SystemExit(1)
                return
            report_result = build_report(bundle).model_dump_json(indent=2)
            if args.output:
                path = Path(args.output)
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=path.parent, delete=False
                ) as temporary:
                    temp_path = Path(temporary.name)
                    try:
                        temporary.write(report_result + "\n")
                        temporary.flush()
                    except BaseException:
                        temp_path.unlink(missing_ok=True)
                        raise
                try:
                    os.replace(temp_path, path)
                finally:
                    temp_path.unlink(missing_ok=True)
            else:
                print(report_result)
        except (ValueError, OSError, TypeError) as error:
            parser.error(str(error))
    elif args.command in ("execute", "prepare-run"):
        try:
            if args.command == "prepare-run":
                prepare_run(args)
            else:
                run_execution(args)
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as error:
            parser.error(str(error))
    elif args.command.startswith("bench-"):
        try:
            run_benchmark(args)
        except (ValueError, TypeError, OSError, sqlite3.Error, EOFError) as error:
            parser.error(str(error))
    elif args.command in ("extract", "review-hypothesis", "index-build", "search"):
        try:
            run_command(args)
        except (ValueError, OSError, sqlite3.Error) as error:
            parser.error(str(error))
    else:
        payload = _read_json(args.input)
        evidence = [
            EvidenceSpan.model_validate(item) for item in payload.get("evidence", [])
        ]
        metrics = measure_distances(
            evidence,
            document_token_count=payload["document_token_count"],
            query_token_position=payload["query_token_position"],
            answer_token_position=payload.get("answer_token_position"),
            context_window=tuple(payload["context_window"])
            if payload.get("context_window") is not None
            else None,
        )
        print(json.dumps(metrics.model_dump(mode="json"), ensure_ascii=False, indent=2))
