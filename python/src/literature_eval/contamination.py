from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel, ConfigDict, Field

from .contracts import Question, Split
from .scoring import normalize_answer


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: str
    left_question_id: str
    right_question_id: str
    similarity: float | None = None


class ContaminationAudit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    checked_questions: int
    near_duplicate_threshold: float = Field(ge=0, le=1)
    findings: list[Finding]
    passed: bool


def _shingles(text: str) -> set[tuple[str, str, str]]:
    words = normalize_answer(text).split()
    if len(words) < 5:
        return set()
    return set(zip(words, words[1:], words[2:], strict=False))


def audit_contamination(
    questions: list[Question], *, near_duplicate_threshold: float = 0.8
) -> ContaminationAudit:
    """Check declared records for split leakage and duplicate source evidence."""
    if not 0 < near_duplicate_threshold <= 1:
        raise ValueError("near_duplicate_threshold must be in (0, 1]")
    findings: list[Finding] = []
    by_id: dict[str, int] = {}
    by_text: dict[str, list[int]] = defaultdict(list)
    by_book: dict[str, dict[Split, int]] = defaultdict(dict)
    by_evidence: dict[str, dict[Split, int]] = defaultdict(dict)
    by_shingle: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    shingles: list[set[tuple[str, str, str]]] = []
    seen: set[tuple[str, int, int]] = set()

    def add(
        reason: str, other: int, index: int, similarity: float | None = None
    ) -> None:
        key = (reason, other, index)
        if key not in seen:
            seen.add(key)
            findings.append(
                Finding(
                    reason=reason,
                    left_question_id=questions[other].question_id,
                    right_question_id=questions[index].question_id,
                    similarity=similarity,
                )
            )

    for index, question in enumerate(questions):
        if question.question_id in by_id:
            add("duplicate_question_id", by_id[question.question_id], index)
        by_id[question.question_id] = index
        normalized = normalize_answer(question.question)
        if normalized:
            for other in by_text[normalized]:
                add("duplicate_question_text", other, index, 1.0)
            by_text[normalized].append(index)
        for split, other in by_book[question.book_id].items():
            if split != question.split:
                add("book_in_multiple_splits", other, index)
        by_book[question.book_id].setdefault(question.split, index)
        for digest in sorted({span.text_sha256 for span in question.evidence}):
            for split, other in by_evidence[digest].items():
                if split != question.split:
                    add("evidence_in_multiple_splits", other, index)
            by_evidence[digest].setdefault(question.split, index)
        current = _shingles(question.question)
        candidates = (
            set().union(*(by_shingle[part] for part in current)) if current else set()
        )
        for other in sorted(candidates):
            if questions[other].split == question.split:
                continue
            similarity = len(current & shingles[other]) / len(current | shingles[other])
            if similarity >= near_duplicate_threshold:
                add("near_duplicate_across_splits", other, index, similarity)
        shingles.append(current)
        for part in current:
            by_shingle[part].add(index)
    findings.sort(key=lambda f: (f.left_question_id, f.right_question_id, f.reason))
    return ContaminationAudit(
        checked_questions=len(questions),
        near_duplicate_threshold=near_duplicate_threshold,
        findings=findings,
        passed=not findings,
    )
