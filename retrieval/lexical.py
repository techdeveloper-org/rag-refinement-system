"""Lexical retrieval: BM25 over document chunks (FR-013).

Implements the Robertson/Spärck-Jones **BM25** scorer from
``information-retrieval-mastery-core`` §M2:

    score(D, Q) = Σ_i IDF(q_i) · [ f(q_i, D) · (k1 + 1) ]
                              / [ f(q_i, D) + k1 · (1 - b + b · |D| / avgdl) ]
    IDF(q_i)    = ln( (N - df_i + 0.5) / (df_i + 0.5) + 1 )        (smooth IDF)

Defaults ``k1 = 1.2`` and ``b = 0.75`` are the tuned IR literature values. This
gives the keyword half of hybrid search so exact identifiers ("0.42 USD",
"ISO 26262", "section 4.2") are matched even when a dense embedding smooths them
away — the classic failure mode of pure vector search.

The index is built per document from the chunk text stored in the vector payload,
so no extra store or synced copy of the corpus is required.
"""

from __future__ import annotations

import math
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

from retrieval.stemmer import porter_stem

from ingestion.tokenization import TOKEN_RE as _TOKEN_RE

"""Token pattern: keeps decimals/identifiers like ``0.42``, ``iso-26262``, ``/v1``."""

STOPWORDS = frozenset(
    """a an and are as at be by can could do does for from has have how i if in into is
    it its may me must no not of on or our should so than that the their them then there
    these they this those to was we were what when where which who why will with would
    you your""".split()
)

K1 = 1.2
"""Term-frequency saturation (BM25). k1 → ∞ degenerates to plain TF weighting."""

B = 0.75
"""Length-normalisation strength (BM25). b = 0 removes normalisation entirely."""

BM25_PLUS_DELTA = 0.5
"""BM25+ lower bound (Lv & Zhai 2011) so a term present once still scores."""


def stem(token: str) -> str:
    """Return the Porter stem of a token.

    Inflection and derivation are the dominant cause of lexical false-negatives in
    routing and BM25: ``"retrieval"``, ``"retriever"`` and ``"retrieve"`` are one
    concept but three exact-match tokens, and ``"discussion"`` never matches
    ``"discussed"``. Porter's measure-gated suffix stripping collapses those without
    mangling short words or identifiers (see :mod:`retrieval.stemmer`).

    The SAME function feeds index construction and query tokenisation, so stemming
    can never create an index/query asymmetry.

    Args:
        token: A lower-cased content token.

    Returns:
        The stemmed token (unchanged for numbers and 1-2 character tokens).
    """
    return porter_stem(token)


def tokenize(text: str) -> list[str]:
    """Tokenise text for lexical scoring.

    Args:
        text: Any text.

    Returns:
        Lower-cased, stemmed content tokens with English stopwords removed.
        Numbers, identifiers and hyphenated/slashed terms are preserved because
        they are exactly the tokens dense embeddings lose. The SAME function feeds
        both index construction and query terms, so stemming can never create an
        index/query asymmetry.
    """
    return [
        stem(token)
        for token in _TOKEN_RE.findall(text.lower())
        if token not in STOPWORDS
    ]


@dataclass(frozen=True)
class LexicalDoc:
    """One indexed chunk.

    Attributes:
        chunk_id: Canonical chunk id.
        section_id: Owning section (the routing scope key).
        page: One-based start page.
        text: Chunk text (returned as evidence by the retriever).
        term_frequencies: Term -> count.
        length: Token count of the chunk.
    """

    chunk_id: str
    section_id: str
    page: int
    text: str
    term_frequencies: dict[str, int] = field(default_factory=dict)
    length: int = 0


@dataclass(frozen=True)
class LexicalHit:
    """A BM25 hit.

    Attributes:
        chunk_id: Canonical chunk id.
        section_id: Owning section id.
        page: One-based start page.
        text: Chunk text.
        score: BM25 score (higher is better).
    """

    chunk_id: str
    section_id: str
    page: int
    text: str
    score: float


