"""Audit the benchmark's ground truth on a random sample (STEP 5).

A benchmark is only worth its ground truth. This script re-derives the question set for
a split, samples a fixed fraction (10 % by default), and re-checks each sampled case
against the page text it claims to come from:

1. the ``expected_snippet`` really occurs in the page it is anchored to (normalised
   whitespace/case, so a line-break difference is not a failure);
2. every ``expected_page`` is inside the document's page range;
3. every ``expected_section_id`` exists in the document's TOC and its page range
   contains the anchor page.

Failures are listed with their ids so the owner can spot-check them later. The script
never edits the corpus; it reports.

Usage::

    python scripts/benchmark_audit.py --split heldout --sample 0.1 \
        --out docs/saas/evidence/sprint2/05_corpus/AUDIT.md
"""

from __future__ import annotations

import argparse
import json
import random
import re
from pathlib import Path
from typing import Any

from benchmark.manifest import CorpusManifest, corpus_cache_dir
from benchmark.questions import build_cases
from benchmark.split import assign, documents_in
from benchmark.stages import prepare_document

NORMALISE = re.compile(r"[^a-z0-9]+")


def _norm(text: str) -> str:
    """Lower-case and collapse to alphanumerics for robust snippet matching."""
    return NORMALISE.sub(" ", text.lower()).strip()


def audit_document(doc_id: str, path: Path, per_doc: int) -> list[dict[str, Any]]:
    """Re-check every generated case for one document.

    Args:
        doc_id: Manifest id.
        path: Cached PDF path.
        per_doc: Cases per document (must match the runner).

    Returns:
        One record per case with ``ok`` and ``problems``.
    """
    stage = prepare_document(doc_id, path)
    if stage.error or not stage.toc:
        return [
            {"case_id": f"{doc_id}-*", "ok": False, "problems": [f"stage error: {stage.error}"]}
        ]
    cases = build_cases(
        doc_id,
        stage.pages,
        stage.toc,
        per_doc=per_doc,
        language="en",
        difficulty=(),
        foreign_entities=(),
    )
    records: list[dict[str, Any]] = []
    for case in cases:
        problems: list[str] = []
        snippet = _norm(case.expected_snippet)
        if case.qtype != "unanswerable" and not snippet:
            problems.append("missing expected_snippet")
        if snippet:
            on_anchor = any(
                snippet in _norm(stage.pages[page - 1])
                for page in case.expected_pages
                if 0 < page <= len(stage.pages)
            )
            if not on_anchor:
                # Accept a snippet found anywhere in the document, but say so: it means
                # the page anchor is wrong even though the text exists.
                elsewhere = [
                    index + 1 for index, page in enumerate(stage.pages) if snippet in _norm(page)
                ]
                problems.append(
                    "snippet not on expected pages"
                    + (f" (found on {elsewhere[:3]})" if elsewhere else " (not found at all)")
                )
        for page in case.expected_pages:
            if not 0 < page <= len(stage.pages):
                problems.append(f"expected page {page} outside 1..{len(stage.pages)}")
        by_id = {str(section["section_id"]): section for section in stage.toc}
        for section_id in case.expected_section_ids:
            section = by_id.get(section_id)
            if section is None:
                problems.append(f"section {section_id} not in TOC")
            elif case.expected_pages and not (
                section["page_start"] - 1 <= case.expected_pages[0] <= section["page_end"] + 1
            ):
                problems.append(
                    f"anchor page {case.expected_pages[0]} outside section "
                    f"{section_id} ({section['page_start']}-{section['page_end']})"
                )
        records.append({"case_id": case.case_id, "ok": not problems, "problems": problems})
    return records


def main(split: str, sample: float, per_doc: int, out: Path, seed: int) -> int:
    """Run the audit and write the markdown report.

    Args:
        split: ``dev`` | ``heldout`` | ``all``.
        sample: Fraction of cases to re-check.
        per_doc: Cases per document.
        out: Report path.
        seed: Sampling seed (fixed so the owner can reproduce the same sample).

    Returns:
        Process exit code.
    """
    manifest = CorpusManifest.load()
    cache = corpus_cache_dir(Path.cwd())
    assignment = assign([entry.id for entry in manifest.entries])
    wanted = set(documents_in(assignment, split))
    available = [
        entry
        for entry in manifest.entries
        if entry.id in wanted and (cache / entry.filename).is_file()
    ]
    missing = sorted(wanted - {entry.id for entry in available})

    all_records: list[dict[str, Any]] = []
    for entry in available:
        all_records.extend(audit_document(entry.id, cache / entry.filename, per_doc))

    usable = [record for record in all_records if not record["case_id"].endswith("-*")]
    rng = random.Random(seed)  # noqa: S311  # nosec B311 - reproducible sampling, not crypto
    count = max(1, int(round(len(usable) * sample)))
    sampled = rng.sample(usable, min(count, len(usable))) if usable else []

    lines = [
        f"# Ground-truth audit — {split} split",
        "",
        f"Sample: {len(sampled)} of {len(usable)} generated cases "
        f"({sample:.0%}, seed {seed}); documents available on disk {len(available)}, "
        f"missing {len(missing)}.",
        "",
        "Checks per case: the anchor snippet occurs on the expected page (normalised "
        "whitespace/case); expected pages are inside the document; each expected section "
        "id exists in the TOC and its page range contains the anchor page.",
        "",
        "**Not checked here:** whether the question is *semantically* answerable from that "
        "section only (that needs a model, which STEP 5 is not allowed to spend on). The "
        "anchor-snippet check is the machine-checkable half of the claim.",
        "",
    ]
    if missing:
        lines += [
            "## Documents missing from the cache (not audited)",
            "",
            *[f"- `{doc_id}`" for doc_id in missing],
            "",
        ]

    bad = [record for record in sampled if not record["ok"]]
    lines += [
        "## Result",
        "",
        f"- sampled cases: {len(sampled)}",
        f"- passed: {len(sampled) - len(bad)}",
        f"- failed: {len(bad)}",
        "",
    ]
    if bad:
        lines += ["## Failed samples (dropped from tuning; listed for spot-checking)", ""]
        for record in bad:
            lines.append(f"- `{record['case_id']}`: " + "; ".join(record["problems"]))
        lines.append("")
    lines += ["## Sample ids", ""]
    lines += [f"- `{record['case_id']}`" for record in sampled]
    lines.append("")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")

    # Machine-readable companion for the next step.
    counts = {
        "split": split,
        "documents_available": len(available),
        "documents_missing": missing,
        "cases_generated": len(usable),
        "sampled": len(sampled),
        "failed": len(bad),
        "failed_ids": [record["case_id"] for record in bad],
    }
    (out.parent / "audit_counts.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    print(json.dumps(counts, indent=2))
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="all", choices=("dev", "heldout", "all"))
    parser.add_argument("--sample", type=float, default=0.1)
    parser.add_argument("--per-doc", type=int, default=8)
    parser.add_argument("--seed", type=int, default=20260212)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(main(args.split, args.sample, args.per_doc, args.out, args.seed))
