from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from .contamination import ContaminationAudit, audit_contamination
from .contracts import Question, ReviewStatus, Split
from .scoring import SCORING_VERSION, ItemScore, ScoringItem, score_item
from .statistics import ClusterMode, Interval, clustered_interval


class RunManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    run_id: str = Field(min_length=1)
    dataset_revision: str = Field(min_length=1)
    benchmark_release: str = Field(min_length=1)
    scoring_version: str = SCORING_VERSION
    run_kind: Literal["fixture", "imported", "measured"]
    phase: Literal["development", "final"]
    split: Split
    model_id: str = Field(min_length=1)
    execution_config: dict[str, JsonValue]
    filters: dict[str, JsonValue] = Field(default_factory=dict)
    bootstrap_iterations: int = Field(default=2000, ge=100, le=100_000)
    confidence: float = Field(default=0.95, gt=0, lt=1)
    seed: int = 0
    cluster_mode: ClusterMode = "book"
    near_duplicate_threshold: float = Field(default=0.8, gt=0, le=1)

    @model_validator(mode="after")
    def validate_policy(self) -> RunManifest:
        if self.scoring_version != SCORING_VERSION:
            raise ValueError(f"unsupported scoring version: {self.scoring_version}")
        if self.phase == "final" and self.split != Split.TEST:
            raise ValueError("final evaluation requires the test split")
        if self.phase == "development" and self.split == Split.TEST:
            raise ValueError("development cannot use the test split")
        if not self.execution_config:
            raise ValueError("execution_config must describe the run configuration")
        return self


class EvaluationBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest: RunManifest
    items: list[ScoringItem] = Field(min_length=1)
    comparison_questions: list[Question] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_scope(self) -> EvaluationBundle:
        manifest = self.manifest
        if any(item.question.split != manifest.split for item in self.items):
            raise ValueError("all scored questions must belong to the declared split")
        if manifest.phase == "development" and any(
            question.split == Split.TEST for question in self.comparison_questions
        ):
            raise ValueError("development cannot use test questions for comparison")
        if manifest.phase == "final":
            splits = {question.split for question in self.comparison_questions}
            if splits != {Split.TRAIN, Split.VALIDATION}:
                raise ValueError(
                    "final evaluation requires train and validation comparison records"
                )
        if any(
            question.split == manifest.split for question in self.comparison_questions
        ):
            raise ValueError("comparison questions must come from other splits")
        if manifest.run_kind == "measured":
            for item in self.items:
                if item.question.validation_status != ReviewStatus.APPROVED:
                    raise ValueError("measured runs require approved questions")
                if item.question.release_id != manifest.benchmark_release:
                    raise ValueError("question release does not match the run manifest")
        return self


class Summary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    total: int
    completed: int
    failed: int
    missing: int
    completion_rate: float
    primary: Interval
    metric_means: dict[str, float]
    metric_counts: dict[str, int]


class EvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest: RunManifest
    input_sha256: str
    contamination: ContaminationAudit
    overall: Summary
    by_task: dict[str, Summary]
    by_distance: dict[str, Summary]
    items: list[ItemScore]
    warnings: list[str]


def _canonical_digest(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _summary(scores: list[ItemScore], manifest: RunManifest) -> Summary:
    statuses = Counter(score.status for score in scores)
    values: dict[str, list[float]] = defaultdict(list)
    for score in scores:
        for name, value in score.metrics.items():
            values[name].append(value)
    return Summary(
        total=len(scores),
        completed=statuses["completed"],
        failed=statuses["failed"],
        missing=statuses["missing"],
        completion_rate=statuses["completed"] / len(scores),
        primary=clustered_interval(
            scores,
            iterations=manifest.bootstrap_iterations,
            confidence=manifest.confidence,
            seed=manifest.seed,
            cluster_mode=manifest.cluster_mode,
        ),
        metric_means={
            key: sum(items) / len(items) for key, items in sorted(values.items())
        },
        metric_counts={key: len(items) for key, items in sorted(values.items())},
    )


def build_report(bundle: EvaluationBundle) -> EvaluationReport:
    manifest = bundle.manifest
    ordered = sorted(bundle.items, key=lambda item: item.question.question_id)
    comparison = sorted(
        bundle.comparison_questions, key=lambda question: question.question_id
    )
    audit = audit_contamination(
        [item.question for item in ordered] + comparison,
        near_duplicate_threshold=manifest.near_duplicate_threshold,
    )
    if not audit.passed:
        raise ValueError(
            "contamination audit failed; inspect findings with audit-contamination"
        )
    scores = [score_item(item) for item in ordered]
    tasks: dict[str, list[ItemScore]] = defaultdict(list)
    distances: dict[str, list[ItemScore]] = defaultdict(list)
    for score in scores:
        tasks[score.task].append(score)
        distances[score.distance_band].append(score)
    overall = _summary(scores, manifest)
    warnings = [
        "Contamination checks cover only the supplied records and cannot establish external training exposure."
    ]
    if overall.primary.books < 2:
        warnings.append(
            "Only one book is present; book bootstrap uncertainty is not estimable."
        )
    if overall.failed or overall.missing:
        warnings.append(
            "Failed and missing items contribute zero to the primary score."
        )
    if manifest.run_kind != "measured":
        warnings.append(
            f"This report is labeled {manifest.run_kind}; it is not a measured run."
        )
    canonical = bundle.model_dump(mode="json")
    canonical["items"] = [item.model_dump(mode="json") for item in ordered]
    canonical["comparison_questions"] = [
        question.model_dump(mode="json") for question in comparison
    ]
    return EvaluationReport(
        manifest=manifest,
        input_sha256=_canonical_digest(canonical),
        contamination=audit,
        overall=overall,
        by_task={
            key: _summary(values, manifest) for key, values in sorted(tasks.items())
        },
        by_distance={
            key: _summary(values, manifest) for key, values in sorted(distances.items())
        },
        items=scores,
        warnings=warnings,
    )
