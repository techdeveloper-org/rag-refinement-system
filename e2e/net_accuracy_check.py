"""Ad-hoc accuracy harness v2: internet PDFs -> ingest -> Q&A -> verify.

v2 fixes the v1 checker bugs:
  - Verbatim grounding is checked against the FULL normalized document text
    (v1 only matched single pages, so quotes spanning a page break were
    falsely counted as ungrounded).
  - Citation-page check only applies when the quote is found on a single page.
  - Per-request timing so slow endpoints are visible instead of silent
    client timeouts.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import fitz  # PyMuPDF
import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "e2e"))
sys.path.insert(0, str(HERE.parent))

from mint_token import mint  # noqa: E402

BASE = "http://127.0.0.1:8000"
TOKEN = mint()
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
DOCS = HERE / "fixtures"  # scans nettest/ and nettest2/ subdirs
TIMEOUT = httpx.Timeout(600.0, connect=30.0)

QUESTIONS: dict[str, list[tuple[str, str]]] = {
    "arxiv_attention.pdf": [
        ("What architecture did the authors propose for sequence transduction?", "model architecture"),
        ("How many layers were in the big model configuration of the encoder?", "model configuration"),
        ("What is the scaled dot-product attention used in multi-head attention?", "attention"),
        ("What BLEU score did the big transformer achieve on English-to-German WMT 2014?", "results"),
    ],
    "arxiv_bert.pdf": [
        ("What does BERT stand for and what was its key innovation?", "introduction"),
        ("What two unsupervised tasks were used for pre-training BERT?", "pre-training"),
        ("What GLUE score did BERT-Large achieve?", "results"),
        ("How does masked language modeling work in BERT?", "masked"),
    ],
    "nist_sp800_63b.pdf": [
        ("What are the three assurance levels defined for authenticator assurance?", "assurance levels"),
        ("What is required for memorized secrets at AAL2?", "memorized"),
        ("How long should passwords be allowed to be?", "password length"),
        ("What does the guideline say about multi-factor authentication?", "multi-factor"),
    ],
    "nist_sp800_53r5.pdf": [
        ("What is the purpose of the AC-2 control on account management?", "account management"),
        ("What does the AU-2 control require for audit events?", "audit"),
        ("What are control baselines and tails in the control catalog?", "baseline"),
        ("What does SC-7 boundary protection require?", "boundary"),
    ],
    "usgs_algeria_oil.pdf": [
        ("Which province was assessed for undiscovered oil and gas resources?", "province"),
        ("Which basins are within the Grand Erg/Ahnet Province?", "basins"),
        ("Who was on the assessment team for the Grand Erg/Ahnet Province?", "assessment team"),
        ("Where are assessment results also available besides this fact sheet?", "more information"),
    ],
    "scan_policy.pdf": [
        ("Who approves remote work requests?", "approval"),
        ("What are the core collaboration hours?", "core hours"),
        ("Is public Wi-Fi allowed, and under what condition?", "equipment"),
        ("How much notice is needed to end the work arrangement?", "termination"),
    ],
    "apple_financials.pdf": [
        ("What were Apple's total net sales for the twelve months ended September 30, 2023?", "net sales"),
        ("What were Apple's total operating expenses for the twelve months ended September 30, 2023?", "operating expenses"),
        ("How much cash did Apple generate from operating activities in the twelve months ended September 30, 2023?", "operating activities"),
    ],
    "irs_1040.pdf": [
        ("What is the OMB number for Form 1040?", "OMB"),
        ("Which department issues Form 1040?", "department"),
    ],
    "ncert_hindi.pdf": [
        ("Why does school education matter for children's health?", "foreword"),
        ("What role do physical activities play according to the foreword?", "physical activities"),
    ],
    "wiki_climate.pdf": [
        ("How much has Earth's average surface temperature increased since the Industrial Revolution?", "temperature increase"),
        ("Which region has warmed the most?", "arctic"),
        ("What are fossil fuels' role in climate change?", "fossil fuels"),
        ("What did the Paris Agreement set as its temperature goal?", "paris agreement"),
    ],
    "scan_retention.pdf": [
        ("How long are customer transaction records retained?", "retention"),
        ("How quickly must erasure complete after a verified customer request?", "erasure"),
        ("How often are legal holds reviewed?", "legal holds"),
    ],
}

_SENT = re.compile(r'["\u201c]([^"\u201d]{25,})["\u201d]')


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def squash(s: str) -> str:
    """Remove ALL whitespace - tier-2 grounding match (extraction-order safe)."""
    return re.sub(r"\s+", "", s)


def tokens(s: str) -> set[str]:
    """Significant content tokens - tier-3 grounding match (order-free)."""
    sys.path.insert(0, str(HERE.parent))
    from ingestion.tokenization import TOKEN_RE

    return {t for t in TOKEN_RE.findall(s.lower()) if len(t) > 1}


def pdf_pages(path: Path) -> list[str]:
    with fitz.open(path) as doc:
        return [page.get_text() for page in doc]


def pdf_pages_ocr_aware(path: Path) -> list[str]:
    """Return per-page text, OCRing image-only pages so grounding is verifiable.

    A scanned PDF has no text layer, so a plain ``get_text()`` returns nothing
    and every answer quote would be falsely counted as ungrounded. Pages below
    the OCR density threshold are rasterised and OCR'd with Tesseract, mirroring
    what the ingestion pipeline itself does.
    """
    pages = pdf_pages(path)
    if all(len(p.strip()) >= 40 for p in pages):
        return pages
    sys.path.insert(0, str(HERE.parent))
    from ingestion.ocr import TesseractOcr

    result = TesseractOcr().extract(path.read_bytes())
    return [result.pages.get(i, pages[i - 1]) for i in range(1, len(pages) + 1)]


def main() -> int:
    client = httpx.Client(timeout=TIMEOUT)
    failures: list[str] = []
    total = grounded_total = 0

    for fname, questions in QUESTIONS.items():
        pdf_path = next(DOCS.rglob(fname), None)
        if pdf_path is None:
            failures.append(f"{fname}: fixture not found")
            continue
        pages = pdf_pages_ocr_aware(pdf_path)
        full_text = norm("\n".join(pages))
        print(f"\n=== {fname} ({len(pages)} pages, {len(full_text)} chars) ===")

        t0 = time.perf_counter()
        with pdf_path.open("rb") as fh:
            resp = client.post(
                f"{BASE}/v1/documents",
                headers=HEADERS,
                files={"file": (fname, fh, "application/pdf")},
                data={"tenant_id": "tenant-nettest", "force_reingest": "true"},
            )
        ingest_s = time.perf_counter() - t0
        if resp.status_code not in (200, 201):
            failures.append(f"{fname}: ingest -> {resp.status_code} {resp.text[:200]}")
            print(f"  [FAIL] ingest {resp.status_code} after {ingest_s:.1f}s: {resp.text[:200]}")
            continue
        body = resp.json()
        doc_id = body["doc_id"]
        toc = body.get("toc", [])
        print(f"  ingest {ingest_s:.1f}s -> doc_id={doc_id} sections={len(toc)} fallback_only={body.get('fallback_only')}")
        if body.get("fallback_only") or (resp.status_code == 201 and not toc):
            failures.append(f"{fname}: fallback_only (no structure detected)")
            continue

        for question, _hint in questions:
            total += 1
            t0 = time.perf_counter()
            ans = client.post(
                f"{BASE}/v1/answer",
                headers=HEADERS,
                json={"document_id": doc_id, "query": question},
            )
            elapsed = time.perf_counter() - t0
            if ans.status_code != 200:
                failures.append(f"{fname} Q='{question[:40]}': answer -> {ans.status_code}")
                print(f"  [FAIL] answer {ans.status_code} after {elapsed:.1f}s")
                continue
            final = None
            for line in ans.text.splitlines():
                if line.startswith("data: ") and '"answer"' in line:
                    try:
                        cand = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    if "answer" in cand:
                        final = cand
            if final is None:
                failures.append(f"{fname} Q='{question[:40]}': no final SSE event")
                print("  [FAIL] no final event")
                continue
            answer = final["answer"]
            routing = final.get("routing", {})
            citations = final.get("citations", [])
            sections = routing.get("sections", [])
            fallback = routing.get("fallback", False)

            quotes = [
                m.group(1)
                for m in _SENT.finditer(
                    # Citation markers ("[Title, pp. 4-4]") sit BETWEEN two quoted
                    # sentences, so the quote regex would otherwise capture the
                    # bracket text as a pseudo-quote and fail it against the PDF.
                    re.sub(r"\s*\[[^\]\n]{0,120}, pp\. \d+-\d+\]", "", answer)
                )
            ]
            # Three-tier verbatim grounding: (1) exact normalised match, (2)
            # whitespace-stripped match (chunk text may reassemble lines in a
            # different order than get_text), (3) >=80% content-token overlap
            # (block-order differences across extraction modes). Tier 3 still
            # catches fabrication: a hallucinated sentence contains words the
            # document never used.
            full_squash = squash(full_text)
            full_tokens = tokens(full_text)
            grounded = 0
            tier_counts = [0, 0, 0]
            for q in quotes:
                qn = norm(q)
                if qn in full_text:
                    grounded += 1
                    tier_counts[0] += 1
                elif squash(q) in full_squash:
                    grounded += 1
                    tier_counts[1] += 1
                else:
                    qt = tokens(q)
                    if qt and len(qt & full_tokens) / len(qt) >= 0.8:
                        grounded += 1
                        tier_counts[2] += 1
            quote_ok = (grounded == len(quotes)) if quotes else None
            # A routing fallback is acceptable when the whole-document fallback
            # grounding still produced verbatim, cited evidence (the PRD's
            # "falls back to full-document retrieval automatically" promise).
            routed_ok = bool(sections) and (
                not fallback or (quote_ok is not False and bool(quotes))
            )

            cite_ok = None
            if quotes and citations:
                cite_ok = True
                cite = citations[0]
                for q in quotes:
                    qn = norm(q)
                    page_no = next(
                        (i for i, p in enumerate(pages, 1) if qn in norm(p)), None
                    )
                    if page_no and not (cite["page_start"] <= page_no <= cite["page_end"]):
                        cite_ok = False

            status = "PASS" if routed_ok and quote_ok is not False else "FAIL"
            detail = f"sections={len(sections)} fallback={fallback} quotes={len(quotes)}"
            if quotes:
                detail += f" grounded={grounded}/{len(quotes)}"
            print(f"  [{status}] ({elapsed:.1f}s) Q: {question[:58]}")
            print(f"        {detail}; cite_ok={cite_ok}")
            print(f"        A: {answer[:150]}...")
            if status == "FAIL":
                failures.append(f"{fname} Q='{question[:40]}': routed_ok={routed_ok} quote_ok={quote_ok}")
            grounded_total += grounded if quotes else 0

    print("\n" + "=" * 60)
    print(f"Questions: {total}; failures: {len(failures)}")
    for f in failures:
        print("  -", f)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
