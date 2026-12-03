# Full-Stack Completion Sprint — Orchestration Report

**Date:** 2026-12-03
**Library:** `C:\Users\techd\Documents\workspace-spring-tool-suite-4-4.27.0-new\claude-global-library`
**Mode:** Brownfield completion + live end-to-end verification
**Verdict:** **E2E PASS — 12/12 live checks** (`e2e/reports/e2e_report.{json,md}`)

---

## 1. Why this sprint existed

The repository had 339 passing unit tests but **no working product path against real
infrastructure**. Each of the following was a hard blocker, invisible to the unit
suite because every layer was faked in tests:

| # | Defect | Impact | Owner agent (library role) |
|---|--------|--------|----------------------------|
| D1 | `anthropic`, `psycopg`, `pymupdf`, `openai` were imported by the app but **not declared** in `pyproject.toml` | the Docker image built from the repo could not ingest or answer (`ModuleNotFoundError`) | `dependency-vulnerability-analyst`, `devops-engineer` |
| D2 | `DATABASE_URL=postgresql://...` (the documented value) resolved to **psycopg2**, which `create_async_engine` rejects | **every** endpoint returned 500 on a correctly configured stack | `database-engineer`, `python-backend-engineer` |
| D3 | `db.qdrant_bootstrap.get_client()` read `os.environ` only, while settings came from `.env` | ingestion failed with `QDRANT_URL is not set` on the documented `.env` setup | `python-backend-engineer` |
| D4 | Chunk ids are 64-char SHA-256 hex; Qdrant only accepts UUID/int point ids | **all** vector upserts returned HTTP 400 — the vector store had never received a point from a real server | `data-engineer`, `database-engineer` |
| D5 | **FR-006 was not implemented**: `QdrantVectorStore` had no search method and `/v1/answer` passed *only section titles* to the generator | answers were ungrounded — the product's core promise ("retrieve only from the routed sections") was missing | `context-faithfulness-engineer`, `ai-engineer` |
| D6 | BGE-M3 emits 1024-dim vectors into a 1536-dim collection | the documented multilingual fallback (NFR-012) could never serve a request | `ml-engineer` |
| D7 | No provider without credentials | nothing could be demonstrated end-to-end without paid API keys | `ai-engineer` |
| D8 | The test suite inherited a developer's populated `.env` | not hermetic; would point tests at live services | `qa-testing-agent` |
| D9 | Compose published Postgres on a fixed 5432 | clashes with a locally installed PostgreSQL (fails to bind/connect) | `devops-engineer` |

---

## 2. Work delivered, by agent role

### A1 — `python-backend-engineer` / `devops-engineer`: runtime completeness
* Declared `pymupdf`, `anthropic`, `openai`, `psycopg[binary]` in `pyproject.toml`.
* `SqlAlchemyDocumentStore.normalize_async_url()` coerces plain DSNs to
  `postgresql+asyncpg://` (and `sqlite+aiosqlite://`), so the documented
  `DATABASE_URL` works as-is (D2).
* Qdrant URL is now threaded from settings into every client, so a value living only
  in `.env` reaches ingestion and retrieval (D3).

### A2 — `data-engineer` / `database-engineer`: FR-006 targeted retrieval
* `_point_uuid()` maps canonical chunk ids to deterministic UUIDv5 point ids (D4),
  keeping idempotent upserts and the payload contract intact.
* Chunk **text** is stored in the Qdrant payload (additive contract change) so
  retrieval can ground generation without a second store lookup.
* New `Retriever` port + `QdrantChunkRetriever` implementing the OAQ-5 rule:
  filter is always `tenant_id = caller` **and** `section_id IN (routed)`; router
  fallback degrades to `doc_id IN (requested)`, never to the tenant corpus;
  no scope at all returns an empty list (IDOR guard).
* `NullRetriever` keeps the answer path alive when no vector store is configured
  (NFR-013 graceful degradation).
* `/v1/answer` now retrieves inside the routed scope, attaches evidence to each
  routed section, and emits the evidence on the `final` SSE event (`passages`).

### A3 — `ai-engineer` / `ml-engineer`: provider abstraction + offline providers
* `LLM_PROVIDER` and `EMBEDDING_PROVIDER` settings select hosted or local providers.
* `HeuristicRouterLLM` — deterministic IDF-weighted TOC scorer emitting the same
  strict JSON contract the hosted router must emit (validated by the existing
  schema parser and TOC-membership filter). Parses only the **final** user turn so
  the few-shot example TOC cannot leak into live routing.
* `ExtractiveGenerationLLM` — grounded, citation-carrying answers extracted
  verbatim from retrieved evidence; states plainly when no evidence exists instead
  of inventing prose.
* `HashingEmbedder` — deterministic 1536-dim lexical embedder (no key, no model
  download); `BGE-M3` output is now projected onto the collection width (D6).

### A4 — `e2e-testing-engineer` / `integration-testing-engineer`: live proof
* `e2e/make_corpus.py` — real 7-page handbook PDF with TOC, chapters, and
  distinctive ground-truth facts.
