"""Frozen dev/heldout split, assigned by document (ADR-0010).

The split is a pure function of the document id, so it cannot drift when a
question is added, and a document can never appear on both sides. 20 % of the
documents (at least one, at most all-but-one) are held out; the held-out set is
what the §6 gates are reported on and is never used for tuning.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence

__all__ = ["HELDOUT_FRACTION", "assign", "documents_in"]

HELDOUT_FRACTION = 0.2

_BUCKETS = 1000


def _bucket(doc_id: str) -> int:
    """Return a stable bucket in ``[0, 1000)`` for a document id.

    Args:
        doc_id: Document identifier.

    Returns:
        Deterministic bucket derived from SHA-256 of the id.
    """
    digest = hashlib.sha256(doc_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % _BUCKETS


def assign(doc_ids: Iterable[str]) -> dict[str, str]:
    """Assign each document to ``"heldout"`` or ``"dev"``.

    The hash assignment is used as-is, with two guards: at least one document
    lands in the held-out split, and at least one stays in dev (otherwise there is
    nothing to tune on and nothing to confirm on).

    Args:
        doc_ids: The document ids in the corpus.

    Returns:
        Mapping ``doc_id -> "dev" | "heldout"``.
    """
    ids = sorted(set(doc_ids))
    if not ids:
        return {}
    assignment = {
        doc_id: ("heldout" if _bucket(doc_id) < HELDOUT_FRACTION * _BUCKETS else "dev")
        for doc_id in ids
    }
    heldout = [d for d, s in assignment.items() if s == "heldout"]
    if not heldout:
        # Force the nearest document into the held-out split.
        nearest = min(ids, key=lambda d: (_bucket(d), d))
        assignment[nearest] = "heldout"
        heldout = [nearest]
    if len(heldout) == len(ids):
        spare = max(ids, key=lambda d: (_bucket(d), d))
        assignment[spare] = "dev"
    return assignment


def documents_in(assignment: dict[str, str], split: str) -> Sequence[str]:
    """Return the documents assigned to ``split`` (``"dev"``, ``"heldout"`` or ``"all"``).

    Args:
        assignment: Output of :func:`assign`.
        split: Which split to select.

    Returns:
        Sorted document ids.
    """
    if split == "all":
        return sorted(assignment)
    return sorted(doc_id for doc_id, value in assignment.items() if value == split)
