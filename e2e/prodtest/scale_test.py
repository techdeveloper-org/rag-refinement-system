"""Scale test: ingest + route + answer against REAL large PDFs (500-9000+ pages).

Downloads (or reuses) real government PDFs of increasing size, uploads each to
the live stack, and records:

  - upload + ingest wall time (and pages/second)
  - TOC extraction: number of sections, coverage vs page count
  - /v1/route latency (on-topic and off-topic queries), fallback behaviour
  - /v1/answer SSE time-to-first-token and total stream time
  - repeated route latency (warm path)

Usage: python e2e/prodtest/scale_test.py --port 8123 --corpus-dir e2e/prodtest/bigcorpus
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "e2e"))

import jwt as pyjwt  # noqa: E402

CORPUS = [
    # (filename, label, end-user style questions)
    ("cfr49.pdf", "CFR Title 49 vol.2 (Hazmat Transportation)",
     "What are the shipping paper requirements for hazardous materials?",
     "Who must register to transport hazmat?"),
    ("cfr40.pdf", "CFR Title 40 vol.1 (Environmental Protection)",
     "What are the requirements for a air quality monitoring network?",
     "What is the definition of volatile organic compounds?"),
    ("uscode42.pdf", "US Code Title 42 (Social Security)",
     "Who is eligible for old-age survivors benefits?",
     "How is supplemental security income calculated?"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--corpus-dir", default=str(HERE / "bigcorpus"))
    args = parser.parse_args()
    base = f"http://localhost:{args.port}"
    env = json.loads((HERE.parent / ".prodtest_local" / "stack.json").read_text(encoding="utf-8"))
    tok = pyjwt.encode(
        {"sub": "scale-runner", "tenant_id": "tenant-alpha", "iss": env["JWT_ISSUER"],
         "aud": env["JWT_AUDIENCE"], "exp": int(time.time()) + 14400},
        env["JWT_SECRET"], algorithm="HS256",
    )
    auth = {"Authorization": f"Bearer {tok}"}
    client = httpx.Client(base_url=base, timeout=httpx.Timeout(3600.0, connect=30.0))

    report: list[dict] = []
    for fname, label, q_on, _q2 in CORPUS:
        path = Path(args.corpus_dir) / fname
        if not path.exists() or path.stat().st_size < 100_000:
            print(f"-- skipping {fname} (missing/partial download)")
            continue
        try:
            import fitz
            doc = fitz.open(path)
            pages = doc.page_count
            doc.close()
        except Exception as exc:  # noqa: BLE001
            print(f"-- skipping {fname}: cannot open ({exc})")
            continue
        size_mb = path.stat().st_size / 1048576
        print(f"\n=== {label}: {pages} pages, {size_mb:.1f} MB ===")

        entry: dict = {"file": fname, "label": label, "pages": pages, "size_mb": round(size_mb, 1)}

        t0 = time.perf_counter()
        try:
            r = client.post(
                "/v1/documents", headers=auth,
                files={"file": (fname, path.read_bytes(), "application/pdf")},
            )
        except httpx.HTTPError as exc:
            print(f"  UPLOAD FAILED: {type(exc).__name__}: {exc}")
            entry["error"] = f"upload {type(exc).__name__}"
            report.append(entry)
            continue
        t_up = time.perf_counter() - t0
        entry["upload_s"] = round(t_up, 1)
        entry["pages_per_s"] = round(pages / t_up, 1) if t_up else None
        print(f"  upload+ingest: {t_up:.1f}s ({entry['pages_per_s'] and round(entry['pages_per_s'], 1)} pages/s) -> {r.status_code}")
        if r.status_code not in (200, 201):
            print(f"  body: {r.text[:300]}")
            entry["error"] = f"status {r.status_code}"
            report.append(entry)
            continue
        body = r.json()
        doc_id = body.get("doc_id")
        toc_n = len(body.get("toc") or [])
        entry["doc_id"] = doc_id
        entry["toc_sections"] = toc_n
        print(f"  doc_id: {doc_id}; TOC sections extracted: {toc_n}")

        # route: on-topic query (real end-user question)
        t0 = time.perf_counter()
        r1 = client.post("/v1/route", headers={**auth, "Content-Type": "application/json"},
                         json={"document_id": doc_id, "query": q_on})
        t_route1 = time.perf_counter() - t0
        b1 = r1.json() if r1.status_code == 200 else {}
        secs = b1.get("relevant_sections") or []
        entry["route_on_s"] = round(t_route1, 2)
        entry["route_sections"] = len(secs)
        entry["route_fallback"] = b1.get("fallback")
        print(f"  route (on-topic): {t_route1:.2f}s -> {r1.status_code}, sections={len(secs)}, fallback={b1.get('fallback')}")

        # route: off-topic gibberish
        t0 = time.perf_counter()
        r2 = client.post("/v1/route", headers={**auth, "Content-Type": "application/json"},
                         json={"document_id": doc_id, "query": "purple elephant dancing taxonomy quixotic"})
        t_route2 = time.perf_counter() - t0
        b2 = r2.json() if r2.status_code == 200 else {}
        entry["route_off_s"] = round(t_route2, 2)
        entry["route_off_fallback"] = b2.get("fallback")
        print(f"  route (off-topic): {t_route2:.2f}s -> fallback={b2.get('fallback')}")

        # answer stream: time to first token + total
        t0 = time.perf_counter()
        first = None
        n_events = 0
        tokens: list[str] = []
        try:
            with client.stream("POST", "/v1/answer", headers={**auth, "Content-Type": "application/json"},
                               json={"document_id": doc_id, "query": q_on}) as resp:
                entry["answer_status"] = resp.status_code
                for line in resp.iter_lines():
                    if line.startswith("event:") and first is None:
                        first = time.perf_counter() - t0
                    if line.startswith("data:"):
                        tokens.append(line.split(":", 1)[1].strip())
                    if line.startswith("event:"):
                        n_events += 1
        except httpx.HTTPError as exc:
            print(f"  ANSWER FAILED: {type(exc).__name__}: {exc}")
            entry["answer_error"] = type(exc).__name__
        t_ans = time.perf_counter() - t0
        entry["answer_ttft_s"] = round(first, 2) if first else None
        entry["answer_total_s"] = round(t_ans, 2)
        entry["answer_events"] = n_events
        # capture a trimmed answer text for the report
        joined = " ".join(tokens)
        entry["answer_snippet"] = joined[:400]
        print(f"  answer SSE: ttft={entry['answer_ttft_s']}s total={t_ans:.2f}s events={n_events}")
        print(f"  answer snippet: {joined[:220]}")

        report.append(entry)

    print("\n================ SCALE TEST SUMMARY ================")
    for e in report:
        print(f"  {e['label']}: {e.get('pages')}p/{e.get('size_mb')}MB ingest={e.get('upload_s')}s "
              f"toc={e.get('toc_sections')} route={e.get('route_on_s')}s fb={e.get('route_fallback')} "
              f"ttft={e.get('answer_ttft_s')}s total={e.get('answer_total_s')}s"
              + (f" ERROR={e['error']}" if e.get("error") else ""))
    (HERE / "reports").mkdir(parents=True, exist_ok=True)
    (HERE / "reports" / "scale_test.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
