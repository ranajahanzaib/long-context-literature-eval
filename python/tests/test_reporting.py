from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from literature_eval.contamination import audit_contamination
from literature_eval.contracts import EvidenceSpan, Question, ReviewStatus, Split
from literature_eval.reporting import EvaluationBundle, RunManifest, build_report
from literature_eval.scoring import (
    Prediction,
    ScoringItem,
    score_item,
    sequence_f1,
    token_f1,
)
from literature_eval.statistics import clustered_interval
from pydantic import ValidationError


def question(
    ident: str,
    *,
    split: Split = Split.VALIDATION,
    task: str = "single_fact",
    book: str | None = None,
    text: str | None = None,
    answerable: bool = True,
) -> Question:
    evidence = (
        [
            EvidenceSpan(
                segment_id=f"segment-{ident}",
                source_byte_start=0,
                source_byte_end=10,
                token_start=2,
                token_end=6,
                text_sha256=hashlib.sha256(ident.encode()).hexdigest(),
                group_id=f"group-{ident}",
            )
        ]
        if answerable
        else []
    )
    return Question(
        question_id=ident,
        book_id=book or f"book-{ident}",
        split=split,
        task_category=task,
        question=text or f"Which object did character {ident} carry away?",
        reference_answer="Brass key",
        accepted_answers=["A brass key"],
        answerable=answerable,
        evidence=evidence,
        construction_method="fixture-v1",
        validation_status=ReviewStatus.APPROVED,
        release_id="release-1",
    )


def item(q: Question, prediction: Prediction | None = None) -> ScoringItem:
    return ScoringItem(
        question=q, passage_cluster_id=f"passage-{q.book_id}", prediction=prediction
    )


def manifest(**updates: object) -> RunManifest:
    values = {
        "run_id": "run-1",
        "dataset_revision": "revision-1",
        "benchmark_release": "release-1",
        "run_kind": "fixture",
        "phase": "development",
        "split": "validation",
        "model_id": "fixture-model",
        "execution_config": {"context": "full"},
        "bootstrap_iterations": 100,
    }
    return RunManifest.model_validate(values | updates)


def test_fact_quotation_labels_and_sequences() -> None:
    q = question("a")
    result = score_item(
        item(q, Prediction(answer="a BRASS key", evidence_group_ids=["group-a"]))
    )
    assert result.primary == 1
    assert result.metrics["evidence_f1"] == 1
    assert token_f1("key key", "key") == pytest.approx(2 / 3)
    quote = question("b", task="exact_quotation")
    assert score_item(item(quote, Prediction(answer="brass key"))).primary == 0
    assert score_item(item(quote, Prediction(answer="Brass key"))).primary == 1
    label = question("c", task="contradiction_detection")
    assert score_item(item(label, Prediction(answer="BRASS KEY!"))).primary == 1
    sequence = question("d", task="event_sequencing")
    scored = ScoringItem(
        question=sequence,
        passage_cluster_id="p",
        reference_order=["A", "B", "C"],
        prediction=Prediction(ordered_items=["A", "C", "B"]),
    )
    assert score_item(scored).primary == pytest.approx(2 / 3)
    assert sequence_f1(["A", "A"], ["A", "B"]) == 0
    with pytest.raises(ValidationError, match="reference_order"):
        item(sequence)


def test_grounding_abstention_and_missing_are_scored_explicitly() -> None:
    q = question("a", task="evidence_synthesis")
    assert score_item(item(q, Prediction(answer="Brass key"))).primary == 0
    result = score_item(
        item(q, Prediction(answer="Brass key", evidence_group_ids=["group-a", "wrong"]))
    )
    assert result.metrics["evidence_precision"] == 0.5
    assert result.primary == pytest.approx(0.8)
    unanswerable = question("u", task="abstention", answerable=False)
    assert score_item(item(unanswerable, Prediction(abstained=True))).primary == 1
    assert score_item(item(unanswerable, Prediction(answer="guess"))).primary == 0
    assert score_item(item(q, Prediction(abstained=True))).primary == 0
    assert score_item(item(q)).status == "missing"
    failed = score_item(item(q, Prediction(status="failed", failure_reason="timeout")))
    assert failed.status == "failed" and failed.primary == 0
    with pytest.raises(ValidationError):
        Prediction(status="failed")
    with pytest.raises(ValidationError):
        Prediction(abstained=True, answer="guess")


def test_bootstrap_preserves_clusters_and_is_reproducible() -> None:
    scores = [
        score_item(item(question("a", book="one"), Prediction(answer="Brass key"))),
        score_item(item(question("b", book="one"), Prediction(answer="Brass key"))),
        score_item(item(question("c", book="two"), Prediction(answer="wrong"))),
    ]
    interval = clustered_interval(scores, iterations=300, seed=42)
    assert interval == clustered_interval(
        list(reversed(scores)), iterations=300, seed=42
    )
    assert interval.mean == pytest.approx(2 / 3)
    assert interval.lower == 0 and interval.upper == 1
    assert interval.books == 2 and interval.passage_clusters == 2
    assert (
        clustered_interval(scores, iterations=100, cluster_mode="book_passage").books
        == 2
    )
    single = clustered_interval(scores[:2], iterations=100)
    assert single.lower is None and single.upper is None


