from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from literature_eval.corpus import load_verified_book, sha256
from literature_eval.extraction import (
    ExtractionBundle,
    extract_book,
    review_hypothesis,
    verify_extraction_source,
)
from literature_eval.retrieval import build_index, search_index
from pydantic import ValidationError


def make_book(root: Path, book_id: str, text: str) -> tuple[Path, Path]:
    source = root / f"{book_id}.txt"
    processed = root / f"{book_id}.json"
    data = text.encode()
    source.write_bytes(data)
    segments = []
    for number, match in enumerate(re.finditer(r"[^\n]+", text)):
        paragraph = match.group()
        if not paragraph.strip():
            continue
        start = len(text[: match.start()].encode())
        paragraph_id = f"{book_id}-p{number}"

        def segment(
            ident: str, kind: str, value: str, offset: int, parent: str | None
        ) -> dict[str, object]:
            return {
                "id": ident,
                "book_id": book_id,
                "parent_id": parent,
                "kind": kind,
                "source_byte_start": offset,
                "source_byte_end": offset + len(value.encode()),
                "text_sha256": sha256(value.encode()),
                "text": value,
            }

        segments.append(segment(paragraph_id, "paragraph", paragraph, start, None))
        for index, sentence in enumerate(re.finditer(r"[^.!?]+[.!?]", paragraph)):
            raw = sentence.group()
            value = raw.strip()
            char_start = sentence.start() + len(raw) - len(raw.lstrip())
            offset = start + len(paragraph[:char_start].encode())
            segments.append(
                segment(
                    f"{paragraph_id}-s{index}", "sentence", value, offset, paragraph_id
                )
            )
    processed.write_text(
        json.dumps(
            {
                "book_id": book_id,
                "source_sha256": sha256(data),
                "byte_length": len(data),
                "segments": segments,
            }
        ),
        encoding="utf-8",
    )
    return processed, source


def test_extraction_links_unicode_aliases_events_and_relations(tmp_path: Path) -> None:
    processed, source = make_book(
        tmp_path,
        "one",
        "Élodie, called Lía, arrived.\n\nMara met Ivo. She opened the gate.",
    )
    book = load_verified_book(processed, source)
    bundle = extract_book(book)
    assert bundle == extract_book(book)
    assert {h.kind for h in bundle.hypotheses} == {
        "entity",
        "alias",
        "event",
        "relation",
    }
    assert {"Élodie", "Lía", "Mara", "Ivo"} <= {e.name for e in bundle.entities}
    assert any(
        h.kind == "relation" and h.predicate == "meet" for h in bundle.hypotheses
    )
    data = source.read_bytes()
    verify_extraction_source(bundle, data)
    with pytest.raises(ValueError, match="source SHA-256"):
        verify_extraction_source(bundle, data + b"!")
    for hypothesis in bundle.hypotheses:
        for link in (hypothesis.evidence, hypothesis.trigger):
            assert (
                data[link.source_byte_start : link.source_byte_end].decode()
                == link.text
            )
    for entity in bundle.entities:
        for mention in entity.mentions:
            assert (
                data[mention.source_byte_start : mention.source_byte_end].decode()
                == mention.text
            )
    hypothesis = bundle.hypotheses[0]
    reviewed = review_hypothesis(
        bundle, hypothesis.id, "approved", "reader", "Checked the passage"
    )
    updated = next(h for h in reviewed.hypotheses if h.id == hypothesis.id)
    assert updated.status == "approved" and updated.reviews[0].reviewer == "reader"
    assert hypothesis.status == "pending"
    rejected = review_hypothesis(
        reviewed, hypothesis.id, "rejected", "reader", "Reconsidered"
    )
    assert len(rejected.hypotheses[0].reviews) == 2
    with pytest.raises(ValueError, match="unknown hypothesis"):
        review_hypothesis(bundle, "missing", "approved", "reader", "Checked")
    with pytest.raises(ValidationError):
        review_hypothesis(bundle, hypothesis.id, "approved", "", "Checked")


