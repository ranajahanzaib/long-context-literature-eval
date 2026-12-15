from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CorpusSegment(BaseModel):
    """The source-linked fields used from a processed book."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str = Field(min_length=1)
    book_id: str = Field(min_length=1)
    parent_id: str | None = None
    kind: str
    source_byte_start: int = Field(ge=0)
    source_byte_end: int = Field(gt=0)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    text: str

    @model_validator(mode="after")
    def ordered(self) -> CorpusSegment:
        if self.source_byte_end <= self.source_byte_start:
            raise ValueError("segment byte range must be nonempty")
        return self


class CorpusBook(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    book_id: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    byte_length: int = Field(ge=0)
    segments: list[CorpusSegment]

    @model_validator(mode="after")
    def validate_links(self) -> CorpusBook:
        by_id = {segment.id: segment for segment in self.segments}
        if len(by_id) != len(self.segments):
            raise ValueError("duplicate segment IDs")
        for segment in self.segments:
            if (
                segment.book_id != self.book_id
                or segment.source_byte_end > self.byte_length
            ):
                raise ValueError(
                    "segment does not belong to the book or exceeds its source"
                )
            if segment.parent_id is not None:
                parent = by_id.get(segment.parent_id)
                if parent is None or not (
                    parent.source_byte_start <= segment.source_byte_start
                    and segment.source_byte_end <= parent.source_byte_end
                ):
                    raise ValueError("invalid segment parent or range")
        return self


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_verified_book(processed: Path, source: Path) -> CorpusBook:
    book = CorpusBook.model_validate_json(processed.read_bytes())
    data = source.read_bytes()
    if len(data) != book.byte_length or sha256(data) != book.source_sha256:
        raise ValueError("source length or SHA-256 does not match the processed book")
    for segment in book.segments:
        passage = data[segment.source_byte_start : segment.source_byte_end]
        if (
            passage.decode("utf-8", errors="strict") != segment.text
            or sha256(passage) != segment.text_sha256
        ):
            raise ValueError(f"source mismatch for segment {segment.id}")
    return book