def test_contamination_detects_split_leakage_and_duplicates() -> None:
    train = question(
        "train",
        split=Split.TRAIN,
        book="shared",
        text="Which object was carried through the northern gate?",
    )
    test = question(
        "test",
        split=Split.TEST,
        book="shared",
        text="Which object was carried through the northern gate!",
    )
    test = test.model_copy(update={"evidence": train.evidence})
    audit = audit_contamination([train, test])
    reasons = {finding.reason for finding in audit.findings}
    assert not audit.passed
    assert {
        "book_in_multiple_splits",
        "duplicate_question_text",
        "evidence_in_multiple_splits",
        "near_duplicate_across_splits",
    } <= reasons
    assert "duplicate_question_id" in {
        f.reason for f in audit_contamination([train, train]).findings
    }
    with pytest.raises(ValueError):
        audit_contamination([train], near_duplicate_threshold=0)


def test_run_policy_and_release_checks() -> None:
    with pytest.raises(ValidationError, match="development cannot"):
        manifest(split="test")
    with pytest.raises(ValidationError, match="final evaluation"):
        manifest(phase="final")
    with pytest.raises(ValidationError, match="comparison records"):
        EvaluationBundle(
            manifest=manifest(phase="final", split="test"),
            items=[item(question("t", split=Split.TEST))],
        )
    with pytest.raises(ValidationError, match="release does not match"):
        EvaluationBundle(
            manifest=manifest(run_kind="measured", benchmark_release="other"),
            items=[item(question("a"))],
        )
    with pytest.raises(ValidationError, match="approved questions"):
        EvaluationBundle(
            manifest=manifest(run_kind="measured"),
            items=[
                item(
                    question("a").model_copy(
                        update={"validation_status": ReviewStatus.CANDIDATE}
                    )
                )
            ],
        )
    with pytest.raises(ValidationError, match="test questions"):
        EvaluationBundle(
            manifest=manifest(),
            items=[item(question("a"))],
            comparison_questions=[question("t", split=Split.TEST)],
        )


def test_report_includes_failures_groups_hash_and_blocks_leakage() -> None:
    a = question("a", text="What did the first traveler carry?")
    b = question("b", text="Where did the second traveler stop?")
    c = question("c", text="Who opened the eastern gate?")
    bundle = EvaluationBundle(
        manifest=manifest(),
        items=[
            item(a, Prediction(answer="Brass key")),
            item(b, Prediction(status="failed", failure_reason="timeout")),
            item(c),
        ],
    )
    report = build_report(bundle)
    assert report.overall.total == 3
    assert (
        report.overall.completed,
        report.overall.failed,
        report.overall.missing,
    ) == (1, 1, 1)
    assert report.overall.primary.mean == pytest.approx(1 / 3)
    assert report.by_task["single_fact"].total == 3
    assert report.by_distance["0-512"].total == 3
    assert (
        report.input_sha256
        == build_report(
            bundle.model_copy(update={"items": list(reversed(bundle.items))})
        ).input_sha256
    )
    contaminated = bundle.model_copy(
        update={
            "comparison_questions": [
                question("train", split=Split.TRAIN, book=a.book_id)
            ]
        }
    )
    with pytest.raises(ValueError, match="contamination audit failed"):
        build_report(contaminated)


def test_cli_report_and_audit(tmp_path: Path) -> None:
    bundle = EvaluationBundle(
        manifest=manifest(), items=[item(question("a"), Prediction(answer="Brass key"))]
    )
    source = tmp_path / "bundle.json"
    output = tmp_path / "report.json"
    source.write_text(bundle.model_dump_json(), encoding="utf-8")
    command = [str(Path(sys.executable).parent / "lit-eval")]
    subprocess.run(
        [*command, "report", str(source), "--output", str(output)], check=True
    )
    assert json.loads(output.read_text())["overall"]["total"] == 1
    result = subprocess.run(
        [*command, "audit-contamination", str(source)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(result.stdout)["findings"] == []


def test_final_report_requires_clean_comparison_splits() -> None:
    final = question(
        "final", split=Split.TEST, text="Which passage describes the harbor?"
    )
    train = question(
        "train", split=Split.TRAIN, text="Where was the old silver ring hidden?"
    )
    validation = question(
        "val", split=Split.VALIDATION, text="Who repaired the broken carriage?"
    )
    bundle = EvaluationBundle(
        manifest=manifest(phase="final", split="test", run_kind="measured"),
        items=[item(final, Prediction(answer="Brass key"))],
        comparison_questions=[train, validation],
    )
    report = build_report(bundle)
    assert report.contamination.passed
    assert report.contamination.checked_questions == 3
    assert report.manifest.phase == "final"
    leaked = train.model_copy(update={"book_id": final.book_id})
    with pytest.raises(ValueError, match="contamination"):
        build_report(
            bundle.model_copy(update={"comparison_questions": [leaked, validation]})
        )
