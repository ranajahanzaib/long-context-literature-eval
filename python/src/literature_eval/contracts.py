from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Split(StrEnum):
    TRAIN = "train"
    VALIDATION = "validation"
    TEST = "test"


class ReviewStatus(StrEnum):
    CANDIDATE = "candidate"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class EvidenceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    segment_id: str = Field(min_length=1)
    source_byte_start: Annotated[int, Field(ge=0)]
    source_byte_end: Annotated[int, Field(gt=0)]
    token_start: Annotated[int, Field(ge=0)]
    token_end: Annotated[int, Field(gt=0)]
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    group_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def ordered_ranges(self) -> EvidenceSpan:
        if self.source_byte_end <= self.source_byte_start:
            raise ValueError("source byte range must be non-empty and half-open")
        if self.token_end <= self.token_start:
            raise ValueError("token range must be non-empty and half-open")
        return self


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question_id: str = Field(min_length=1)
    book_id: str = Field(min_length=1)
    split: Split
    task_category: str = Field(min_length=1)
    question: str = Field(min_length=8)
    reference_answer: str = Field(min_length=1)
    accepted_answers: list[str] = Field(default_factory=list)
    answerable: bool
    evidence: list[EvidenceSpan]
    min_reasoning_hops: Annotated[int, Field(ge=0)] = 0
    construction_method: str = Field(min_length=1)
    validation_status: ReviewStatus = ReviewStatus.CANDIDATE
    release_id: str | None = None

    @model_validator(mode="after")
    def evidence_matches_answerability(self) -> Question:
        if self.answerable and not self.evidence:
            raise ValueError("answerable questions require at least one evidence span")
        if not self.answerable and self.evidence:
            raise ValueError(
                "unanswerable questions cannot require supporting evidence"
            )
        groups = {span.group_id for span in self.evidence}
        if self.min_reasoning_hops > len(groups):
            raise ValueError(
                "reasoning hops cannot exceed the number of evidence groups"
            )
        if self.validation_status == ReviewStatus.APPROVED and not self.release_id:
            raise ValueError("approved questions must belong to a frozen release")
        return self
