import hashlib

import pytest
from literature_eval.contracts import EvidenceSpan, Question, ReviewStatus
from literature_eval.evidence import verify_evidence
from pydantic import ValidationError


def make_span(
    source: bytes,
    start: int,
    end: int,
    token_start: int,
    token_end: int,
    group: str = "g1",
) -> EvidenceSpan:
    return EvidenceSpan(
        segment_id="seg-1",
        source_byte_start=start,
        source_byte_end=end,
        token_start=token_start,
        token_end=token_end,
        text_sha256=hashlib.sha256(source[start:end]).hexdigest(),
        group_id=group,
    )


def test_question_requires_evidence_when_answerable() -> None:
    with pytest.raises(ValidationError, match="require at least one evidence"):
        Question(
            question_id="q1",
            book_id="b1",
            split="test",
            task_category="single_fact",
            question="What was carried?",
            reference_answer="A key",
            answerable=True,
            construction_method="template-v1",
            evidence=[],
        )


def test_approved_question_requires_frozen_release() -> None:
    with pytest.raises(ValidationError, match="frozen release"):
        Question(
            question_id="q1",
            book_id="b1",
            split="test",
            task_category="single_fact",
            question="What was carried?",
            reference_answer="A key",
            answerable=True,
            evidence=[
                EvidenceSpan(
                    segment_id="s",
                    source_byte_start=0,
                    source_byte_end=1,
                    token_start=0,
                    token_end=1,
                    text_sha256="a" * 64,
                    group_id="g",
                )
            ],
            construction_method="template-v1",
            validation_status=ReviewStatus.APPROVED,
        )


def test_evidence_offsets_and_digest_are_verified() -> None:
    source = "Mara carried a café key.".encode()
    start = source.index("café".encode())
    span = make_span(source, start, start + len("café".encode()), 3, 4)
    assert verify_evidence(source, span)
    assert not verify_evidence(
        source, span.model_copy(update={"source_byte_start": start + 1})
    )


def test_evidence_rejects_mid_codepoint_range() -> None:
    source = "café".encode()
    span = make_span(source, 4, 5, 0, 1)
    assert not verify_evidence(source, span)
