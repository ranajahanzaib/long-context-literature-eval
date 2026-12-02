from __future__ import annotations

from itertools import pairwise

from pydantic import BaseModel, ConfigDict, Field

from .contracts import EvidenceSpan


class DistanceMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_span_tokens: int = Field(ge=0)
    evidence_span_bytes: int = Field(ge=0)
    inter_evidence_gap_tokens: int = Field(ge=0)
    evidence_to_query_tokens: int = Field(ge=0)
    evidence_to_answer_tokens: int | None = Field(ge=0)
    normalized_evidence_position: float = Field(ge=0, le=1)
    context_window_coverage: float = Field(ge=0, le=1)
    evidence_group_count: int = Field(ge=1)


def _gap(left_start: int, left_end: int, right_start: int, right_end: int) -> int:
    """Smallest half-open interval gap (overlap and adjacency are zero)."""
    if left_end <= right_start:
        return right_start - left_end
    if right_end <= left_start:
        return left_start - right_end
    return 0


def measure_distances(
    evidence: list[EvidenceSpan],
    *,
    document_token_count: int,
    query_token_position: int,
    answer_token_position: int | None = None,
    context_window: tuple[int, int] | None = None,
) -> DistanceMetrics:
    """Return independent evidence geometry metrics for a document.

    Positions and ranges use the canonical whitespace tokenizer's zero-based,
    half-open token offsets. This function never estimates model token counts.
    """
    if not evidence:
        raise ValueError("at least one evidence span is required")
    if document_token_count <= 0:
        raise ValueError("document_token_count must be positive")
    if any(span.token_end > document_token_count for span in evidence):
        raise ValueError("evidence span is outside the document")
    if not 0 <= query_token_position <= document_token_count:
        raise ValueError("query_token_position is outside the document")
    if (
        answer_token_position is not None
        and not 0 <= answer_token_position <= document_token_count
    ):
        raise ValueError("answer_token_position is outside the document")
    if context_window is not None:
        window_start, window_end = context_window
        if not 0 <= window_start <= window_end <= document_token_count:
            raise ValueError("context_window must be a valid half-open document range")

    ordered = sorted(evidence, key=lambda span: span.token_start)
    first, last = ordered[0], ordered[-1]
    first_byte = min(span.source_byte_start for span in evidence)
    last_byte = max(span.source_byte_end for span in evidence)
    gaps = [
        max(0, right.token_start - left.token_end) for left, right in pairwise(ordered)
    ]
    query_gap = min(
        _gap(
            span.token_start, span.token_end, query_token_position, query_token_position
        )
        for span in evidence
    )
    answer_gap = None
    if answer_token_position is not None:
        answer_gap = min(
            _gap(
                span.token_start,
                span.token_end,
                answer_token_position,
                answer_token_position,
            )
            for span in evidence
        )
    total_union: list[list[int]] = []
    for span in sorted(evidence, key=lambda item: item.token_start):
        if not total_union or span.token_start > total_union[-1][1]:
            total_union.append([span.token_start, span.token_end])
        else:
            total_union[-1][1] = max(total_union[-1][1], span.token_end)
    total_evidence_tokens = sum(end - start for start, end in total_union)
    covered_intervals: list[tuple[int, int]] = []
    if context_window is not None:
        window_start, window_end = context_window
        covered_intervals = [
            (max(span.token_start, window_start), min(span.token_end, window_end))
            for span in evidence
            if max(span.token_start, window_start) < min(span.token_end, window_end)
        ]
    else:
        covered_intervals = [(span.token_start, span.token_end) for span in evidence]
    merged: list[list[int]] = []
    for interval_start, interval_end in sorted(covered_intervals):
        if not merged or interval_start > merged[-1][1]:
            merged.append([interval_start, interval_end])
        else:
            merged[-1][1] = max(merged[-1][1], interval_end)
    covered = sum(end - start for start, end in merged)
    return DistanceMetrics(
        evidence_span_tokens=last.token_end - first.token_start,
        evidence_span_bytes=last_byte - first_byte,
        inter_evidence_gap_tokens=max(gaps, default=0),
        evidence_to_query_tokens=query_gap,
        evidence_to_answer_tokens=answer_gap,
        normalized_evidence_position=(first.token_start + last.token_end)
        / (2 * document_token_count),
        context_window_coverage=covered / max(1, total_evidence_tokens),
        evidence_group_count=len({span.group_id for span in evidence}),
    )
