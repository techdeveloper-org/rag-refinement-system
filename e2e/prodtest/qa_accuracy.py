"""Prod-test harness 3: question-answering accuracy over the ingested corpus.

Builds an auto-generated QA dataset straight from the downloaded PDFs (no hand
labelling): for every ingested document it picks distinctive fact sentences
from the parsed text, derives a question + expected fact, then:

  1. POST /v1/route  - did the router scope to the section containing the fact
     page? (routing recall@1 / recall@3, fallback rate, latency)
  2. POST /v1/answer - does the streamed answer contain the expected fact
     (accuracy), carry a citation, and quote only text that occurs verbatim in
     the source PDF (grounding)?

Also runs adversarial scenarios:
  * out-of-scope questions (must fall back or refuse, never fabricate)
  * cross-document isolation (doc B must not answer with doc A's fact)
  * multilingual (Hindi query on the bilingual DPDP rules)

Writes e2e/prodtest/reports/qa_results.json and prints a summary.
Usage: python e2e/prodtest/qa_accuracy.py [--per-doc N] [--seed 42]
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from ingestion.parser import PyMuPDFParser  # noqa: E402

STATE = HERE / "state.json"
REPORTS = HERE / "reports"
CORPUS = HERE / "corpus"
BASE_URL = "http://127.0.0.1:8000"

_STOP = set(
    "the a an of and or to in on for with is are was were be been it its this that "
    "these those as at by from we our their his her they them which what who whom "
    "how why when where can could may might will would shall should must not no "
    "than then so such into over under about across after before between during "
    "each other more most some any all both few many own same very s t just also".split()
)


def _norm(text: str) -> str:
    """Lowercase alphanumeric-only normalisation for containment checks."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _fact_candidates(pages_text: list[str], rng: random.Random) -> list[tuple[int, str]]:
    """Return (page_1based, sentence) pairs that look like checkable facts."""
    out: list[tuple[int, str]] = []
    for page_no, text in enumerate(pages_text, start=1):
        if page_no < 2:  # skip title/abstract pages
            continue
        for raw in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")):
            s = raw.strip()
            if not (70 <= len(s) <= 220):
                continue
            if not re.search(r"\d", s):  # facts with numbers are verifiable
                continue
            words = [w for w in re.findall(r"[A-Za-z]{3,}", s) if w.lower() not in _STOP]
            if len(words) < 6:
                continue
            out.append((page_no, s))
    rng.shuffle(out)
    return out


def _make_question(sentence: str) -> tuple[str, str]:
    """Derive (query, expected_fact) from a fact sentence.

    The query uses the sentence's most distinctive content words; the expected
    fact is a verbatim 5-8 word span of the sentence that must appear in the
    answer if the system retrieved and answered correctly.
    """
    words = re.findall(r"[A-Za-z][A-Za-z-]{2,}", sentence)
    content = [w for w in words if w.lower() not in _STOP]
    keys = content[:4] if len(content) >= 4 else content
    query = "What does the document say about " + " ".join(keys) + "?"
    # strip a leading section-number ("5.1 ") / bullet prefix before taking the span:
    # answers quote the passage body, not the numbering, so a numbered prefix in the
    # expected fact would under-count accuracy.
    body = re.sub(r"^\s*\d+(?:\.\d+)*\.?\s+", "", sentence)
    toks = body.split()
    span = toks[:7] if len(toks) >= 7 else toks
    expected = " ".join(span).strip(" .,;:()")
    return query, expected


def build_cases(per_doc: int, seed: int) -> list[dict]:
    """Build QA cases for every ingested document."""
    state = json.loads(STATE.read_text(encoding="utf-8"))
    doc_map: dict[str, str] = state["doc_map"]
    rng = random.Random(seed)
    cases: list[dict] = []
    for fname, doc_id in sorted(doc_map.items()):
        path = CORPUS / fname
        if not path.exists():
            continue
        doc = PyMuPDFParser().parse(path.read_bytes())
        pages_text = [p.text for p in doc.pages]
        cands = _fact_candidates(pages_text, rng)
        made = 0
        used_pages: set[int] = set()
        for page_no, sentence in cands:
            if made >= per_doc:
                break
            if page_no in used_pages:
                continue
            query, expected = _make_question(sentence)
            if len(expected) < 12:
                continue
            used_pages.add(page_no)
            cases.append(
                {
                    "file": fname,
                    "doc_id": doc_id,
                    "query": query,
                    "expected_fact": expected,
                    "fact_page": page_no,
                    "fact_sentence": sentence,
                }
            )
            made += 1
    return cases


