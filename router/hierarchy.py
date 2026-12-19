"""Hierarchical routing: route a TOC that does not fit the router's prompt budget.

Why this module exists
----------------------
A real document can have a Table of Contents that no model can accept. The corpus
document ``book-postgresql16`` has 3,948 TOC sections; rendered into the shipped
routing prompt that is ~428,000 tokens, while every hosted model in use accepts
128k-131k. Before this module the only options were "send it and get HTTP 400" or
"drop the document", and neither is a product.

The fix is to route over a *hierarchy* instead of the whole TOC in one call:

1. If the whole-document prompt fits ``budget`` tokens, behave exactly as before
   (one call over the full TOC). Documents that fit are untouched - no regression.
2. Otherwise descend: first route over the top-level chapters (title + the
   section digest the pipeline already stores), keep the best ``breadth`` of
   them, and repeat over *only their* children. A level whose own sibling list
   is still too large is split into contiguous page blocks with compact labels.
   When the surviving subtree fits the budget, one final call routes over its
   real sections and those ids are the answer.
3. Every prompt this module builds is measured before it is sent. If a prompt
   would exceed ``budget`` the stage either narrows further or raises - it never
   sends an over-budget prompt and it never truncates a title or a page range
   silently. Each stage is logged (``logger.info``) and counted in
   :class:`HierarchyDiagnostics`, which the router attaches to its output so a
   benchmark report can say how many calls a document actually needed.

The cost is honest and visible: a huge document costs 2-4 routing calls instead
of 1. A document that fits still costs exactly 1.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from router.prompts import _coerce_toc_for_prompt, build_router_messages
from router.schema import RankedSection, parse_router_llm_json

_log = logging.getLogger(__name__)

DEFAULT_PROMPT_TOKEN_BUDGET = 12000
"""Default router prompt budget in tokens (``ROUTER_PROMPT_TOKEN_BUDGET``)."""

PROMPT_TOKEN_BUDGET_ENV = "ROUTER_PROMPT_TOKEN_BUDGET"  # noqa: S105 - an env-var *name*, not a secret  # nosec B105
"""Environment variable that overrides :data:`DEFAULT_PROMPT_TOKEN_BUDGET`."""

MAX_STAGES = 8
"""Hard cap on routing stages per query (terminates any pathological TOC)."""

DEFAULT_BREADTH = 3
"""Chapters carried from one stage to the next (and block count when splitting)."""

_CHARS_PER_TOKEN = 4
"""Same 4-characters-per-token estimator as ``benchmark.stages.tokens_in``.

Using one estimator everywhere keeps a prompt-size number comparable between the
budget check, the benchmark's token metric and the report.
"""

_BLOCK_ID_PREFIX = "sec_block"
"""Prefix for synthetic block ids used at intermediate stages only.

Blocks never reach the output: the allow-list of the final stage contains real
TOC section ids only.
"""

_LABEL_TITLE_CHARS = 120
"""Characters of the first/last section title kept in a block label."""

_BLOCK_KEYWORDS = 8
"""Content words lifted from a block's section digests, so a block is scorable."""

_STOPWORDS = frozenset(
    """a about above after again all also an and any are as at be been before being
    between both but by can could did do does for from has have how if in into is it
    its may more most no not of on one only or other our out over same shall should
    so some such than that the their them then there these they this those to under
    up use used using was we were what when where which while who will with would
    you your""".split()
)
"""Function words dropped from a block's keyword digest."""


def prompt_token_budget() -> int:
    """Return the configured router prompt budget in tokens.

    Reads ``ROUTER_PROMPT_TOKEN_BUDGET`` (the name also declared in
    ``backend/app/settings.py`` and ``.env.example``); unset or invalid values fall
    back to :data:`DEFAULT_PROMPT_TOKEN_BUDGET`.

    Returns:
        A positive token budget.
    """
    raw = os.environ.get(PROMPT_TOKEN_BUDGET_ENV, "").strip()
    if not raw:
        return DEFAULT_PROMPT_TOKEN_BUDGET
    try:
        value = int(raw)
    except ValueError:
        _log.warning(
            "ignoring non-integer %s=%r; using %d",
            PROMPT_TOKEN_BUDGET_ENV,
            raw,
            DEFAULT_PROMPT_TOKEN_BUDGET,
        )
        return DEFAULT_PROMPT_TOKEN_BUDGET
    if value <= 0:
        return DEFAULT_PROMPT_TOKEN_BUDGET
    return value


def estimate_tokens(text: str) -> int:
    """Return the approximate token count of ``text``.

    Args:
        text: Prompt text.

    Returns:
        ``ceil(len(text) / 4)``, or 0 for an empty/whitespace-only string.
    """
    return math.ceil(len(text) / _CHARS_PER_TOKEN) if text.strip() else 0


