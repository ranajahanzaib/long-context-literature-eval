"""Evidence-grounded benchmark contracts and metrics."""

from .contracts import EvidenceSpan, Question, Split
from .distance import DistanceMetrics, measure_distances
from .evidence import verify_evidence

__all__ = [
    "DistanceMetrics",
    "EvidenceSpan",
    "Question",
    "Split",
    "measure_distances",
    "verify_evidence",
]