def test_source_and_segment_tampering_is_rejected(tmp_path: Path) -> None:
    processed, source = make_book(tmp_path, "one", "Mara met Ivo.")
    original = source.read_bytes()
    source.write_bytes(original + b"!")
    with pytest.raises(ValueError, match="source length or SHA"):
        load_verified_book(processed, source)
    source.write_bytes(original)
    payload = json.loads(processed.read_text())
    payload["segments"][0]["text"] = "Changed"
    processed.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="source mismatch"):
        load_verified_book(processed, source)


def test_index_ranking_filtering_pagination_and_atomic_failure(tmp_path: Path) -> None:
    first = load_verified_book(
        *make_book(tmp_path, "one", "Mara carried a brass key.\n\nIvo found the key.")
    )
    second = load_verified_book(
        *make_book(
            tmp_path, "two", "Élodie opened the gate.\n\nThe brass key returned."
        )
    )
    index = tmp_path / "passages.sqlite"
    build_index([second, first], index)
    page = search_index(index, "brass key", limit=1)
    assert page.total == 3 and len(page.hits) == 1
    assert page.hits[0].source_sha256 in (first.source_sha256, second.source_sha256)
    next_page = search_index(index, "brass key", limit=1, offset=1)
    assert page.hits[0].segment_id != next_page.hits[0].segment_id
    assert search_index(index, "key", book_id="one").total == 2
    assert search_index(index, "elodie").hits[0].book_id == "two"
    assert search_index(index, '"; DROP TABLE passages; --').total == 0
    with pytest.raises(ValueError, match="unique book"):
        build_index([first, first], index)
    with pytest.raises(ValueError, match="no paragraph"):
        build_index([first.model_copy(update={"segments": []})], index)
    assert search_index(index, "key").total == 3
    with pytest.raises(ValueError, match="limit"):
        search_index(index, "key", limit=0)
    with pytest.raises(sqlite3.OperationalError):
        search_index(tmp_path / "missing.sqlite", "key")
    assert not (tmp_path / "missing.sqlite").exists()


def test_corpus_cli_round_trip(tmp_path: Path) -> None:
    processed, source = make_book(tmp_path, "one", "Mara met Ivo.")
    executable = str(Path(sys.executable).parent / "lit-eval")
    extracted = tmp_path / "extracted.json"
    reviewed = tmp_path / "reviewed.json"
    index = tmp_path / "index.sqlite"
    subprocess.run(
        [
            executable,
            "extract",
            "--processed",
            str(processed),
            "--source",
            str(source),
            "--output",
            str(extracted),
        ],
        check=True,
    )
    bundle = ExtractionBundle.model_validate_json(extracted.read_bytes())
    subprocess.run(
        [
            executable,
            "review-hypothesis",
            "--input",
            str(extracted),
            "--source",
            str(source),
            "--output",
            str(reviewed),
            "--id",
            bundle.hypotheses[0].id,
            "--decision",
            "approved",
            "--reviewer",
            "reader",
            "--rationale",
            "Checked",
        ],
        check=True,
    )
    assert (
        ExtractionBundle.model_validate_json(reviewed.read_bytes()).hypotheses[0].status
        == "approved"
    )
    subprocess.run(
        [
            executable,
            "index-build",
            "--book",
            str(processed),
            str(source),
            "--output",
            str(index),
        ],
        check=True,
    )
    result = subprocess.run(
        [executable, "search", "--index", str(index), "--query", "Mara"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(result.stdout)["hits"][0]["book_id"] == "one"
    rejected = subprocess.run(
        [
            executable,
            "extract",
            "--processed",
            str(processed),
            "--source",
            str(source),
            "--output",
            str(source),
        ],
        capture_output=True,
        check=False,
    )
    assert rejected.returncode != 0 and source.read_text() == "Mara met Ivo."