def build_stage_prompt(
    query: str,
    entries: Sequence[Mapping[str, Any]],
) -> tuple[str, list[dict[str, str]], int]:
    """Build one routing prompt over ``entries`` and measure it.

    Args:
        query: The untrusted user query.
        entries: The candidate TOC entries for this stage.

    Returns:
        ``(system, messages, prompt_tokens)``.
    """
    allowed = [str(entry["section_id"]) for entry in entries]
    toc_json = json.dumps(_coerce_toc_for_prompt(entries), ensure_ascii=True, sort_keys=True)
    system, messages = build_router_messages(query, entries, allowed, toc_json)
    tokens = estimate_tokens(system + "".join(item["content"] for item in messages))
    return system, messages, tokens


@dataclass
class HierarchyDiagnostics:
    """What the hierarchical path actually did for one query.

    Attributes:
        used: True when the hierarchical path ran (False for a fitting TOC).
        reason: Human-readable trigger, e.g. ``"toc 427641 > budget 12000"``.
        stages: Number of routing LLM calls made.
        prompt_tokens: Estimated tokens of each stage prompt, in call order.
        budget: The budget the stages were held to.
    """

    used: bool = False
    reason: str = ""
    stages: int = 0
    prompt_tokens: list[int] = field(default_factory=list)
    budget: int = DEFAULT_PROMPT_TOKEN_BUDGET

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable form."""
        return {
            "used": self.used,
            "reason": self.reason,
            "stages": self.stages,
            "prompt_tokens": list(self.prompt_tokens),
            "budget": self.budget,
        }


@dataclass
class _Branch:
    """One TOC entry and its direct children (a chapter and its subsections)."""

    entry: Mapping[str, Any]
    children: list[_Branch] = field(default_factory=list)

    @property
    def section_id(self) -> str:
        """Return this branch's section id as a string."""
        return str(self.entry.get("section_id", ""))


@dataclass
class HierarchyResult:
    """The outcome of one hierarchical route.

    Attributes:
        ranked: Ranked sections, in the order the final stage returned them.
        rationale: The final stage's rationale text.
        diagnostics: Call/stage accounting for the report and the logs.
    """

    ranked: list[RankedSection]
    rationale: str
    diagnostics: HierarchyDiagnostics


def build_tree(toc: Sequence[Mapping[str, Any]]) -> list[_Branch]:
    """Nest a flat TOC into chapters and children using the ``level`` field.

    Entries are kept in document order. An entry becomes a child of the nearest
    previous entry with a strictly smaller level; an entry whose level is not
    greater than any previous level becomes a root. A TOC with no usable levels
    (all equal, all missing) yields a flat list of roots, which the block
    splitting in :func:`_group_blocks` still handles.

    Args:
        toc: Authoritative TOC entries.

    Returns:
        The root branches, in document order.
    """
    roots: list[_Branch] = []
    stack: list[_Branch] = []
    for entry in toc:
        try:
            level = int(entry.get("level") or 1)
        except (TypeError, ValueError):
            level = 1
        node = _Branch(entry=entry)
        while stack and _level(stack[-1].entry) >= level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def _level(entry: Mapping[str, Any]) -> int:
    """Return an entry's nesting level as an int (default 1)."""
    try:
        return int(entry.get("level") or 1)
    except (TypeError, ValueError):
        return 1


def flatten_entries(branches: Sequence[_Branch]) -> list[Mapping[str, Any]]:
    """Return every entry under ``branches`` (each branch included), document order.

    Args:
        branches: Branches to flatten.

    Returns:
        The entries, without duplicates.
    """
    seen: set[str] = set()
    entries: list[Mapping[str, Any]] = []

    def walk(nodes: Sequence[_Branch]) -> None:
        for node in nodes:
            section_id = node.section_id
            if section_id and section_id not in seen:
                seen.add(section_id)
                entries.append(node.entry)
            walk(node.children)

    walk(branches)
    return entries


