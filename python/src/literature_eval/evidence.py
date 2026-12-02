from __future__ import annotations

import hashlib

from .contracts import EvidenceSpan


def verify_evidence(source: bytes, span: EvidenceSpan) -> bool:
    """Verify source byte boundaries, UTF-8 alignment, and recorded passage digest."""
    if span.source_byte_end > len(source):
        return False
    passage = source[span.source_byte_start : span.source_byte_end]
    try:
        passage.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return False
    return hashlib.sha256(passage).hexdigest() == span.text_sha256
