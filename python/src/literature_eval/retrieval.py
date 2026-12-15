from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .corpus import CorpusBook

INDEX_VERSION = 1


class SearchHit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    book_id: str
    source_sha256: str
    segment_id: str
    source_byte_start: int
    source_byte_end: int
    text_sha256: str
    text: str
    score: float


class SearchPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    total: int = Field(ge=0)
    limit: int
    offset: int
    hits: list[SearchHit]


def build_index(books: list[CorpusBook], output: Path) -> None:
    """Atomically build a lexical index over source-verified paragraph segments."""
    if not books or len({book.book_id for book in books}) != len(books):
        raise ValueError("provide at least one book with unique book IDs")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=output.name + ".", suffix=".tmp", dir=output.parent
    )
    os.close(fd)
    path = Path(temporary)
    try:
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA user_version = 1;
                CREATE TABLE books (
                    book_id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL
                );
                CREATE TABLE passages (
                    book_id TEXT NOT NULL REFERENCES books(book_id),
                    segment_id TEXT NOT NULL,
                    source_byte_start INTEGER NOT NULL,
                    source_byte_end INTEGER NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    text TEXT NOT NULL,
                    UNIQUE(book_id, segment_id)
                );
                CREATE VIRTUAL TABLE passage_search USING fts5(
                    text, content='passages', content_rowid='rowid',
                    tokenize='unicode61 remove_diacritics 2'
                );
            """)
            count = 0
            with db:
                for book in sorted(books, key=lambda item: item.book_id):
                    db.execute(
                        "INSERT INTO books VALUES (?, ?)",
                        (book.book_id, book.source_sha256),
                    )
                    passages = sorted(
                        (s for s in book.segments if s.kind == "paragraph"),
                        key=lambda s: (s.source_byte_start, s.id),
                    )
                    for segment in passages:
                        cursor = db.execute(
                            "INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                book.book_id,
                                segment.id,
                                segment.source_byte_start,
                                segment.source_byte_end,
                                segment.text_sha256,
                                segment.text,
                            ),
                        )
                        db.execute(
                            "INSERT INTO passage_search(rowid, text) VALUES (?, ?)",
                            (cursor.lastrowid, segment.text),
                        )
                        count += 1
                if not count:
                    raise ValueError("no paragraph passages to index")
            db.execute("INSERT INTO passage_search(passage_search) VALUES ('optimize')")
            db.commit()
        os.replace(path, output)
    finally:
        path.unlink(missing_ok=True)


def search_index(
    index: Path,
    query: str,
    *,
    book_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> SearchPage:
    """Search literal words with BM25 ranking and stable pagination."""
    if not 1 <= limit <= 100 or offset < 0 or len(query) > 4096:
        raise ValueError("invalid search limit, offset or query length")
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold(), re.UNICODE)))
    if len(terms) > 64:
        raise ValueError("search supports at most 64 distinct terms")
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
            raise ValueError("unsupported passage index version")
        if not terms:
            return SearchPage(total=0, limit=limit, offset=offset, hits=[])
        expression = " OR ".join('"' + term + '"' for term in terms)
        where = (
            "FROM passage_search JOIN passages p ON p.rowid = passage_search.rowid "
            "JOIN books b ON b.book_id = p.book_id WHERE passage_search MATCH ?"
        )
        params: list[str | int] = [expression]
        if book_id is not None:
            where += " AND p.book_id = ?"
            params.append(book_id)
        total = db.execute("SELECT count(*) " + where, params).fetchone()[0]
        rows = db.execute(
            "SELECT p.book_id, b.source_sha256, p.segment_id, p.source_byte_start, p.source_byte_end, "
            "p.text_sha256, p.text, bm25(passage_search) AS rank "
            + where
            + " ORDER BY rank, p.book_id, p.source_byte_start, p.segment_id LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    hits = [
        SearchHit(
            book_id=row[0],
            source_sha256=row[1],
            segment_id=row[2],
            source_byte_start=row[3],
            source_byte_end=row[4],
            text_sha256=row[5],
            text=row[6],
            score=-row[7],
        )
        for row in rows
    ]
    return SearchPage(total=total, limit=limit, offset=offset, hits=hits)