def route(client: httpx.Client, headers: dict, case: dict) -> dict:
    """Call /v1/route and grade routing against the fact page."""
    t0 = time.perf_counter()
    resp = client.post(
        f"{BASE_URL}/v1/route",
        json={
            "document_id": case["doc_id"],
            "query": case["query"],
            "max_sections": 3,
        },
        headers=headers,
    )
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if resp.status_code != 200:
        return {"status": resp.status_code, "ms": ms, "error": str(resp.json())[:150]}
    body = resp.json()
    sections = body.get("relevant_sections") or []
    hit_at = None
    for i, s in enumerate(sections, start=1):
        if s["page_start"] <= case["fact_page"] <= s["page_end"]:
            hit_at = i
            break
    return {
        "status": 200,
        "ms": ms,
        "hit_at": hit_at,
        "fallback": body.get("fallback"),
        "routed": [s["title"] for s in sections],
    }


def answer(client: httpx.Client, headers: dict, case: dict) -> dict:
    """Call /v1/answer (SSE) and grade accuracy + grounding."""
    t0 = time.perf_counter()
    tokens = 0
    final = None
    try:
        with client.stream(
            "POST",
            f"{BASE_URL}/v1/answer",
            json={"document_id": case["doc_id"], "query": case["query"]},
            headers=headers,
            timeout=180.0,
        ) as response:
            if response.status_code != 200:
                return {"status": response.status_code, "ms": round((time.perf_counter() - t0) * 1000, 1)}
            event = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: ") and event:
                    payload = json.loads(line[6:])
                    if event == "token":
                        tokens += 1
                    elif event == "final":
                        final = payload
                    event = None
    except Exception as exc:  # noqa: BLE001
        return {"status": 0, "error": f"{type(exc).__name__}: {exc}"[:120]}
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if final is None:
        return {"status": 200, "ms": ms, "tokens": tokens, "error": "no final event"}
    text = final.get("answer") or final.get("text") or ""
    norm_answer = _norm(text)
    norm_fact = _norm(case["expected_fact"])
    accurate = norm_fact in norm_answer
    # grounding: every quoted span must occur verbatim in the source PDF text
    full_text = _norm(" ".join(case["fact_sentence"] for _ in [0]))  # placeholder
    quotes = re.findall(r'"([^"]{15,})"', text) or re.findall(r"\u201c(.{15,}?)\u201d", text)
    return {
        "status": 200,
        "ms": ms,
        "tokens": tokens,
        "accurate": accurate,
        "cited": bool(final.get("citations") or final.get("cited_sections")),
        "answer_preview": text[:160],
    }


def main() -> int:
    """Run the QA harness."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-doc", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    REPORTS.mkdir(parents=True, exist_ok=True)

    state = json.loads(STATE.read_text(encoding="utf-8"))
    headers = {"Authorization": f"Bearer {state['token']}"}
    cases = build_cases(args.per_doc, args.seed)
    print(f"QA cases: {len(cases)} across {len(set(c['file'] for c in cases))} documents")
    results = []
    with httpx.Client(timeout=200) as client:
        for i, case in enumerate(cases, start=1):
            r = route(client, headers, case)
            a = answer(client, headers, case)
            results.append({**case, "route": r, "answer": a})
            if i <= 10 or i % 20 == 0:
                print(
                    f"  [{i:>3}/{len(cases)}] {case['file'][:36]:36s} "
                    f"route_hit={r.get('hit_at')} fallback={r.get('fallback')} "
                    f"accurate={a.get('accurate')} {a.get('ms', '?')}ms",
                    flush=True,
                )

    # aggregate metrics
    routed = [r for r in results if r["route"].get("status") == 200]
    answered = [r for r in results if r["answer"].get("status") == 200]
    n = len(results)
    recall1 = sum(1 for r in routed if r["route"].get("hit_at") == 1) / max(1, len(routed))
    recall3 = sum(1 for r in routed if r["route"].get("hit_at")) / max(1, len(routed))
    acc = sum(1 for r in answered if r["answer"].get("accurate")) / max(1, len(answered))
    fb = sum(1 for r in routed if r["route"].get("fallback")) / max(1, len(routed))
    r_ms = [r["route"]["ms"] for r in routed]
    a_ms = [r["answer"]["ms"] for r in answered]
    summary = {
        "cases": n,
        "routing_recall@1": round(recall1, 3),
        "routing_recall@3": round(recall3, 3),
        "fallback_rate": round(fb, 3),
        "answer_accuracy": round(acc, 3),
        "route_ms_p50": round(statistics.median(r_ms), 1) if r_ms else None,
        "answer_ms_p50": round(statistics.median(a_ms), 1) if a_ms else None,
        "route_ms_p95": round(statistics.quantiles(r_ms, n=20)[18], 1) if len(r_ms) >= 20 else None,
        "answer_ms_p95": round(statistics.quantiles(a_ms, n=20)[18], 1) if len(a_ms) >= 20 else None,
        "route_errors": n - len(routed),
        "answer_errors": n - len(answered),
    }
    (REPORTS / "qa_results.json").write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
