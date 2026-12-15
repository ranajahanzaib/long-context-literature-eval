from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .corpus import CorpusBook, CorpusSegment, sha256

EXTRACTOR_VERSION = "literary-rules-v1"
ReviewDecisionKind = Literal["approved", "rejected"]


class EvidenceLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    segment_id: str
    source_byte_start: int = Field(ge=0)
    source_byte_end: int = Field(gt=0)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    text: str

    @model_validator(mode="after")
    def validate_text(self) -> EvidenceLink:
        encoded = self.text.encode("utf-8")
        if (
            self.source_byte_end - self.source_byte_start != len(encoded)
            or sha256(encoded) != self.text_sha256
        ):
            raise ValueError("evidence text does not match its byte range or checksum")
        return self


class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    mentions: list[EvidenceLink] = Field(min_length=1)


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: ReviewDecisionKind
    reviewer: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    reviewed_at: datetime


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: Literal["entity", "alias", "event", "relation"]
    subject_id: str | None
    predicate: str
    object_id: str | None = None
    evidence: EvidenceLink
    trigger: EvidenceLink
    status: Literal["pending", "approved", "rejected"] = "pending"
    reviews: list[ReviewDecision] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_review(self) -> Hypothesis:
        expected = self.reviews[-1].decision if self.reviews else "pending"
        if self.status != expected:
            raise ValueError("hypothesis status must match its latest review")
        if self.trigger.segment_id != self.evidence.segment_id or not (
            self.evidence.source_byte_start <= self.trigger.source_byte_start
            and self.trigger.source_byte_end <= self.evidence.source_byte_end
        ):
            raise ValueError("trigger must be within its evidence segment")
        relative_start = (
            self.trigger.source_byte_start - self.evidence.source_byte_start
        )
        relative_end = self.trigger.source_byte_end - self.evidence.source_byte_start
        if (
            self.evidence.text.encode()[relative_start:relative_end]
            != self.trigger.text.encode()
        ):
            raise ValueError("trigger text must match its evidence")
        if self.kind == "entity" and not self.subject_id:
            raise ValueError("entity hypotheses require an entity")
        if self.kind in ("alias", "relation") and not (
            self.subject_id and self.object_id
        ):
            raise ValueError("aliases and relations require two entities")
        return self


class ExtractionBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    book_id: str
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    extractor_version: str = EXTRACTOR_VERSION
    entities: list[Entity]
    hypotheses: list[Hypothesis]

    @model_validator(mode="after")
    def validate_references(self) -> ExtractionBundle:
        ids = {entity.id for entity in self.entities}
        if len(ids) != len(self.entities) or len(
            {h.id for h in self.hypotheses}
        ) != len(self.hypotheses):
            raise ValueError("duplicate extraction IDs")
        for hypothesis in self.hypotheses:
            if any(
                value is not None and value not in ids
                for value in (hypothesis.subject_id, hypothesis.object_id)
            ):
                raise ValueError("hypothesis references an unknown entity")
        return self


_STOP_NAMES = frozenset(
    "A An The He She They It His Her Their My Our Your I We You Me Him Them "
    "And But Or Then When While Where What Who Why How This That These Those "
    "In On At From To For As If No Yes Oh Now There Here Mr Mrs Ms Dr Chapter".casefold().split()
)
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)
_ALIAS = re.compile(
    r"\s*,?\s*(?:also\s+)?(?:known\s+as|called|nicknamed)\s+", re.IGNORECASE
)
_VERBS = {
    "arrived": "arrive",
    "arrives": "arrive",
    "left": "leave",
    "leaves": "leave",
    "returned": "return",
    "returns": "return",
    "carried": "carry",
    "carries": "carry",
    "gave": "give",
    "gives": "give",
    "met": "meet",
    "meets": "meet",
    "visited": "visit",
    "visits": "visit",
    "followed": "follow",
    "follows": "follow",
    "married": "marry",
    "marries": "marry",
    "knew": "know",
    "knows": "know",
    "told": "tell",
    "tells": "tell",
    "sent": "send",
    "sends": "send",
    "opened": "open",
    "opens": "open",
    "found": "find",
    "finds": "find",
    "took": "take",
    "takes": "take",
    "escaped": "escape",
    "escapes": "escape",
}
_RELATIONS = {"give", "meet", "visit", "follow", "marry", "know", "tell", "send"}


def _id(*parts: object) -> str:
    return sha256(
        json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    )[:24]


def _name_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _byte_offsets(text: str) -> list[int]:
    offsets = [0]
    for ch in text:
        offsets.append(offsets[-1] + len(ch.encode("utf-8")))
    return offsets


def _link(
    segment: CorpusSegment, offsets: list[int], start: int, end: int
) -> EvidenceLink:
    text = segment.text[start:end]
    return EvidenceLink(
        segment_id=segment.id,
        source_byte_start=segment.source_byte_start + offsets[start],
        source_byte_end=segment.source_byte_start + offsets[end],
        text_sha256=sha256(text.encode()),
        text=text,
    )


