# STEP 5 — corpus growth and ground-truth audit

## What the corpus had, and what it has now

| | before | after |
|---|---|---|
| manifest documents | 48 | **132** |
| cached documents | 39 | **123** |
| held-out documents | 6 (4 cached) | **27 (25 cached)** |
| held-out cases | 6 | **194** |
| dev documents | 42 (35 cached) | 105 (90 with a TOC) |
| dev cases | 249 | 729 |

Discovery method: `scripts/corpus_grow.py` queries the **arXiv API** per category
(`cs.CR`, `cs.DB`, `cs.LG`, `cs.NI`, `cs.CL`, `cs.CV`, `stat.ML`, `econ.GN`), so every
identifier is a real paper returned by the service rather than one typed from memory.
Each entry records URL, licence (`arxiv-nonexclusive-distrib-1.0`, already on the
manifest allow-list), domain, language and the SHA-256 of the bytes actually downloaded
(pinned by `python -m benchmark.fetch --pin`, which is what `FETCH.log` records).

Split integrity: the split is a pure function of the document id
(`benchmark/split.py`), so adding documents cannot move an existing one and no document
was re-identified to land in the held-out split.

## Targets (`STATS.md`, `stats.json`)

| Target | Required | Measured (heldout) | Verdict |
|---|---|---|---|
| held-out documents | >= 25 | 25 | PASS |
| held-out cases | >= 150 | 194 | PASS |
| unanswerable share | >= 10 % | 24.7 % | PASS |
| multi-section share | >= 15 % | 1.0 % | **SHORTFALL** |
| natural-language question style | — | 0 (keyword only) | **BLOCKED (no model)** |

## Why multi-section is 1.0 % (measured, not guessed)

`multi_section_root_cause.txt`: of the 24 usable held-out documents, **2** contain a
section with >= 2 clause children spanning >= 2 pages - that is the generator's
precondition. The generator caps 3 multi-section cases per document, so the achievable
ceiling is ~6 cases out of 194 regardless of the cap.

Two generator gaps were fixed on the way (both with tests in
`tests/test_multi_section_cases.py`), and neither was enough on its own:

1. the "parent spans >= 3 pages" rule excluded every short-section document; lowered to
   >= 2 pages;
2. children were found by heading **level** only, so the flat bookmark TOCs that most
   arXiv/PDF documents expose had no children at all; children are now also derived from
   numbered clause titles (`2.1` is a child of `2`).

The remaining gap is corpus *shape*: these documents have 1-3 page sections and short
flat heading lists. Meeting 15 % needs documents with long parent chapters (NIST/CFR
style manuals), i.e. a second curation batch targeted at that structure - the next
concrete action, listed in the sprint report rather than faked by loosening the
definition.

## Natural-language questions — BLOCKED

The mission requires questions written by a model *different from the router model*, with
the answer anchored by string-matching text in the PDF. That needs a paid model and none
is reachable (`docs/saas/BLOCKERS.md` B1). Everything in `stats.json` is therefore
`style=keyword`; the report shows keyword-style metrics only and labels them as such. The
per-style split is already carried through (`scripts/corpus_stats.py` reports
`style` per split), so the natural batch only needs the key.

## Ground-truth audit (10 % sample)

`python -m scripts.benchmark_audit --split all --sample 0.1 --out .../AUDIT.md`
re-checks, per sampled case: the anchor snippet really occurs on its expected page
(normalised whitespace/case), the expected pages are inside the document, and every
expected section id exists in the TOC with its page range containing the anchor page.
Results are in `AUDIT.md`; failed samples are listed there by id for the owner to
spot-check. The semantic half of "answerable from that section only" needs a model and is
reported as not checked.
