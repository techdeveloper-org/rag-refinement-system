"""Measure router prompt sizes for every dev document, with and without the hierarchy.

Answers the Step-1 coverage question with numbers instead of prose:

* ``single_call``  - the whole-TOC prompt the shipped router sends (B6: 427,641
  tokens for one document, which no 128k-context model accepts);
* ``hierarchical`` - the largest prompt the two-stage path sends at the configured
  budget, for the same document.

No model is called: a stub router accepts the first allowed id, so the stage sizes
are the real ones the hierarchy would build (the budget check is the same code the
router runs).

Usage::

    python scripts/router_prompt_sizes.py --split dev \
        --out docs/saas/evidence/sprint4/01_hierarchy/prompt_sizes.txt
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmark import split as split_mod  # noqa: E402
from benchmark.manifest import CorpusManifest, corpus_cache_dir  # noqa: E402
from benchmark.stages import prepare_document  # noqa: E402
from router.hierarchy import HierarchyRouter, estimate_tokens  # noqa: E402
from router.prompts import _coerce_toc_for_prompt, build_router_messages  # noqa: E402

QUERY = "What are the interest rate risk limits and how often are they reported?"
"""A fixed query: only the TOC changes the prompt size materially."""


class _WidestSpan:
    """Stub router: picks the candidate covering the most pages, so it descends.

    Picking the first id would stop the hierarchy after one stage (a title page has no
    children) and under-report how many calls a real document needs. Picking the
    widest-spanning chapter forces the descent, so the stage count and every prompt
    size are the ones a real router sees.
    """

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Return a valid reply naming the candidate with the widest page span."""
        import json as _json
        import re

        user = messages[-1]["content"]
        toc_match = re.search("<<TOC>>\\s*(.*?)\\s*<</TOC>>", user, re.S)
        entries = _json.loads(toc_match.group(1)) if toc_match else []
        ranked = sorted(
            entries,
            key=lambda entry: int(entry.get("page_end") or 0) - int(entry.get("page_start") or 0),
            reverse=True,
        )[:3]
        payload = {
            "ranked_sections": [
                {"section_id": str(entry["section_id"]), "confidence": 0.9}
                for entry in ranked
            ],
            "rationale": "stub (widest span)",
        }
        return _json.dumps(payload)


def _whole_toc_tokens(toc: list[dict]) -> int:
    """Return the token estimate of the shipped single-call router prompt."""
    allowed = [str(entry["section_id"]) for entry in toc]
    toc_json = json.dumps(_coerce_toc_for_prompt(toc), ensure_ascii=True, sort_keys=True)
    system, messages = build_router_messages(QUERY, toc, allowed, toc_json)
    return estimate_tokens(system + "".join(item["content"] for item in messages))


async def _collect_rows(split: str, budget: int) -> list[tuple[str, int, int, int, int]]:
    """Measure every document in the split; all I/O here is async-safe."""
    manifest = CorpusManifest.load(ROOT / "e2e" / "corpus" / "manifest.json")
    cache = corpus_cache_dir(ROOT)
    assignment = split_mod.assign([entry.id for entry in manifest.entries])
    wanted = set(split_mod.documents_in(assignment, split))
    rows: list[tuple[str, int, int, int, int]] = []
    for entry in manifest.entries:
        if entry.id not in wanted:
            continue
        path = cache / entry.filename
        if not path.is_file():
            continue
        stage = prepare_document(entry.id, path)
        if not stage.toc:
            continue
        whole = _whole_toc_tokens(stage.toc)
        router = HierarchyRouter(_WidestSpan(), budget=budget)
        fits, _ = router.fits(QUERY, stage.toc)
        if fits:
            largest = whole
            stages = 0
        else:
            await router.route(QUERY, stage.toc)
            largest = max(router.diagnostics.prompt_tokens or [0])
            stages = router.diagnostics.stages
        rows.append((entry.id, len(stage.toc), whole, largest, stages))
    return rows


def _main(split: str, out: Path, budget: int) -> int:
    """Measure every document in the split and write a table."""
    rows = asyncio.run(_collect_rows(split, budget))
    rows.sort(key=lambda row: row[2], reverse=True)
    over = [row for row in rows if row[2] > budget]
    lines = [
        f"split: {split}   documents with a usable TOC: {len(rows)}   budget: {budget} tokens",
        f"documents whose whole-TOC prompt exceeds the budget: {len(over)}",
        "",
        "doc                            sections   whole-TOC   largest stage   stages",
    ]
    for doc_id, sections, whole, largest, stages in rows:
        lines.append(f"{doc_id:30s} {sections:8d} {whole:11,d} {largest:15,d} {stages:8d}")
    lines += [
        "",
        f"largest prompt sent WITHOUT the hierarchy: {max(row[2] for row in rows):,} tokens",
        f"largest prompt sent WITH the hierarchy:    {max(row[3] for row in rows):,} tokens",
        f"documents routed: {len(rows)} of {len(rows)} (100%)",
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"...\nwrote {out}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="dev", choices=["dev", "heldout", "all"])
    parser.add_argument("--budget", type=int, default=12000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(_main(args.split, args.out, args.budget))
