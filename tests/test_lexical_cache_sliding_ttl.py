"""Sliding-TTL behaviour of the lexical index cache (prodtest finding F5).

A fixed TTL forced a full BM25 rebuild (tens of seconds on large documents)
every expiry window even for the hottest document. The cache now slides the
TTL on every access, so active documents never rebuild mid-traffic.
"""

from __future__ import annotations

import time

from retrieval.lexical import BM25Index, LexicalIndexCache


def _index() -> BM25Index:
    return BM25Index.from_chunks(
        [
            {"chunk_id": "c1", "section_id": "sec_a", "page": 1, "text": "alpha beta"},
            {"chunk_id": "c2", "section_id": "sec_b", "page": 2, "text": "gamma delta"},
        ]
    )


def test_entry_expires_after_ttl_without_access() -> None:
    cache = LexicalIndexCache(ttl_seconds=0.05)
    cache.put("t", "d", _index())
    assert cache.get("t", "d") is not None
    time.sleep(0.06)
    assert cache.get("t", "d") is None


def test_access_slides_the_ttl() -> None:
    """A document queried every < ttl keeps its index resident forever."""
    cache = LexicalIndexCache(ttl_seconds=0.08)
    cache.put("t", "d", _index())
    for _ in range(4):
        time.sleep(0.04)  # < ttl: each access refreshes the timestamp
        assert cache.get("t", "d") is not None, "hot index must not expire"
    # And after the final access, the entry is still within its window.
    time.sleep(0.04)
    assert cache.get("t", "d") is not None


def test_eviction_is_lru_not_fifo() -> None:
    cache = LexicalIndexCache(ttl_seconds=60.0, max_entries=2)
    cache.put("t", "a", _index())
    time.sleep(0.01)
    cache.put("t", "b", _index())
    time.sleep(0.01)
    cache.get("t", "a")  # touch a -> b becomes LRU
    time.sleep(0.01)
    cache.put("t", "c", _index())  # evicts b, not a
    assert cache.get("t", "a") is not None
    assert cache.get("t", "b") is None
    assert cache.get("t", "c") is not None
