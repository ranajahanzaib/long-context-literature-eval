import hashlib

import pytest
from literature_eval.contracts import EvidenceSpan
from literature_eval.distance import measure_distances


def span(start: int, end: int, group: str) -> EvidenceSpan:
    return EvidenceSpan(
        segment_id=f"s-{start}",
        source_byte_start=start * 2,
        source_byte_end=end * 2,
        token_start=start,
        token_end=end,
        text_sha256=hashlib.sha256(group.encode()).hexdigest(),
        group_id=group,
    )


def test_distance_dimensions_are_independent_and_context_coverage_is_explicit() -> None:
    result = measure_distances(
        [span(10, 12, "a"), span(40, 43, "b")],
        document_token_count=100,
        query_token_position=100,
        answer_token_position=15,
        context_window=(8, 20),
    )
    assert result.evidence_span_tokens == 33
    assert result.inter_evidence_gap_tokens == 28
    assert result.evidence_to_query_tokens == 57
    assert result.evidence_to_answer_tokens == 3
    assert result.normalized_evidence_position == pytest.approx(0.265)
    assert result.context_window_coverage == pytest.approx(2 / 5)
    assert result.evidence_group_count == 2


def test_overlapping_evidence_does_not_overcount_coverage() -> None:
    result = measure_distances(
        [span(10, 15, "a"), span(12, 17, "b")],
        document_token_count=40,
        query_token_position=20,
        context_window=(11, 16),
    )
    assert result.context_window_coverage == pytest.approx(5 / 7)


def test_rejects_evidence_outside_document() -> None:
    with pytest.raises(ValueError, match="outside the document"):
        measure_distances(
            [span(9, 12, "a")], document_token_count=10, query_token_position=5
        )
