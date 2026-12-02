from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .contracts import EvidenceSpan, Question
from .distance import measure_distances


def _read_json(path: str) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("input JSON must contain an object")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="lit-eval",
        description="Validate benchmark records and inspect evidence distance.",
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
    args = parser.parse_args()
    if args.command == "validate-question":
        record = Question.model_validate(_read_json(args.input))
        print(json.dumps(record.model_dump(mode="json"), ensure_ascii=False, indent=2))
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
