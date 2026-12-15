from __future__ import annotations

import re
import unicodedata
from collections import Counter
from itertools import combinations
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import Question

SCORING_VERSION = "literature-scoring-v1"
Task = Literal[
    "single_fact",
    "character_alias",
    "relationship_tracking",
    "object_tracking",
    "long_range_callback",
    "cross_chapter_reasoning",
    "evidence_synthesis",
    "exact_quotation",
    "contradiction_detection",
    "event_sequencing",
    "abstention",
]


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["completed", "failed"] = "completed"
    answer: str = ""
    abstained: bool = False
    ordered_items: list[str] = Field(default_factory=list)
    evidence_group_ids: list[str] = Field(default_factory=list)
    failure_reason: str | None = None

    @model_validator(mode="after")
    def validate_status(self) -> Prediction:
        if self.status == "failed" and not self.failure_reason:
            raise ValueError("failed predictions require a failure reason")
        if self.status == "completed" and self.failure_reason is not None:
            raise ValueError("completed predictions cannot have a failure reason")
        if self.abstained and (self.answer or self.ordered_items):
            raise ValueError("abstentions cannot contain an answer or ordered items")
        return self


class ScoringItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: Question
    passage_cluster_id: str = Field(min_length=1)
    reference_order: list[str] | None = None
    prediction: Prediction | None = None

    @model_validator(mode="after")
    def validate_task(self) -> ScoringItem:
        if self.question.task_category not in get_args(Task):
            raise ValueError(
                f"unsupported task category: {self.question.task_category}"
            )
        if (
            self.question.task_category == "event_sequencing"
            and self.question.answerable
        ):
            if not self.reference_order:
                raise ValueError("event sequencing requires reference_order")
            normalized = [normalize_answer(item) for item in self.reference_order]
            if not all(normalized) or len(set(normalized)) != len(normalized):
                raise ValueError(
                    "reference_order must contain distinct nonempty events"
                )
        return self


class ItemScore(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question_id: str
    book_id: str
    passage_cluster_id: str
    task: str
    distance_band: str
    status: Literal["completed", "failed", "missing"]
    primary: float = Field(ge=0, le=1)
    metrics: dict[str, float]
    failure_reason: str | None = None


def normalize_answer(value: str) -> str:
    """Normalize case, Unicode compatibility forms and punctuation for answer matching."""
    return " ".join(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    )


def _f1(overlap: int, predicted: int, reference: int) -> float:
    if not predicted or not reference:
        return 0.0
    return 2 * overlap / (predicted + reference)


def token_f1(prediction: str, reference: str) -> float:
    predicted = Counter(normalize_answer(prediction).split())
    expected = Counter(normalize_answer(reference).split())
    return _f1(
        sum((predicted & expected).values()),
        sum(predicted.values()),
        sum(expected.values()),
    )


def sequence_f1(prediction: list[str], reference: list[str]) -> float:
    predicted = [normalize_answer(item) for item in prediction]
    expected = [normalize_answer(item) for item in reference]
    if (
        not predicted
        or not expected
        or not all(predicted)
        or len(set(predicted)) != len(predicted)
    ):
        return 0.0
    if len(predicted) == len(expected) == 1:
        return float(predicted == expected)
    predicted_pairs = set(combinations(predicted, 2))
    expected_pairs = set(combinations(expected, 2))
    return _f1(
        len(predicted_pairs & expected_pairs), len(predicted_pairs), len(expected_pairs)
    )


def distance_band(question: Question) -> str:
    if not question.evidence:
        return "no_evidence"
    span = max(item.token_end for item in question.evidence) - min(
        item.token_start for item in question.evidence
    )
    if span <= 512:
        return "0-512"
    if span <= 4096:
        return "513-4096"
    return "4097+"


def score_item(item: ScoringItem) -> ItemScore:
    question = item.question
    prediction = item.prediction
    status: Literal["completed", "failed", "missing"] = (
        "missing" if prediction is None else prediction.status
    )
    metrics: dict[str, float] = {}
    primary = 0.0
    if status == "completed" and prediction is not None:
        metrics["abstention_accuracy"] = float(
            prediction.abstained == (not question.answerable)
        )
        if not question.answerable:
            primary = metrics["abstention_accuracy"]
        elif question.task_category == "abstention":
            primary = float(not prediction.abstained)
        elif not prediction.abstained:
            references = [question.reference_answer, *question.accepted_answers]
            metrics["exact_match"] = float(
                any(
                    normalize_answer(prediction.answer) == normalize_answer(ref)
                    and bool(normalize_answer(ref))
                    for ref in references
                )
            )
            metrics["token_f1"] = max(
                token_f1(prediction.answer, ref) for ref in references
            )
            if question.task_category == "exact_quotation":
                primary = float(any(prediction.answer == ref for ref in references))
            elif question.task_category == "contradiction_detection":
                primary = metrics["exact_match"]
            elif question.task_category == "event_sequencing":
                primary = sequence_f1(
                    prediction.ordered_items, item.reference_order or []
                )
                metrics["sequence_f1"] = primary
            else:
                primary = metrics["token_f1"]
    if question.answerable:
        expected = {span.group_id for span in question.evidence}
        actual = (
            set(prediction.evidence_group_ids)
            if prediction and status == "completed" and not prediction.abstained
            else set()
        )
        overlap = len(expected & actual)
        metrics["evidence_precision"] = overlap / len(actual) if actual else 0.0
        metrics["evidence_recall"] = overlap / len(expected)
        metrics["evidence_f1"] = _f1(overlap, len(actual), len(expected))
        if question.task_category in ("evidence_synthesis", "cross_chapter_reasoning"):
            answer_score = metrics.get("token_f1", 0.0)
            evidence_score = metrics["evidence_f1"]
            primary = (
                2 * answer_score * evidence_score / (answer_score + evidence_score)
                if answer_score + evidence_score
                else 0.0
            )
    metrics["primary"] = primary
    return ItemScore(
        question_id=question.question_id,
        book_id=question.book_id,
        passage_cluster_id=item.passage_cluster_id,
        task=question.task_category,
        distance_band=distance_band(question),
        status=status,
        primary=primary,
        metrics=metrics,
        failure_reason=prediction.failure_reason if prediction else None,
    )
