from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contamination import audit_contamination
from .contracts import EvidenceSpan, Question, ReviewStatus, Split
from .corpus import load_verified_book, sha256
from .extraction import extract_book
from .scoring import normalize_answer

Role = Literal["developer", "curator"]
Decision = Literal["approved", "rejected"]
_ALLOWED: dict[str, set[Split]] = {
    "developer": {Split.TRAIN, Split.VALIDATION},
    "curator": set(Split),
}


class ManifestBook(BaseModel):
    book_id: str
    object_name: str
    generation: str = Field(min_length=1)
    expected_bytes: int
    md5_base64: str


class SourceManifest(BaseModel):
    dataset: Literal["PG-19"]
    split: Split
    upstream_revision: str = Field(min_length=1)
    books: list[ManifestBook]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: Question
    issues: list[str]
    source_sha256: str
    dataset_revision: str
    evidence_text: str


def _canonical(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def generate_candidates(
    processed: Path, source: Path, manifest_path: Path
) -> list[Candidate]:
    manifest = SourceManifest.model_validate_json(manifest_path.read_bytes())
    book = load_verified_book(processed, source)
    entries = [entry for entry in manifest.books if entry.book_id == book.book_id]
    if len(entries) != 1:
        raise ValueError("book must occur exactly once in the official split manifest")
    entry = entries[0]
    data = source.read_bytes()
    digest = base64.b64encode(
        hashlib.md5(data, usedforsecurity=False).digest()
    ).decode()
    if (
        not book.book_id.isdecimal()
        or entry.object_name != f"{manifest.split}/{book.book_id}.txt"
        or entry.expected_bytes != len(data)
        or entry.md5_base64 != digest
    ):
        raise ValueError("source does not match the official split manifest")
    extraction = extract_book(book)
    names = {entity.id: entity.name for entity in extraction.entities}
    sentences = {s.id: s for s in book.segments if s.kind == "sentence"}
    relations: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for h in extraction.hypotheses:
        if (
            h.kind == "relation"
            and h.subject_id
            and h.object_id
            and h.predicate in {"meet", "visit", "follow", "marry"}
        ):
            relations[(h.subject_id, h.predicate)].append(
                (h.object_id, h.evidence.segment_id)
            )
    result = []
    for (subject, predicate), occurrences in sorted(relations.items()):
        objects = {obj for obj, _ in occurrences}
        for obj in sorted(objects):
            segment_id = next(sid for candidate, sid in occurrences if candidate == obj)
            segment = sentences[segment_id]
            prefix = data[: segment.source_byte_start].decode().removeprefix("\ufeff")
            token_start = len(prefix.split())
            if prefix and not prefix[-1].isspace():
                token_start -= 1
            token_end = token_start + len(segment.text.split())
            if token_start < 0 or token_end <= token_start:
                continue
            question_text = f"Who did {names[subject]} {predicate}?"
            identity = _canonical(
                [manifest.split, book.book_id, subject, predicate, obj, segment_id]
            )
            ident = sha256(identity.encode())[:24]
            evidence = EvidenceSpan(
                segment_id=segment_id,
                source_byte_start=segment.source_byte_start,
                source_byte_end=segment.source_byte_end,
                token_start=token_start,
                token_end=token_end,
                text_sha256=segment.text_sha256,
                group_id=f"g-{ident}",
            )
            question = Question(
                question_id=f"q-{ident}",
                book_id=book.book_id,
                split=manifest.split,
                task_category="relationship_tracking",
                question=question_text,
                reference_answer=names[obj],
                answerable=True,
                evidence=[evidence],
                min_reasoning_hops=1,
                construction_method="relation-template-v1",
                validation_status=ReviewStatus.NEEDS_REVIEW,
            )
            issues = ["ambiguous_multiple_objects"] if len(objects) != 1 else []
            result.append(
                Candidate(
                    question=question,
                    issues=issues,
                    source_sha256=book.source_sha256,
                    evidence_text=segment.text,
                    dataset_revision=manifest.upstream_revision,
                )
            )
    return result


def _password(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def initialize_store(path: Path, username: str, password: str) -> None:
    if not username or len(password) < 12:
        raise ValueError(
            "username and a password of at least 12 characters are required"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE users (name TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL, hash BLOB NOT NULL);
                CREATE TABLE catalog (id TEXT PRIMARY KEY, split TEXT NOT NULL, object_name TEXT NOT NULL,
                    generation TEXT NOT NULL, size INTEGER NOT NULL, md5 TEXT NOT NULL, revision TEXT NOT NULL);
                CREATE TABLE books (id TEXT PRIMARY KEY, split TEXT NOT NULL, sha256 TEXT NOT NULL);
                CREATE TABLE candidates (id TEXT PRIMARY KEY, split TEXT NOT NULL, book_id TEXT NOT NULL,
                    normalized TEXT NOT NULL, payload TEXT NOT NULL, decision TEXT, reviewer TEXT, reason TEXT, reviewed_at TEXT);
                CREATE INDEX candidate_split ON candidates(split, decision);
                CREATE INDEX candidate_text ON candidates(normalized);
                CREATE TABLE releases (id TEXT PRIMARY KEY, splits TEXT NOT NULL, payload TEXT NOT NULL,
                    sha256 TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL);
            """)
            salt = secrets.token_bytes(32)
            db.execute(
                "INSERT INTO users VALUES (?, 'curator', ?, ?)",
                (username, salt, _password(password, salt)),
            )
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class BenchmarkStore:
    """Authenticated application-level access to a local benchmark store."""

    def __init__(self, path: Path, username: str, password: str):
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
        self.db.row_factory = sqlite3.Row
        row = self.db.execute(
            "SELECT role, salt, hash FROM users WHERE name = ?", (username,)
        ).fetchone()
        salt = row["salt"] if row else bytes(32)
        expected = row["hash"] if row else bytes(32)
        if not hmac.compare_digest(_password(password, salt), expected) or row is None:
            self.db.close()
            raise PermissionError("invalid credentials")
        self.username = username
        self.role = row["role"]
        self.allowed = _ALLOWED[self.role]

    def close(self) -> None:
        self.db.close()

    def _split(self, split: Split) -> None:
        if split not in self.allowed:
            raise PermissionError("split access denied")

    def _curator(self) -> None:
        if self.role != "curator":
            raise PermissionError("curator access required")

    def add_user(self, name: str, password: str, role: Role) -> None:
        self._curator()
        if not name or len(password) < 12 or role not in _ALLOWED:
            raise ValueError(
                "valid role, name and password of at least 12 characters required"
            )
        salt = secrets.token_bytes(32)
        with self.db:
            self.db.execute(
                "INSERT INTO users VALUES (?, ?, ?, ?)",
                (name, role, salt, _password(password, salt)),
            )

    def register_manifest(self, path: Path) -> int:
        self._curator()
        manifest = SourceManifest.model_validate_json(path.read_bytes())
        count = 0
        with self.db:
            for entry in manifest.books:
                if (
                    not entry.book_id.isdecimal()
                    or entry.expected_bytes <= 0
                    or entry.object_name != f"{manifest.split}/{entry.book_id}.txt"
                    or len(base64.b64decode(entry.md5_base64, validate=True)) != 16
                ):
                    raise ValueError("invalid official catalog entry")
                values = (
                    entry.book_id,
                    str(manifest.split),
                    entry.object_name,
                    entry.generation,
                    entry.expected_bytes,
                    entry.md5_base64,
                    manifest.upstream_revision,
                )
                existing = self.db.execute(
                    "SELECT * FROM catalog WHERE id = ?", (entry.book_id,)
                ).fetchone()
                if existing:
                    if tuple(existing) != values:
                        raise ValueError("conflicting catalog entry")
                else:
                    self.db.execute(
                        "INSERT INTO catalog VALUES (?, ?, ?, ?, ?, ?, ?)", values
                    )
                    count += 1
        return count

    def generate(self, processed: Path, source: Path, manifest: Path) -> int:
        declared = SourceManifest.model_validate_json(manifest.read_bytes())
        self._split(declared.split)
        book_id = json.loads(processed.read_bytes())["book_id"]
        entries = [entry for entry in declared.books if entry.book_id == book_id]
        row = self.db.execute(
            "SELECT * FROM catalog WHERE id = ?", (book_id,)
        ).fetchone()
        if row is None or len(entries) != 1:
            raise ValueError("book is not registered in the trusted catalog")
        entry = entries[0]
        if (
            row["split"],
            row["object_name"],
            row["generation"],
            row["size"],
            row["md5"],
            row["revision"],
        ) != (
            str(declared.split),
            entry.object_name,
            entry.generation,
            entry.expected_bytes,
            entry.md5_base64,
            declared.upstream_revision,
        ):
            raise ValueError("manifest conflicts with the trusted catalog")
        candidates = generate_candidates(processed, source, manifest)
        if not candidates:
            return 0
        book = candidates[0].question.book_id
        checksum = candidates[0].source_sha256
        with self.db:
            existing = self.db.execute(
                "SELECT split, sha256 FROM books WHERE id = ?", (book,)
            ).fetchone()
            if existing and (
                existing["split"] != declared.split or existing["sha256"] != checksum
            ):
                raise ValueError(
                    "book split or source revision conflicts with the store"
                )
            self.db.execute(
                "INSERT OR IGNORE INTO books VALUES (?, ?, ?)",
                (book, declared.split, checksum),
            )
            count = 0
            for candidate in candidates:
                q = candidate.question
                normalized = normalize_answer(q.question)
                if self.db.execute(
                    "SELECT 1 FROM candidates WHERE id = ?", (q.question_id,)
                ).fetchone():
                    continue
                # Check only accessible splits so development cannot inspect frozen questions.
                visible = tuple(sorted(self.allowed))
                marks = ",".join("?" for _ in visible)
                duplicate = self.db.execute(
                    f"SELECT 1 FROM candidates WHERE normalized = ? AND split IN ({marks})",
                    (normalized, *visible),
                ).fetchone()
                if duplicate:
                    candidate = candidate.model_copy(
                        update={"issues": [*candidate.issues, "duplicate_question"]}
                    )
                self.db.execute(
                    "INSERT INTO candidates(id, split, book_id, normalized, payload) VALUES (?, ?, ?, ?, ?)",
                    (
                        q.question_id,
                        q.split,
                        book,
                        normalized,
                        candidate.model_dump_json(),
                    ),
                )
                count += 1
        return count

    def list_candidates(
        self, split: Split, *, pending_only: bool = False
    ) -> list[dict[str, object]]:
        self._split(split)
        condition = " AND decision IS NULL" if pending_only else ""
        rows = self.db.execute(
            "SELECT payload, decision, reviewer, reason, reviewed_at FROM candidates WHERE split = ?"
            + condition
            + " ORDER BY id",
            (split,),
        ).fetchall()
        return [
            {
                "candidate": json.loads(row["payload"]),
                "decision": row["decision"],
                "reviewer": row["reviewer"],
                "reason": row["reason"],
                "reviewed_at": row["reviewed_at"],
            }
            for row in rows
        ]

    def decide(self, ident: str, decision: Decision, reason: str) -> None:
        visible = tuple(sorted(self.allowed))
        marks = ",".join("?" for _ in visible)
        with self.db:
            row = self.db.execute(
                f"SELECT payload, decision FROM candidates WHERE id = ? AND split IN ({marks})",
                (ident, *visible),
            ).fetchone()
            if row is None:
                raise PermissionError("candidate unavailable")
            if row["decision"] is not None:
                raise ValueError("candidate already reviewed")
            candidate = Candidate.model_validate_json(row["payload"])
            if decision not in ("approved", "rejected") or not reason.strip():
                raise ValueError("decision and rationale required")
            if decision == "approved" and candidate.issues:
                raise ValueError("resolve validation issues before approval")
            self.db.execute(
                "UPDATE candidates SET decision = ?, reviewer = ?, reason = ?, reviewed_at = ? WHERE id = ? AND decision IS NULL",
                (decision, self.username, reason, _now(), ident),
            )

    def freeze(self, release_id: str, splits: set[Split]) -> str:
        self._curator()
        if not release_id.strip() or not splits:
            raise ValueError("release ID and splits required")
        with self.db:
            if self.db.execute(
                "SELECT 1 FROM releases WHERE id = ?", (release_id,)
            ).fetchone():
                raise ValueError("release ID already exists")
            questions = []
            provenance = {}
            reviews = {}
            for split in sorted(splits):
                rows = self.db.execute(
                    "SELECT payload, reviewer, reason, reviewed_at FROM candidates WHERE split = ? AND decision = 'approved' ORDER BY id",
                    (split,),
                ).fetchall()
                if not rows:
                    raise ValueError(f"no approved candidates for {split}")
                for row in rows:
                    candidate = Candidate.model_validate_json(row["payload"])
                    if candidate.issues:
                        raise ValueError("release contains invalid candidates")
                    q = Question.model_validate(
                        {
                            **candidate.question.model_dump(),
                            "validation_status": "approved",
                            "release_id": release_id,
                        }
                    )
                    questions.append(q)
                    reviews[q.question_id] = {
                        "reviewer": row["reviewer"],
                        "reason": row["reason"],
                        "reviewed_at": row["reviewed_at"],
                    }
                    provenance[q.book_id] = {
                        "source_sha256": candidate.source_sha256,
                        "dataset_revision": candidate.dataset_revision,
                    }
            audit = audit_contamination(questions)
            if not audit.passed:
                raise ValueError("release contamination audit failed")
            selected_ids = {q.question_id for q in questions}
            all_questions = [
                Candidate.model_validate_json(row["payload"]).question
                for row in self.db.execute("SELECT payload FROM candidates ORDER BY id")
            ]
            by_id = {q.question_id: q for q in all_questions}
            leakage = audit_contamination(all_questions)
            if any(
                (
                    f.left_question_id in selected_ids
                    or f.right_question_id in selected_ids
                )
                and by_id[f.left_question_id].split != by_id[f.right_question_id].split
                for f in leakage.findings
            ):
                raise ValueError("release has cross-split contamination")
            payload = _canonical(
                {
                    "release_id": release_id,
                    "questions": [q.model_dump(mode="json") for q in questions],
                    "provenance": provenance,
                    "reviews": reviews,
                    "validation": audit.model_dump(mode="json"),
                }
            )
            checksum = sha256(payload.encode())
            self.db.execute(
                "INSERT INTO releases VALUES (?, ?, ?, ?, ?, ?)",
                (
                    release_id,
                    _canonical(sorted(splits)),
                    payload,
                    checksum,
                    self.username,
                    _now(),
                ),
            )
        return checksum

    def export(self, release_id: str) -> dict[str, object]:
        row = self.db.execute(
            "SELECT splits, payload, sha256 FROM releases WHERE id = ?", (release_id,)
        ).fetchone()
        if row is None or not set(json.loads(row["splits"])).issubset(self.allowed):
            raise PermissionError("release unavailable")
        if sha256(row["payload"].encode()) != row["sha256"]:
            raise ValueError("release checksum mismatch")
        return {"sha256": row["sha256"], "release": json.loads(row["payload"])}