def _short(text: Any, limit: int = _LABEL_TITLE_CHARS) -> str:
    """Collapse whitespace and bound a title for a block label."""
    cleaned = " ".join(str(text or "").split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def _block_keywords(chunk: Sequence[_Branch], limit: int = _BLOCK_KEYWORDS) -> str:
    """Return the most frequent content words across a block's section digests.

    A block label that only repeats its first two titles hides everything else the
    block contains, so a router cannot score it. Lifting the block's most frequent
    content words (from the same title + summary digests ingestion stores) gives
    the router real signal while keeping the label to one line.

    Args:
        chunk: The branches the block covers.
        limit: Maximum number of keywords.

    Returns:
        A comma-separated keyword list (empty when the digests have no content words).
    """
    counts: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    for position, branch in enumerate(chunk):
        text = f"{branch.entry.get('title', '')} {branch.entry.get('summary', '')}"
        for word in re.split(r"[^a-z0-9]+", text.lower()):
            if len(word) < 4 or word in _STOPWORDS:
                continue
            counts[word] = counts.get(word, 0) + 1
            first_seen.setdefault(word, position)
    ranked = sorted(counts, key=lambda word: (-counts[word], first_seen[word]))
    return ", ".join(ranked[:limit])


def _group_blocks(
    branches: Sequence[_Branch], block_count: int
) -> list[_Branch]:
    """Split a too-large sibling list into contiguous, compactly labelled blocks.

    This is the last resort for a document whose TOC has no usable nesting (a
    flat 4,000-row list) or whose one level is still too big. Each block becomes a
    synthetic branch whose children are the real entries it covers, so the next
    stage routes over real sections again. The label carries the page span, the
    section count and the first two titles - a real (if coarse) summary rather than
    a truncated dump.

    Args:
        branches: The siblings that do not fit one prompt.
        block_count: How many blocks to split them into (``>= 2``).

    Returns:
        Synthetic branches, in document order (empty when there is nothing to do).
    """
    if not branches:
        return []
    count = max(2, min(block_count, len(branches)))
    size = math.ceil(len(branches) / count)
    blocks: list[_Branch] = []
    for index, start in enumerate(range(0, len(branches), size)):
        chunk = list(branches[start : start + size])
        if not chunk:
            continue
        first, last = chunk[0].entry, chunk[-1].entry
        titles = "; ".join(_short(item.entry.get("title")) for item in chunk[:2])
        if len(chunk) > 2:
            titles += "; …"
        keywords = _block_keywords(chunk)
        label = (
            f"Sections {start + 1}-{start + len(chunk)} of {len(branches)} "
            f"(pp. {first.get('page_start')}-{last.get('page_end')}): {titles}"
        )
        if keywords:
            label += f" | keywords: {keywords}"
        entry = {
            "section_id": f"{_BLOCK_ID_PREFIX}{index:04d}",
            "level": _level(first),
            "title": label,
            "page_start": first.get("page_start"),
            "page_end": last.get("page_end"),
        }
        blocks.append(_Branch(entry=entry, children=chunk))
    return blocks


def expand(branches: Sequence[_Branch]) -> list[_Branch]:
    """Return the children of ``branches``, keeping childless branches themselves.

    Descending into a chapter means routing over its subsections; a leaf keeps its
    own entry in the pool so it can still be selected.

    Args:
        branches: The chosen branches.

    Returns:
        The next stage's candidate branches.
    """
    expanded: list[_Branch] = []
    for branch in branches:
        expanded.extend(branch.children if branch.children else [branch])
    return expanded


class HierarchyRouter:
    """Route queries over a TOC that exceeds the router prompt budget."""

    def __init__(
        self,
        llm: Any,
        *,
        budget: int | None = None,
        breadth: int = DEFAULT_BREADTH,
        max_stages: int = MAX_STAGES,
    ) -> None:
        """Bind the router to a routing LLM.

        Args:
            llm: A ``RouterLLM`` implementation (``complete(system, messages)``).
            budget: Prompt token budget; defaults to :func:`prompt_token_budget`.
            breadth: Chapters kept per stage (also the block-split count).
            max_stages: Hard cap on routing calls for one query.
        """
        self._llm = llm
        self.budget = budget if budget and budget > 0 else prompt_token_budget()
        self.breadth = max(1, breadth)
        self.max_stages = max(1, max_stages)
        self.diagnostics = HierarchyDiagnostics(budget=self.budget)

    def fits(self, query: str, entries: Sequence[Mapping[str, Any]]) -> tuple[bool, int]:
        """Return whether a candidate list fits the budget, and its size.

        Args:
            query: The user query (part of the prompt).
            entries: Candidate entries.

        Returns:
            ``(fits, prompt_tokens)``.
        """
        if not entries:
            return True, 0
        _system, _messages, tokens = build_stage_prompt(query, entries)
        return tokens <= self.budget, tokens

    async def route(
        self,
        query: str,
        toc: Sequence[Mapping[str, Any]],
    ) -> HierarchyResult:
        """Route ``query`` over ``toc`` hierarchically.

        Args:
            query: The untrusted user query.
            toc: The full TOC (its size is why this path was chosen).

        Returns:
            The ranked real sections from the final stage.

        Raises:
            ValueError: When a stage prompt cannot be built within the budget, or
                when the LLM reply fails strict validation (the caller takes the
                deterministic fallback, as it does for a single-call failure).
        """
        self.diagnostics.used = True
        if not self.diagnostics.reason:
            self.diagnostics.reason = f"toc over budget {self.budget}"
        roots = build_tree(toc)
        ranked, rationale = await self._route_scope(query, roots, depth=0)
        return HierarchyResult(ranked=ranked, rationale=rationale, diagnostics=self.diagnostics)

    async def _route_scope(
        self, query: str, scope: Sequence[_Branch], depth: int
    ) -> tuple[list[RankedSection], str]:
        """Route over one scope, descending until the surviving subtree fits.

        Args:
            query: The user query.
            scope: Branches in the current scope.
            depth: Recursion depth (guards against pathological nesting).

        Returns:
            ``(ranked sections, rationale)`` from the deepest stage.

        Raises:
            ValueError: On an unbuildable prompt or an invalid LLM reply.
        """
        if not scope:
            return [], ""
        if depth >= self.max_stages:
            # Out of stages: narrow deterministically (no LLM call) to the first
            # branch's descendants until the remaining subtree fits the budget.
            while flatten_entries(scope) and not self.fits(query, flatten_entries(scope))[0]:
                narrowed = expand(scope[:1])
                if not narrowed or flatten_entries(narrowed) == flatten_entries(scope):
                    break
                scope = narrowed
            _log.info(
                "hierarchy: stage cap %d reached; routing over %d remaining entries",
                self.max_stages,
                len(flatten_entries(scope)),
            )
            return await self._call(query, flatten_entries(scope))

        entries = flatten_entries(scope)
        fits, tokens = self.fits(query, entries)
        if fits:
            return await self._call(query, entries)

        candidates = [branch.entry for branch in scope]
        grouped = False
        if len(candidates) < 2 or not self.fits(query, candidates)[0]:
            # The sibling list itself is too large: split it into blocks first.
            blocks = _group_blocks(scope, self.breadth)
            if not blocks:
                return await self._call(query, entries)
            _log.info(
                "hierarchy: %d entries over budget (%d > %d tokens); routing over %d blocks",
                len(entries),
                tokens,
                self.budget,
                len(blocks),
            )
            scope = blocks
            candidates = [branch.entry for branch in scope]
            grouped = True

        ranked, rationale = await self._call(query, candidates)
        # Blocks are a disjoint partition of the scope: keeping more than one of
        # them would not narrow anything, so the best block wins and the rest of
        # the scope is dropped.
        chosen = self._choose(ranked, scope, limit=1 if grouped else self.breadth)
        if not chosen:
            return [], rationale
        if all(not branch.children for branch in chosen):
            # The candidates were real leaf sections: nothing left to descend into.
            return ranked, rationale
        next_scope = expand(chosen)
        if flatten_entries(next_scope) == entries:
            # No progress (the chosen chapter is the whole scope): descend into its
            # best child only, never resend an over-budget prompt.
            next_scope = expand(chosen[:1])
            if flatten_entries(next_scope) == entries:
                return await self._call(query, entries)
        return await self._route_scope(query, next_scope, depth + 1)

    def _choose(
        self,
        ranked: Sequence[RankedSection],
        scope: Sequence[_Branch],
        limit: int | None = None,
    ) -> list[_Branch]:
        """Map the stage's ranking back to branches, best first.

        Args:
            ranked: The stage's validated ranking.
            scope: The stage's candidate branches.
            limit: How many branches to keep (default ``breadth``).

        Returns:
            The chosen branches, best first (empty when nothing was ranked, which
            the caller turns into the deterministic fallback).
        """
        keep = max(1, limit if limit is not None else self.breadth)
        by_id = {branch.section_id: branch for branch in scope}
        chosen: list[_Branch] = []
        for item in ranked:
            branch = by_id.get(item.section_id)
            if branch is None:
                continue
            chosen.append(branch)
            if len(chosen) >= keep:
                break
        return chosen

    async def _call(
        self, query: str, entries: Sequence[Mapping[str, Any]]
    ) -> tuple[list[RankedSection], str]:
        """Make one bounded routing call over ``entries``.

        Args:
            query: The user query.
            entries: Candidate entries for this call.

        Returns:
            ``(validated ranked sections, rationale)`` restricted to ``entries``.

        Raises:
            ValueError: When the prompt would exceed the budget (a bug, never a
                silent truncation) or when the reply fails strict validation.
        """
        if not entries:
            return [], ""
        system, messages, tokens = build_stage_prompt(query, entries)
        if tokens > self.budget:
            raise ValueError(
                f"hierarchy stage prompt is {tokens} tokens, over the {self.budget} budget"
            )
        self.diagnostics.stages += 1
        self.diagnostics.prompt_tokens.append(tokens)
        _log.info(
            "hierarchy stage %d: %d candidate sections, %d prompt tokens (budget %d)",
            self.diagnostics.stages,
            len(entries),
            tokens,
            self.budget,
        )
        raw = await self._llm.complete(system, messages)
        parsed = parse_router_llm_json(raw)
        allowed = {str(entry["section_id"]) for entry in entries}
        ranked = [item for item in parsed.ranked_sections if item.section_id in allowed]
        return ranked, parsed.rationale
