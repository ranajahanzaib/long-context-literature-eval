from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

from pydantic import BaseModel

from .corpus import load_verified_book
from .extraction import (
    ExtractionBundle,
    extract_book,
    review_hypothesis,
    verify_extraction_source,
)
from .retrieval import build_index, search_index


def add_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    extract = subparsers.add_parser(
        "extract", help="propose source-linked literary hypotheses"
    )
    extract.add_argument("--processed", type=Path, required=True)
    extract.add_argument("--source", type=Path, required=True)
    extract.add_argument("--output", type=Path, required=True)

    review = subparsers.add_parser(
        "review-hypothesis", help="record a hypothesis review"
    )
    review.add_argument("--input", type=Path, required=True)
    review.add_argument("--source", type=Path, required=True)
    review.add_argument("--output", type=Path, required=True)
    review.add_argument("--id", required=True)
    review.add_argument("--decision", choices=("approved", "rejected"), required=True)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--rationale", required=True)

    index = subparsers.add_parser("index-build", help="build a passage search index")
    index.add_argument(
        "--book",
        type=Path,
        nargs=2,
        action="append",
        required=True,
        metavar=("PROCESSED", "SOURCE"),
    )
    index.add_argument("--output", type=Path, required=True)

    search = subparsers.add_parser("search", help="search a passage index")
    search.add_argument("--index", type=Path, required=True)
    search.add_argument("--query", required=True)
    search.add_argument("--book-id")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--offset", type=int, default=0)


def _distinct(output: Path, inputs: list[Path]) -> None:
    if output.resolve() in {path.resolve() for path in inputs}:
        raise ValueError(
            "output must be different from the source and processed inputs"
        )


def _write_json(output: Path, value: BaseModel) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=output.name + ".", suffix=".tmp", dir=output.parent
    )
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(value.model_dump_json(indent=2) + "\n")
        os.replace(path, output)
    finally:
        path.unlink(missing_ok=True)


def run_command(args: argparse.Namespace) -> None:
    if args.command == "extract":
        _distinct(args.output, [args.processed, args.source])
        _write_json(
            args.output, extract_book(load_verified_book(args.processed, args.source))
        )
    elif args.command == "review-hypothesis":
        _distinct(args.output, [args.source])
        bundle = ExtractionBundle.model_validate_json(args.input.read_bytes())
        verify_extraction_source(bundle, args.source.read_bytes())
        updated = review_hypothesis(
            bundle, args.id, args.decision, args.reviewer, args.rationale
        )
        _write_json(args.output, updated)
    elif args.command == "index-build":
        pairs: list[tuple[Path, Path]] = [(pair[0], pair[1]) for pair in args.book]
        _distinct(args.output, [path for pair in pairs for path in pair])
        build_index(
            [load_verified_book(processed, source) for processed, source in pairs],
            args.output,
        )
    elif args.command == "search":
        page = search_index(
            args.index,
            args.query,
            book_id=args.book_id,
            limit=args.limit,
            offset=args.offset,
        )
        print(page.model_dump_json(indent=2))
    else:
        raise ValueError("unknown corpus command")
