"""Prod-test harness 1: TOC extraction validation across the downloaded corpus.

For every PDF in e2e/prodtest/corpus/ this runs the real ingestion parser +
TOC extractor and validates structural correctness:

  * parse succeeds and yields text
  * scenario classification (A bookmarks / B heuristic / C fallback)
  * every resolved range is valid: 1 <= page_start <= page_end <= total_pages
  * ranges are pairwise disjoint (no overlapping sections)
  * sections cover a sensible share of the document (>= 2 sections for A/B)
  * spot check: a sample of section titles actually appear on/near their
    start page (fuzzy containment, case-insensitive, alnum-normalised)

Writes e2e/prodtest/reports/toc_validation.json and prints a table.
Usage: python e2e/prodtest/validate_toc.py
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from ingestion.parser import PyMuPDFParser  # noqa: E402
from ingestion.toc_extractor import extract_toc  # noqa: E402

CORPUS = HERE / "corpus"
REPORTS = HERE / "reports"


def _norm(text: str) -> str:
    """Lowercase and strip non-alphanumerics for fuzzy title matching."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def validate(path: Path) -> dict:
    """Run parse + TOC extraction on one PDF and validate the result."""
    rec: dict = {"file": path.name, "size_kb": path.stat().st_size // 1024}
    data = path.read_bytes()
    parser = PyMuPDFParser()
    t0 = time.perf_counter()
    try:
        doc = parser.parse(data)
    except Exception as exc:  # noqa: BLE001
        rec["status"] = f"PARSE_FAIL: {type(exc).__name__}: {exc}"
        return rec
    rec["parse_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    rec["pages"] = doc.page_count
    rec["chars"] = sum(len(p.text) for p in doc.pages)

    t0 = time.perf_counter()
    try:
        result = extract_toc(doc)
    except Exception as exc:  # noqa: BLE001
        rec["status"] = f"TOC_FAIL: {type(exc).__name__}: {exc}"
        return rec
    rec["toc_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    rec["scenario"] = result.scenario
    rec["fallback_only"] = result.fallback_only
    entries = result.entries
    rec["sections"] = len(entries)

    failures: list[str] = []
    if not any(p.text.strip() for p in doc.pages):
        failures.append("no text extracted (image-only PDF?)")
    seen_spans: dict[int, list[tuple[int, int, str]]] = {}
    for e in entries:
        if not (1 <= e.page_start <= e.page_end <= doc.page_count):
            failures.append(f"invalid range {e.title!r}: {e.page_start}-{e.page_end}")
        # Nested levels legitimately nest. Same-level siblings must be disjoint
        # EXCEPT when they share a start page (by-design shared-page sections,
        # documented in _derive_page_ranges).
        for (s, p, t) in seen_spans.get(e.level, []):
            if e.page_start <= p and s <= e.page_end and s != e.page_start:
                failures.append(f"sibling overlap {t!r} with {e.title!r}")
        seen_spans.setdefault(e.level, []).append((e.page_start, e.page_end, e.title))
    if result.scenario in ("A", "B") and len(entries) < 2:
        failures.append(f"scenario {result.scenario} but only {len(entries)} sections")

    # Spot check: up to 8 sample titles must appear on/near their start page.
    page_texts = [p.text for p in doc.pages]
    if page_texts and entries:
        import random

        rng = random.Random(42)  # noqa: S311 - seeded spot-check sampling
        sample = rng.sample(entries, min(8, len(entries)))
        hits = 0
        for e in sample:
            idx = e.page_start - 1
            window = "".join(page_texts[max(0, idx - 1): idx + 2])
            if _norm(e.title)[:24] and _norm(e.title)[:24] in _norm(window):
                hits += 1
        rec["title_spotcheck"] = f"{hits}/{len(sample)}"
        if hits < max(1, len(sample) // 2):
            failures.append(f"title spot-check weak: {hits}/{len(sample)}")
    rec["status"] = "OK" if not failures else "FAIL: " + "; ".join(failures[:3])
    return rec


def main() -> int:
    """Validate the whole corpus and write the report."""
    REPORTS.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(CORPUS.glob("*.pdf"))
    rows = []
    for p in pdfs:
        row = validate(p)
        rows.append(row)
        print(
            f"  [{row['status'][:4]}] {p.name[:44]:44s} "
            f"pages={row.get('pages', '?'):>4} scenario={row.get('scenario', '?')} "
            f"sections={row.get('sections', '?'):>3} "
            f"parse={row.get('parse_ms', '?')}ms toc={row.get('toc_ms', '?')}ms "
            f"spot={row.get('title_spotcheck', '-')}",
            flush=True,
        )
    ok = sum(1 for r in rows if r["status"] == "OK")
    (REPORTS / "toc_validation.json").write_text(json.dumps(rows, indent=2))
    print(f"\nTOC validation: {ok}/{len(rows)} OK")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
