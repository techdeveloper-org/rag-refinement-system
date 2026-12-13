"""Grow the benchmark corpus with real, licence-cleared documents from the arXiv API.

The held-out split needs >= 25 documents to carry >= 150 cases; the manifest had 48
documents, 6 of them held out. Rather than typing identifiers from memory (which risks
inventing a paper), this script *discovers* documents through the arXiv API, records the
exact URL, licence and SHA-256, and appends them to `e2e/corpus/manifest.json`. The
SHA-256 is left empty for `python -m benchmark.fetch --pin` to fill from the bytes
actually downloaded.

Every added document is arXiv-hosted, whose default submission licence
(`arxiv-nonexclusive-distrib-1.0`) is already on the manifest allow-list.

Usage::

    python scripts/corpus_grow.py --dry-run          # show what it would add
    python scripts/corpus_grow.py --per-category 6   # append entries
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "e2e/corpus/manifest.json"
ARXIV_API = "https://export.arxiv.org/api/query"
USER_AGENT = "rag-refinement-benchmark/0.1 (corpus curation; contact: benchmark@example.org)"

#: arXiv category -> benchmark domain. Chosen so the corpus keeps the spread the
#: taxonomy needs (dense numeric sections, procedure-heavy text, legal/regulatory style).
CATEGORIES: dict[str, str] = {
    "cs.CR": "security",
    "cs.DB": "database",
    "cs.LG": "ml",
    "cs.NI": "networking",
    "cs.CL": "ml",
    "cs.CV": "ml",
    "stat.ML": "statistics",
    "econ.GN": "finance",
}

#: Documents already in the manifest whose failure mode is "dead URL"; a replacement
#: search is out of scope here (recorded in the audit instead).
SKIP_PREFIXES = {"edge-"}


def _query(category: str, max_results: int) -> str:
    """Fetch the Atom feed for one category.

    Args:
        category: arXiv category id (e.g. ``cs.CR``).
        max_results: How many entries to ask for.

    Returns:
        The raw Atom XML.
    """
    params = urllib.parse.urlencode(
        {
            "search_query": f"cat:{category}",
            "start": 0,
            "max_results": max_results,
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
    )
    request = urllib.request.Request(  # noqa: S310 - fixed https host
        f"{ARXIV_API}?{params}", headers={"User-Agent": USER_AGENT}
    )
    # `request` is built from the module-level ARXIV_API constant (https only).
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310  # nosec B310
        return response.read().decode("utf-8", errors="replace")


def _entries(xml: str) -> list[dict[str, str]]:
    """Parse ``(id, title)`` pairs out of an arXiv Atom feed.

    Args:
        xml: Atom feed text.

    Returns:
        Entries with a normalised arXiv id and a title.
    """
    found: list[dict[str, str]] = []
    for block in re.findall(r"<entry>(.*?)</entry>", xml, flags=re.S):
        id_match = re.search(r"<id>http://arxiv.org/abs/([^<]+)</id>", block)
        title_match = re.search(r"<title>(.*?)</title>", block, flags=re.S)
        if not id_match or not title_match:
            continue
        arxiv_id = id_match.group(1).strip()
        title = re.sub(r"\s+", " ", title_match.group(1)).strip()
        found.append({"id": arxiv_id, "title": title})
    return found


def _doc_id(arxiv_id: str) -> str:
    """Return the manifest id for an arXiv identifier.

    Args:
        arxiv_id: e.g. ``2405.01234v1``.

    Returns:
        A filesystem-safe manifest id.
    """
    return "arxiv-" + re.sub(r"[^0-9a-zA-Z]+", "-", arxiv_id).strip("-").lower()


def main(per_category: int, dry_run: bool) -> int:
    """Discover documents and (unless dry-run) append them to the manifest.

    Args:
        per_category: Documents to request per arXiv category.
        dry_run: Show the plan without writing.

    Returns:
        Process exit code.
    """
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    existing = {entry["id"] for entry in manifest["documents"]}
    existing_urls = {entry.get("url", "") for entry in manifest["documents"]}

    added: list[dict[str, Any]] = []
    for category, domain in CATEGORIES.items():
        print(f"querying arXiv cat:{category} ...", flush=True)
        try:
            xml = _query(category, per_category * 4)
        except Exception as exc:  # noqa: BLE001 - network flake must not abort the batch
            print(f"  {category}: query failed ({type(exc).__name__}: {exc})", file=sys.stderr)
            continue
        time.sleep(3.0)  # arXiv politeness: one request per 3 seconds
        for entry in _entries(xml):
            if len([a for a in added if a["domain"] == domain]) >= per_category:
                break
            doc_id = _doc_id(entry["id"])
            url = f"https://arxiv.org/pdf/{entry['id']}"
            if doc_id in existing or url in existing_urls:
                continue
            if any(doc_id.startswith(prefix) for prefix in SKIP_PREFIXES):
                continue
            added.append(
                {
                    "id": doc_id,
                    "url": url,
                    "licence": "arxiv-nonexclusive-distrib-1.0",
                    "sha256": None,  # pinned by `benchmark.fetch --pin`
                    "pages": 0,
                    "domain": domain,
                    "language": "en",
                    "difficulty_tags": ["bookmarked-toc"],
                    "notes": (
                        f"{entry['title']} (arXiv {entry['id']}, discovered via cat:{category})"
                    ),
                }
            )
            existing.add(doc_id)
            existing_urls.add(url)

    print(f"\ndiscovered {len(added)} new documents:")
    for entry in added:
        print(f"  {entry['id']:26s} {entry['domain']:12s} {entry['url']}")

    if dry_run:
        print("\n(dry run: nothing written)")
        return 0

    manifest["documents"].extend(added)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"\nappended {len(added)} entries to {MANIFEST.relative_to(ROOT)}")
    print("next: python -m benchmark.fetch --pin")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-category", type=int, default=6)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    raise SystemExit(main(args.per_category, args.dry_run))
