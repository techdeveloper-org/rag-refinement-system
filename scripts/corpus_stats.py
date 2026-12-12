"""Report benchmark corpus composition: documents and cases per split, domain and style.

Answers the STEP 5 questions with numbers instead of impressions: how many documents and
cases each split carries, whether the held-out split reaches the >= 150 cases / >= 10 %
unanswerable / >= 15 % multi-section targets, and which documents are still missing from
the cache.

Usage::

    python scripts/corpus_stats.py --out docs/saas/evidence/sprint2/05_corpus/STATS.md
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from benchmark.manifest import CorpusManifest, corpus_cache_dir
from benchmark.questions import build_cases, foreign_entities_for
from benchmark.split import assign, documents_in
from benchmark.stages import prepare_document

TARGETS = {
    "heldout_documents": 25,
    "heldout_cases": 150,
    "unanswerable_share": 0.10,
    "multi_section_share": 0.15,
}


def main(out: Path, per_doc: int) -> int:
    """Collect and write the composition report.

    Args:
        out: Markdown report path.
        per_doc: Cases per document (must match the runner).

    Returns:
        Process exit code.
    """
    manifest = CorpusManifest.load()
    cache = corpus_cache_dir(Path.cwd())
    assignment = assign([entry.id for entry in manifest.entries])

    # Unanswerable cases need "foreign entities": distinctive titles of OTHER
    # documents. Build the title map first so a document's question set matches the
    # runner's exactly (without it the split reports 0 % unanswerable).
    titles: dict[str, str] = {}
    stages: dict[str, object] = {}
    for entry in manifest.entries:
        path = cache / entry.filename
        if not path.is_file():
            continue
        stage = prepare_document(entry.id, path)
        stages[entry.id] = stage
        if not stage.error and stage.toc:
            titles[entry.id] = str(stage.toc[0]["title"])

    docs: dict[str, dict[str, int]] = {}
    records: list[dict[str, object]] = []
    failed_docs: list[tuple[str, str]] = []
    for entry in manifest.entries:
        stage = stages.get(entry.id)
        if stage is None:
            continue
        split = assignment[entry.id]
        docs.setdefault(split, {"documents": 0, "with_toc": 0})
        docs[split]["documents"] += 1
        if stage.error or not stage.toc:
            failed_docs.append((entry.id, stage.error or "no toc"))
            continue
        docs[split]["with_toc"] += 1
        cases = build_cases(
            entry.id,
            stage.pages,
            stage.toc,
            per_doc=per_doc,
            language=entry.language,
            difficulty=entry.difficulty,
            foreign_entities=foreign_entities_for(entry.id, stage.pages, titles),
        )
        for case in cases:
            records.append(
                {
                    "split": split,
                    "domain": entry.domain,
                    "qtype": case.qtype,
                    "style": case.meta.get("style", "keyword"),
                    "language": entry.language,
                }
            )

    counters = {
        "cases": Counter(r["split"] for r in records),
        "qtype": Counter((r["split"], r["qtype"]) for r in records),
        "domain": Counter((r["split"], r["domain"]) for r in records),
        "style": Counter((r["split"], r["style"]) for r in records),
        "language": Counter((r["split"], r["language"]) for r in records),
    }

    lines = [
        "# Benchmark corpus composition",
        "",
        "## Documents",
        "",
        "| Split | In manifest | Cached | Parsed with a TOC |",
        "|---|---|---|---|",
    ]
    for split in ("dev", "heldout"):
        in_split = documents_in(assignment, split)
        cached = [doc for doc in in_split if (cache / f"{doc}.pdf").is_file()]
        parsed = docs.get(split, {}).get("with_toc", 0)
        lines.append(f"| {split} | {len(in_split)} | {len(cached)} | {parsed} |")

    held = counters["cases"].get("heldout", 0)
    unanswerable = counters["qtype"].get(("heldout", "unanswerable"), 0)
    multi = counters["qtype"].get(("heldout", "multi-section"), 0)
    lines += [
        "",
        "## Targets",
        "",
        "| Target | Required | Measured (heldout) | Verdict |",
        "|---|---|---|---|",
    ]
    checks = [
        (
            "held-out documents",
            TARGETS["heldout_documents"],
            docs.get("heldout", {}).get("documents", 0),
        ),
        ("held-out cases", TARGETS["heldout_cases"], held),
        ("unanswerable share", TARGETS["unanswerable_share"], unanswerable / held if held else 0.0),
        ("multi-section share", TARGETS["multi_section_share"], multi / held if held else 0.0),
    ]
    for label, required, measured in checks:
        if isinstance(required, float):
            verdict = "PASS" if measured >= required else "SHORTFALL"
            lines.append(f"| {label} | >= {required:.0%} | {measured:.1%} | {verdict} |")
        else:
            verdict = "PASS" if measured >= required else "SHORTFALL"
            lines.append(f"| {label} | >= {required} | {measured} | {verdict} |")

    lines += ["", "## Cases by split", "", "| Split | Cases |", "|---|---|"]
    for split, count in sorted(counters["cases"].items()):
        lines.append(f"| {split} | {count} |")

    lines += ["", "## Question types (heldout)", "", "| Type | Count | Share |", "|---|---|---|"]
    for (split, qtype), count in sorted(counters["qtype"].items()):
        if split != "heldout":
            continue
        lines.append(f"| {qtype} | {count} | {count / held:.1%} |")

    lines += [
        "",
        "## Question style (both splits)",
        "",
        "| Split | Style | Count |",
        "|---|---|---|",
    ]
    for (split, style), count in sorted(counters["style"].items()):
        lines.append(f"| {split} | {style} | {count} |")

    lines += ["", "## Domains (heldout)", "", "| Domain | Docs | Cases |", "|---|---|---|"]
    held_docs_by_domain = Counter(
        entry.domain
        for entry in manifest.entries
        if assignment[entry.id] == "heldout" and (cache / entry.filename).is_file()
    )
    for domain, count in sorted(counters["domain"].items()):
        if domain[0] != "heldout":
            continue
        lines.append(f"| {domain[1]} | {held_docs_by_domain.get(domain[1], 0)} | {count} |")

    if failed_docs:
        lines += ["", "## Documents cached but unusable (no TOC / parse error)", ""]
        lines += [f"- `{doc}`: {reason[:120]}" for doc, reason in failed_docs]

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out.parent / "stats.json").write_text(
        json.dumps(
            {
                "documents": {split: docs.get(split, {}) for split in ("dev", "heldout")},
                "cases": dict(counters["cases"]),
                "qtype": {f"{k[0]}:{k[1]}": v for k, v in counters["qtype"].items()},
                "style": {f"{k[0]}:{k[1]}": v for k, v in counters["style"].items()},
                "domain": {f"{k[0]}:{k[1]}": v for k, v in counters["domain"].items()},
                "failed_documents": failed_docs,
                "targets": TARGETS,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-doc", type=int, default=8)
    args = parser.parse_args()
    raise SystemExit(main(args.out, args.per_doc))