def _names(text: str) -> list[tuple[int, int]]:
    words = list(_WORD.finditer(text))
    names: list[tuple[int, int]] = []
    index = 0
    while index < len(words):
        word = words[index]
        value = word.group()
        if (
            not value[0].isupper()
            or value.casefold() in _STOP_NAMES
            or value.isupper()
            and len(value) > 1
        ):
            index += 1
            continue
        start, end = word.span()
        if value.endswith(("'s", "’s")):
            end -= 2
            names.append((start, end))
            index += 1
            continue
        count = 1
        while index + count < len(words) and count < 3:
            following = words[index + count]
            token = following.group()
            if (
                not text[end : following.start()].isspace()
                or not token[0].isupper()
                or token.casefold() in _STOP_NAMES
                or token.isupper()
                and len(token) > 1
            ):
                break
            end = following.end()
            count += 1
        names.append((start, end))
        index += count
    return names


def extract_book(book: CorpusBook) -> ExtractionBundle:
    """Propose names, aliases, events and relations from verified sentence segments."""
    entities: dict[str, tuple[str, list[EvidenceLink]]] = {}
    hypotheses: list[Hypothesis] = []

    def propose(
        kind: Literal["entity", "alias", "event", "relation"],
        subject: str | None,
        predicate: str,
        obj: str | None,
        evidence: EvidenceLink,
        trigger: EvidenceLink,
    ) -> None:
        ident = _id(
            EXTRACTOR_VERSION,
            book.book_id,
            kind,
            subject,
            predicate,
            obj,
            trigger.source_byte_start,
            trigger.source_byte_end,
        )
        hypotheses.append(
            Hypothesis(
                id=ident,
                kind=kind,
                subject_id=subject,
                predicate=predicate,
                object_id=obj,
                evidence=evidence,
                trigger=trigger,
            )
        )

    sentences = sorted(
        (segment for segment in book.segments if segment.kind == "sentence"),
        key=lambda segment: (segment.source_byte_start, segment.id),
    )
    for segment in sentences:
        text = segment.text
        offsets = _byte_offsets(text)
        evidence = _link(segment, offsets, 0, len(text))
        mentions: list[tuple[int, int, str]] = []
        for start, end in _names(text):
            name = text[start:end]
            ident = _id(EXTRACTOR_VERSION, book.book_id, "entity", _name_key(name))
            if ident not in entities:
                entities[ident] = (name, [])
            entities[ident][1].append(_link(segment, offsets, start, end))
            mentions.append((start, end, ident))
        character_mentions: dict[str, tuple[int, int]] = {}
        for left, right in pairwise(mentions):
            gap = text[left[1] : right[0]]
            if _ALIAS.fullmatch(gap) and left[2] != right[2]:
                character_mentions[left[2]] = (left[0], left[1])
                character_mentions[right[2]] = (right[0], right[1])
                propose(
                    "alias",
                    left[2],
                    "known_as",
                    right[2],
                    evidence,
                    _link(segment, offsets, left[1], right[0]),
                )
        for word in _WORD.finditer(text):
            verb = _VERBS.get(word.group().casefold())
            if verb is None:
                continue
            before = [mention for mention in mentions if mention[1] <= word.start()]
            after = [mention for mention in mentions if mention[0] >= word.end()]
            subject = before[-1][2] if before else None
            obj = after[0][2] if after else None
            if before:
                character_mentions[before[-1][2]] = (before[-1][0], before[-1][1])
            if after and verb in {"meet", "marry", "tell"}:
                character_mentions[after[0][2]] = (after[0][0], after[0][1])
            trigger = _link(segment, offsets, *word.span())
            propose("event", subject, verb, obj, evidence, trigger)
            if verb in _RELATIONS and subject and obj and subject != obj:
                propose("relation", subject, verb, obj, evidence, trigger)
        for ident, (start, end) in character_mentions.items():
            propose(
                "entity",
                ident,
                "character",
                None,
                evidence,
                _link(segment, offsets, start, end),
            )
    return ExtractionBundle(
        book_id=book.book_id,
        source_sha256=book.source_sha256,
        entities=[
            Entity(id=ident, name=name, mentions=mentions)
            for ident, (name, mentions) in entities.items()
        ],
        hypotheses=hypotheses,
    )


def verify_extraction_source(bundle: ExtractionBundle, source: bytes) -> None:
    if sha256(source) != bundle.source_sha256:
        raise ValueError("source SHA-256 does not match the extraction")
    links = [mention for entity in bundle.entities for mention in entity.mentions]
    links.extend(
        link
        for hypothesis in bundle.hypotheses
        for link in (hypothesis.evidence, hypothesis.trigger)
    )
    for link in links:
        if source[link.source_byte_start : link.source_byte_end] != link.text.encode(
            "utf-8"
        ):
            raise ValueError(
                f"source mismatch for evidence in segment {link.segment_id}"
            )


def review_hypothesis(
    bundle: ExtractionBundle,
    hypothesis_id: str,
    decision: ReviewDecisionKind,
    reviewer: str,
    rationale: str,
) -> ExtractionBundle:
    review = ReviewDecision(
        decision=decision,
        reviewer=reviewer,
        rationale=rationale,
        reviewed_at=datetime.now(UTC),
    )
    found = False
    updated = []
    for hypothesis in bundle.hypotheses:
        if hypothesis.id == hypothesis_id:
            found = True
            hypothesis = Hypothesis.model_validate(
                {
                    **hypothesis.model_dump(),
                    "status": decision,
                    "reviews": [*hypothesis.reviews, review],
                }
            )
        updated.append(hypothesis)
    if not found:
        raise ValueError(f"unknown hypothesis ID: {hypothesis_id}")
    return ExtractionBundle.model_validate(
        {**bundle.model_dump(), "hypotheses": updated}
    )