class BM25Index:
    """In-memory BM25 (Okapi/BM25+) index over a document's chunks.

    Immutable after construction, so it is safe to share across worker threads.
    """

    def __init__(self, docs: list[LexicalDoc], k1: float = K1, b: float = B) -> None:
        """Build the index statistics.

        Args:
            docs: The chunks to index.
            k1: Term-frequency saturation parameter.
            b: Length-normalisation strength.
        """
        self._docs = docs
        self._k1 = k1
        self._b = b
        self._n = len(docs)
        self._avgdl = (
            sum(doc.length for doc in docs) / self._n if self._n else 0.0
        )
        document_frequency: Counter[str] = Counter()
        for doc in docs:
            document_frequency.update(doc.term_frequencies.keys())
        self._df = document_frequency

    @classmethod
    def from_chunks(
        cls, chunks: list[dict[str, object]], k1: float = K1, b: float = B
    ) -> BM25Index:
        """Build an index from raw chunk payloads.

        Args:
            chunks: Dicts with ``chunk_id``, ``section_id``, ``page`` and ``text``.
            k1: Term-frequency saturation parameter.
            b: Length-normalisation strength.

        Returns:
            The built index.
        """
        docs: list[LexicalDoc] = []
        for chunk in chunks:
            text = str(chunk.get("text", "") or "")
            tokens = tokenize(text)
            raw_page = chunk.get("page", 0)
            docs.append(
                LexicalDoc(
                    chunk_id=str(chunk.get("chunk_id", "")),
                    section_id=str(chunk.get("section_id", "")),
                    page=int(raw_page) if isinstance(raw_page, (int, float)) else 0,
                    text=text,
                    term_frequencies=dict(Counter(tokens)),
                    length=len(tokens),
                )
            )
        return cls(docs, k1=k1, b=b)

    @property
    def size(self) -> int:
        """Number of indexed chunks."""
        return self._n

    def idf(self, term: str) -> float:
        """Smooth inverse document frequency of a term.

        Args:
            term: A single token.

        Returns:
            ``ln((N - df + 0.5) / (df + 0.5) + 1)``; always positive.
        """
        df = self._df.get(term, 0)
        return math.log((self._n - df + 0.5) / (df + 0.5) + 1.0)

    def score(self, query_terms: list[str]) -> list[LexicalHit]:
        """Score every chunk against the query terms.

        Args:
            query_terms: Tokenised query terms.

        Returns:
            Hits with a positive score, ordered by descending score then chunk id
            (deterministic tie-break).
        """
        if not self._n or not query_terms:
            return []
        unique_terms = list(dict.fromkeys(query_terms))
        idfs = {term: self.idf(term) for term in unique_terms}
        hits: list[LexicalHit] = []
        for doc in self._docs:
            score = 0.0
            length_norm = (
                self._k1 * (1.0 - self._b + self._b * (doc.length / self._avgdl))
                if self._avgdl > 0
                else self._k1
            )
            for term in unique_terms:
                frequency = doc.term_frequencies.get(term, 0)
                if frequency <= 0:
                    continue
                idf = idfs[term]
                score += idf * (
                    (frequency * (self._k1 + 1.0)) / (frequency + length_norm)
                )
                score += idf * BM25_PLUS_DELTA  # BM25+ lower bound
            if score > 0.0:
                hits.append(
                    LexicalHit(
                        chunk_id=doc.chunk_id,
                        section_id=doc.section_id,
                        page=doc.page,
                        text=doc.text,
                        score=score,
                    )
                )
        hits.sort(key=lambda hit: (-hit.score, hit.chunk_id))
        return hits


class LexicalIndexCache:
    """Small TTL cache of per-document BM25 indexes (thread-safe).

    Building an index is O(total chunk tokens) and the corpus only changes on
    ingest/tombstone, so caching keeps hybrid search's added latency in the
    sub-second range after the first query for a document.

    The TTL is *sliding*: every cache hit refreshes the entry's timestamp, so a
document that is being actively queried never expires mid-traffic. Before this,
a fixed 300 s TTL forced a full index rebuild (tens of seconds on a
multi-thousand-page document, prodtest finding F5) every five minutes even for
the hottest document.
    """

    def __init__(self, ttl_seconds: float = 900.0, max_entries: int = 64) -> None:
        """Initialize the cache.

        Args:
            ttl_seconds: Entry lifetime since last access (sliding).
            max_entries: Maximum cached documents (least recently used evicted first).
        """
        self._ttl = ttl_seconds
        self._max = max_entries
        self._entries: dict[tuple[str, str], tuple[float, BM25Index]] = {}
        self._lock = threading.Lock()

    def get(self, tenant_id: str, doc_id: str) -> BM25Index | None:
        """Return a cached index when fresh, refreshing its access timestamp.

        Args:
            tenant_id: Owning tenant.
            doc_id: Document id.

        Returns:
            The cached index or None when absent/expired.
        """
        key = (tenant_id, doc_id)
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            created_at, index = entry
            if now - created_at > self._ttl:
                self._entries.pop(key, None)
                return None
            # Sliding TTL: this access keeps a hot document's index resident, so
            # steady-state routing never pays a multi-second rebuild.
            self._entries[key] = (now, index)
            return index

    def put(self, tenant_id: str, doc_id: str, index: BM25Index) -> None:
        """Store an index, evicting the oldest entry when full.

        Args:
            tenant_id: Owning tenant.
            doc_id: Document id.
            index: The built index.
        """
        key = (tenant_id, doc_id)
        with self._lock:
            if len(self._entries) >= self._max and key not in self._entries:
                # Evict the least recently *accessed* entry (sliding timestamps
                # make this an LRU, not a FIFO of build times).
                oldest = min(self._entries.items(), key=lambda item: item[1][0])[0]
                self._entries.pop(oldest, None)
            self._entries[key] = (time.monotonic(), index)

    def invalidate(self, tenant_id: str, doc_id: str) -> None:
        """Drop one document's cached index (call after re-ingest/tombstone).

        Args:
            tenant_id: Owning tenant.
            doc_id: Document id.
        """
        with self._lock:
            self._entries.pop((tenant_id, doc_id), None)

    def clear(self) -> None:
        """Drop every cached index (test/maintenance hook)."""
        with self._lock:
            self._entries.clear()
