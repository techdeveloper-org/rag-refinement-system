"""Rank fusion for hybrid retrieval (FR-013).

Two complementary fusion strategies are provided:

* **Reciprocal Rank Fusion (RRF)** — Cormack, Clarke & Büttcher (2009):

      RRF(d) = Σ_{r ∈ rankings} 1 / (k + rank_r(d))

  ``k = 60`` is the value from the original paper. RRF needs no score calibration
  between rankers (dense cosine and BM25 live on incomparable scales), which is
  exactly why it is the default: it is scale-free, deterministic, and robust when
  one retriever is much stronger than the other on a given query.

* **Weighted score fusion** — min-max normalises each ranker's scores onto [0, 1]
  and combines them with explicit weights (``α·dense + (1-α)·lexical``). Use it
  when the weights are tuned on a labelled set; RRF remains the default.

Both functions are pure and deterministic: ties break on chunk id so identical
inputs always produce identical output ordering.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

RRF_K = 60
"""RRF smoothing constant from Cormack et al. (2009)."""

DEFAULT_RRF_WEIGHTS: Mapping[str, float] = {"dense": 1.0, "lexical": 1.0}
"""Per-ranker weights applied on top of the rank term (dense/lexical parity)."""


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[str]],
    k: int = RRF_K,
    weights: Mapping[str, float] | None = None,
) -> list[tuple[str, float]]:
    """Fuse several ranked id lists into one ranking (RRF).

    Args:
        rankings: Ranker name -> ordered chunk ids (best first).
        k: RRF smoothing constant (rank offset).
        weights: Optional per-ranker weights; default is equal weight.

    Returns:
        ``(chunk_id, score)`` pairs sorted by descending fused score, then id.
    """
    applied = dict(weights or DEFAULT_RRF_WEIGHTS)
    scores: dict[str, float] = {}
    for ranker, ids in rankings.items():
        weight = applied.get(ranker, 1.0)
        for position, chunk_id in enumerate(ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + position)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _min_max(scores: Mapping[str, float]) -> dict[str, float]:
    """Min-max normalise scores onto [0, 1]; a constant vector maps to 1.0.

    Args:
        scores: Raw scores keyed by id.

    Returns:
        Normalised scores in [0, 1].
    """
    if not scores:
        return {}
    lowest = min(scores.values())
    highest = max(scores.values())
    if highest - lowest <= 1e-12:
        return {key: 1.0 for key in scores}
    span = highest - lowest
    return {key: (value - lowest) / span for key, value in scores.items()}


def weighted_score_fusion(
    scorer_scores: Mapping[str, Mapping[str, float]],
    weights: Mapping[str, float] | None = None,
) -> list[tuple[str, float]]:
    """Fuse raw scores from several scorers with min-max normalisation.

    Args:
        scorer_scores: Scorer name -> {chunk_id: raw score}.
        weights: Scorer weights (default: equal weight per scorer).

    Returns:
        ``(chunk_id, score)`` pairs sorted by descending score, then id.
    """
    if not scorer_scores:
        return []
    default_weight = 1.0 / len(scorer_scores)
    fused: dict[str, float] = {}
    for scorer, raw in scorer_scores.items():
        weight = (weights or {}).get(scorer, default_weight)
        for chunk_id, value in _min_max(raw).items():
            fused[chunk_id] = fused.get(chunk_id, 0.0) + weight * value
    return sorted(fused.items(), key=lambda item: (-item[1], item[0]))