* `e2e/run_api.py`, `e2e/local_stack.py`, `e2e/mint_token.py` — deterministic
  stack lifecycle (Windows-safe), local zero-dependency mode, dev JWT minting.
* `e2e/run_e2e.py` — 12 asserted checks over real HTTP with real stores; writes
  `e2e/reports/e2e_report.json` + `.md`, exits non-zero on failure.
* Browser-level proof: the built SPA served by `vite preview` renders **real data
  from the live API** (`e2e/reports/ui-library-with-document.png`,
  `e2e/reports/ui-dom-auth.html`), and CORS preflight from the SPA origin succeeds.

### A5 — `qa-testing-agent` / `devops-engineer`: hermeticity + operability
* Tests no longer inherit a populated `.env` (`RAG_SETTINGS_ENV_FILE`).
* `docker-compose.yml`: `POSTGRES_PORT` override, provider switches passed through.
* Zero-dependency runtime mode: SQLite structure store + **embedded** Qdrant
  (`QDRANT_LOCAL_PATH`), with SQLite DDL shims in `db/models.py`, a single shared
  embedded client per storage folder, and readiness probes that understand both
  (SQLite query + in-process collection listing).
* 42 new unit tests covering every new module and every defect above.

---

## 3. Live evidence (this run)

```
=== E2E PASS: 12/12 checks ===
[PASS] liveness                        GET /health -> 200
[PASS] readiness (authenticated)        postgres up, qdrant up
[PASS] ingest PDF                       POST /v1/documents -> 201 (parse→TOC→chunk→embed→index)
[PASS] TOC extracted with page ranges   7 sections
[PASS] document + TOC readable          structure store persisted the hierarchy
[PASS] routing hits ground-truth        4/4 queries → correct section
[PASS] answers grounded in retrieved text 4/4 answers contained the ground-truth fact + matching citation
[PASS] SSE token streaming              119 token frames + final event
[PASS] tenant isolation (read)          tenant B -> 404
[PASS] tenant isolation (answer)        tenant B -> 404
[PASS] re-upload idempotent             200, doc_id unchanged, deduplicated=true
[PASS] unauthenticated rejected         401
```

Sample grounded answer (verbatim from the routed section only):

> Based on the routed sections, the document states: *"The standard mileage
> reimbursement rate is 0.42 USD per kilometre for approved business travel."*
> [2. Expense Reimbursement Policy, pp. 3-3]

Quality gates at the end of the sprint:

| Gate | Result |
|------|--------|
| Python unit/integration tests | **380 passed**, 1 skipped |
| Coverage (backend+ingestion+router+db) | 89% statements |
| Ruff | **All checks passed** |
| Frontend unit tests | **64 passed** |
| Frontend production build | success (`tsc -b && vite build`) |
| Live end-to-end (12 checks) | **PASS** |
| mypy | *not verified locally* — mypy 1.13 crashes serialising numpy 2.x stubs (`unresolved placeholder type`); CI runs on Python 3.11 without numpy installed. The two genuine type errors it surfaced were fixed. |

---

## 4. Reproduce

```bash
# Zero-dependency (no Docker, no API keys)
python e2e/local_stack.py start
python e2e/run_e2e.py
python e2e/local_stack.py stop

# Docker compose (Postgres + Qdrant + API)
docker compose up -d --build
python e2e/run_e2e.py

# Unit gates
python -m pytest -q
python -m ruff check backend ingestion router db tests e2e
cd frontend && npm test && npm run build
```

---

## 5. Deliberately out of scope (honest gaps)

| Requirement | Status |
|-------------|--------|
| FR-013 hybrid search (BM25 + vector fusion) | Not implemented; offline mode is lexical-only by design. Hosted mode can enable hybrid by keeping the dense path and adding a sparse collection (next sprint). |
| FR-016 Cohere Rerank-3 | Still explicitly unsupported: `/v1/route` returns a documented 422 `FEATURE_UNAVAILABLE` rather than silently ignoring the flag. |
| FR-015 query rewriting | Not implemented. |
| FR-017 OCR fallback (Azure Document Intelligence) | Not implemented; `ocr` flag is contract-parity only. |
| Live cloud deployment | Not performed (needs operator credentials). |

---

## Round 2 — Retrieval Quality & Real-World Structure (2026-12-03)

Round 1 proved the stack runs. Round 2 measured the product claim on real documents
and fixed what the measurement exposed. Nothing here is asserted: every number comes
from `e2e/run_eval.py` against the live API in zero-dependency mode.

### Baseline vs. after (same 3 papers, 14 verified questions)

| Metric | Baseline | After | Gate |
|--------|---------:|------:|------|
| Routing recall@1 | 0.643 | 0.714 | ≥ 0.60 |
| Routing recall@3 | 0.786 | **1.000** | ≥ 0.85 |
| nDCG@3 | 0.852 | 0.919 | ≥ 0.80 |
| Retrieval recall@k | 0.714 | **1.000** | ≥ 0.80 |
| Fact in answer | 0.786 | 0.857 | ≥ 0.80 |
| Verbatim grounding | 1.000 | 1.000 | = 1.0 |
| Median token savings | 86.2% | 81.5% | ≥ 40% |
| Warm route p95 | 54 ms | 61 ms | ≤ 300 ms |
| **Gate verdict** | **6/9 FAIL** | **9/9 PASS** | |

