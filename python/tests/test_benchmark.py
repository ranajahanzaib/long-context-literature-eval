from __future__ import annotations

import base64
import hashlib
import json
from contextlib import closing
from pathlib import Path

import pytest
from literature_eval.benchmark import (
    BenchmarkStore,
    generate_candidates,
    initialize_store,
)
from literature_eval.contracts import Split
from test_corpus_pipeline import make_book

PASSWORD = "a sufficiently long password"


def fixture(root: Path, book: str, split: str, text: str) -> tuple[Path, Path, Path]:
    processed, source = make_book(root, book, text)
    data = source.read_bytes()
    manifest = root / f"{book}-manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "dataset": "PG-19",
                "split": split,
                "upstream_revision": "fixture-revision",
                "books": [
                    {
                        "book_id": book,
                        "object_name": f"{split}/{book}.txt",
                        "generation": "1",
                        "expected_bytes": len(data),
                        "md5_base64": base64.b64encode(
                            hashlib.md5(data, usedforsecurity=False).digest()
                        ).decode(),
                    }
                ],
            }
        )
    )
    return processed, source, manifest


def test_generation_checks_source_manifest_and_ambiguity(tmp_path: Path) -> None:
    processed, source, manifest = fixture(
        tmp_path, "1", "train", "Mara met Ivo. Mara met Lena."
    )
    candidates = generate_candidates(processed, source, manifest)
    assert len(candidates) == 2
    assert all("ambiguous_multiple_objects" in c.issues for c in candidates)
    assert all(c.evidence_text for c in candidates)
    source.write_text("Changed")
    with pytest.raises(ValueError, match="source length"):
        generate_candidates(processed, source, manifest)


def test_store_access_review_and_immutable_release(tmp_path: Path) -> None:
    train = fixture(tmp_path, "1", "train", "Mara met Ivo.")
    test = fixture(tmp_path, "2", "test", "Lena visited Nora.")
    path = tmp_path / "bench.sqlite"
    initialize_store(path, "curator", PASSWORD)
    with closing(BenchmarkStore(path, "curator", PASSWORD)) as curator:
        curator.add_user("dev", PASSWORD, "developer")
        curator.register_manifest(train[2])
        curator.register_manifest(test[2])
        assert curator.generate(*test) == 1
        test_id = curator.list_candidates(Split.TEST)[0]["candidate"]["question"][
            "question_id"
        ]
        curator.decide(test_id, "approved", "Checked evidence")
        checksum = curator.freeze("final-1", {Split.TEST})
        assert curator.export("final-1")["sha256"] == checksum
        with pytest.raises(ValueError, match="already exists"):
            curator.freeze("final-1", {Split.TEST})
    with pytest.raises(PermissionError):
        BenchmarkStore(path, "dev", "wrong")
    with closing(BenchmarkStore(path, "dev", PASSWORD)) as dev:
        with pytest.raises(PermissionError):
            dev.list_candidates(Split.TEST)
        with pytest.raises(PermissionError):
            dev.decide(test_id, "approved", "No")
        with pytest.raises(PermissionError):
            dev.export("final-1")
        with pytest.raises(PermissionError):
            dev.freeze("x", {Split.TRAIN})
        with pytest.raises(PermissionError):
            dev.register_manifest(train[2])
        with pytest.raises(PermissionError):
            dev.generate(*test)
        assert dev.generate(*train) == 1
        assert dev.generate(*train) == 0
        ident = dev.list_candidates(Split.TRAIN)[0]["candidate"]["question"][
            "question_id"
        ]
        dev.decide(ident, "approved", "Checked source")
        with pytest.raises(ValueError, match="already reviewed"):
            dev.decide(ident, "rejected", "Changed mind")


def test_catalog_prevents_relabeling_frozen_books(tmp_path: Path) -> None:
    processed, source, manifest = fixture(tmp_path, "2", "test", "Lena visited Nora.")
    path = tmp_path / "bench.sqlite"
    initialize_store(path, "curator", PASSWORD)
    with closing(BenchmarkStore(path, "curator", PASSWORD)) as curator:
        curator.register_manifest(manifest)
        curator.add_user("dev", PASSWORD, "developer")
    payload = json.loads(manifest.read_text())
    payload["split"] = "train"
    payload["books"][0]["object_name"] = "train/2.txt"
    manifest.write_text(json.dumps(payload))
    with (
        closing(BenchmarkStore(path, "dev", PASSWORD)) as dev,
        pytest.raises(ValueError, match="trusted catalog"),
    ):
        dev.generate(processed, source, manifest)


def test_freeze_checks_other_splits_even_when_not_packaged(tmp_path: Path) -> None:
    test = fixture(tmp_path, "2", "test", "Mara met Ivo.")
    train = fixture(tmp_path, "1", "train", "Mara met Lena.")
    path = tmp_path / "bench.sqlite"
    initialize_store(path, "curator", PASSWORD)
    with closing(BenchmarkStore(path, "curator", PASSWORD)) as curator:
        curator.register_manifest(test[2])
        curator.register_manifest(train[2])
        curator.generate(*test)
        curator.generate(*train)
        ident = curator.list_candidates(Split.TEST)[0]["candidate"]["question"][
            "question_id"
        ]
        curator.decide(ident, "approved", "Checked")
        with pytest.raises(ValueError, match="cross-split contamination"):
            curator.freeze("final", {Split.TEST})
