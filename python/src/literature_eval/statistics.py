from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .scoring import ItemScore

ClusterMode = Literal["book", "book_passage"]


class Interval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mean: float
    lower: float | None
    upper: float | None
    confidence: float
    observations: int = Field(ge=1)
    books: int = Field(ge=1)
    passage_clusters: int = Field(ge=1)


def _quantile(values: list[float], probability: float) -> float:
    position = (len(values) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def clustered_interval(
    scores: Sequence[ItemScore],
    *,
    iterations: int = 2000,
    confidence: float = 0.95,
    seed: int = 0,
    cluster_mode: ClusterMode = "book",
) -> Interval:
    """Percentile bootstrap of the item-weighted mean, resampling whole books."""
    if not scores or iterations < 2 or not 0 < confidence < 1:
        raise ValueError(
            "scores, at least two iterations and a valid confidence are required"
        )
    if cluster_mode not in ("book", "book_passage"):
        raise ValueError("unsupported cluster mode")
    clusters: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for score in scores:
        clusters[score.book_id][score.passage_cluster_id].append(score.primary)
    books = sorted(clusters)
    passages = {book: sorted(clusters[book]) for book in books}
    if len(books) < 2:
        return Interval(
            mean=sum(score.primary for score in scores) / len(scores),
            lower=None,
            upper=None,
            confidence=confidence,
            observations=len(scores),
            books=len(books),
            passage_clusters=sum(len(groups) for groups in passages.values()),
        )
    rng = random.Random(seed)
    samples: list[float] = []
    for _ in range(iterations):
        values: list[float] = []
        for book in rng.choices(books, k=len(books)):
            groups = passages[book]
            selected = (
                rng.choices(groups, k=len(groups))
                if cluster_mode == "book_passage"
                else groups
            )
            for group in selected:
                values.extend(clusters[book][group])
        samples.append(sum(values) / len(values))
    samples.sort()
    tail = (1 - confidence) / 2
    return Interval(
        mean=sum(score.primary for score in scores) / len(scores),
        lower=_quantile(samples, tail),
        upper=_quantile(samples, 1 - tail),
        confidence=confidence,
        observations=len(scores),
        books=len(books),
        passage_clusters=sum(len(groups) for groups in passages.values()),
    )