### Defects found and fixed

| # | Defect | Why it mattered | Fix |
|---|--------|-----------------|-----|
| R1 | Same-start-page sections were **dropped** (`_select_survivors`) | A 29-entry outline collapsed to 12 sections on a two-column paper; 17 sections of routing granularity were lost | Keep same-start siblings; page ranges may overlap (`page_start == page_end`) |
| R2 | Section text = whole pages, so siblings on a page shared identical text | Duplicated chunks and summaries describing the wrong section ("2.1 Models" summarised the tail of "2 Models") | `section_page_texts()` slices each section from its own heading offset (shared by chunker and routing summaries) |
| R3 | Heuristic headings sorted by (page, level, title) | "3.2 Results" sorted before "3.1 Experimental Setup" on a two-column page, inverting page ranges | Read in column order (left before right) using block x0/width |
| R4 | Top-60% band + rejecting `?`/`:` endings | Deleted real headings in the lower half of a page and every question-form heading | Footer band (92%) + allow question/clause headings |
| R5 | Section numbers glued to titles (`3.1Experimental Setup`) | Unreadable citations, summary anchoring failed, expected-section matching failed | `normalize_heading_title()` inserts the missing space (never splitting `Abstract`) |
| R6 | Page 1 excluded when no bookmark anchors it | Front matter was never chunked, so it could never be retrieved | Extend the first section back to page 1 |
| R7 | Scenario B returned nothing for statutes/gazettes | DPDP Act 2023 → **0 sections** → full-document fallback (the product's core thesis failing on its target document class) | Marginal-note detection (`Short title and commencement.`), `CHAPTER` markers, drop-cap merge (`M INISTRY` → `MINISTRY`), and a numbered-clause detector. DPDP Act: **0 → 55 sections** |
| R8 | Tokenizer was ASCII-only (`[a-z0-9]`) | A Hindi query produced **zero** tokens: no lexical evidence, router fallback, empty section keywords (NFR-012 said multilingual) | Unicode token pattern that keeps Indic combining marks (`ingestion/tokenization.py`) |
| R9 | Conservative suffix stemming | `retrieve`/`retriever`/`retrieval` were three unrelated terms; `discussion` ≠ `discussed` | Full Porter (1980) stemmer, 85/85 on the reference vector set |
| R10 | Lexical (BM25) retrieval ignored the routed section scope | Out-of-scope chunks consumed the `top_k` budget, then were dropped when passages were joined back — so `rerank:true` returned *no* evidence at all | `_lexical_hits(..., section_ids=...)` filters to the same scope the dense half uses |
| R11 | A routed parent heading retrieved only the parent's own page | Questions about "2 Methods" were answered from its one introductory paragraph | `_subtree_scope()` widens retrieval to the routed section's subsections (routing response unchanged) |
| R12 | Front/back matter dominated the offline router | "Abstract"/"1 Introduction"/appendix sections cleared the 0.7 gate and pushed the results section out of scope | Title-hit bucket + damped confidence for generic and appendix sections |
| R13 | Evidence and answer sentences were all taken from one section | A correctly routed question still missed the fact because the second-best section never contributed | Round-robin diversification at retrieval (`_diversify_by_section`) and in answer sentence selection |

### Real-world documents tested (not in the benchmark)

| Document | Pages | Sections before | Sections after |
|----------|------:|----------------:|---------------:|
| Digital Personal Data Protection Act 2023 (gazette) | 21 | 0 (Scenario C) | 55 (Scenario B) |
| DPDP Rules 2025 (bilingual gazette) | 41 | 13 (junk schedules) | 13 + Hindi text now tokenisable |

End-to-end on the Act: upload → 55 sections → English compliance questions route to the
right chapter/section and answers are verbatim-grounded (`e2e/run_real_docs.py`
reproduces the structural half offline).

Known limitation found by the same test: the Hindi half of the DPDP Rules gazette uses
a legacy font whose ToUnicode map is wrong (`न` extracts as `ि`), so the text layer is
corrupted before we ever see it. OCR (`ingestion/ocr.py`) is the correct route for
those documents.

### Verification

- `pytest`: **405 passed, 1 skipped** (25 new regression tests for R1–R13).
- `ruff check backend ingestion retrieval router tests`: clean.
- `e2e/run_e2e.py`: **12/12** live checks.
- `e2e/run_eval.py`: **9/9** quality gates.
- `e2e/run_real_docs.py`: all structural checks pass.

`mypy` still fails in this environment on numpy's PEP 695 stubs (`numpy/__init__.pyi`),
reproducible on untouched files (`ingestion/parser.py`) — an environment/toolchain
issue, not a code issue.
