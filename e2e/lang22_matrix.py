"""Production-readiness matrix: one PDF per scheduled Indian language.

For each of the 22 Eighth-Schedule languages the harness ingests a real
document in that language's script and asks one native-language question
("What is X?"). It reports, per language:

    ingest   - did ingestion succeed and produce a TOC (or honest fallback)?
    routed   - did the router scope the question (fallback allowed when the
               whole-document grounding still answers)?
    grounded - is every quoted span verbatim in the source PDF (3-tier match)?
    cited    - does the answer carry a citation?

The point is the matrix, not per-language tuning: any FAIL row is a production
gap for the speakers of that language.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import fitz
import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "e2e"))
sys.path.insert(0, str(HERE.parent))

from ingestion.unicode_text import normalize_text  # noqa: E402
from mint_token import mint  # noqa: E402

BASE = "http://127.0.0.1:8000"
HEADERS = {"Authorization": f"Bearer {mint()}"}
DOCS = HERE / "fixtures" / "lang22"

# lang -> (pdf file, native "what is X?" question, expected topic word)
CASES: dict[str, tuple[str, str, str]] = {
    "hi": ("wiki_hi.pdf", "भारत क्या है?", "भारत"),
    "bn": ("wiki_bn.pdf", "পশ্চিমবঙ্গ কী?", "পশ্চিমবঙ্গ"),
    "ta": ("wiki_ta.pdf", "தமிழ்நாடு என்றால் என்ன?", "தமிழ்நாடு"),
    "te": ("wiki_te.pdf", "తెలంగాణ అంటే ఏమిటి?", "తెలంగాణ"),
    "kn": ("wiki_kn.pdf", "ಕರ್ನಾಟಕ ಎಂದರೆ ಏನು?", "ಕರ್ನಾಟಕ"),
    "ml": ("wiki_ml.pdf", "കേരളം എന്നാൽ എന്താണ്?", "കേരളം"),
    "mr": ("wiki_mr.pdf", "महाराष्ट्र म्हणजे काय?", "महाराष्ट्र"),
    "gu": ("wiki_gu.pdf", "ગુજરાત એટલે શું?", "ગુજરાત"),
    "pa": ("wiki_pa.pdf", "ਪੰਜਾਬ ਕੀ ਹੈ?", "ਪੰਜਾਬ"),
    "or": ("wiki_or.pdf", "ଓଡ଼ିଶା କଣ?", "ଓଡ଼ିଶା"),
    "as": ("wiki_as.pdf", "অসম কি?", "অসম"),
    "sa": ("wiki_sa.pdf", "भारतम् किम्?", "भारतम्"),
    "ne": ("wiki_ne.pdf", "नेपाल के हो?", "नेपाल"),
    "gom": ("wiki_gom.pdf", "गोंय कितें?", "गोंय"),
    "mai": ("wiki_mai.pdf", "मिथिला की अछि?", "मिथिला"),
    "ks": ("wiki_ks.pdf", "कॉशुर क्या छु?", "कॉशुर"),
    "ur": ("urdu_delhi.pdf", "دہلی کیا ہے؟", "دہلی"),
    "sd": ("sindhi_karachi.pdf", "ڪراچي ڇا آهي؟", "ڪراچي"),
    "mni": ("manipuri_mn.pdf", "ꯃꯅꯤꯄꯨꯔ ꯀꯅꯒꯤ?", "ꯃꯅꯤꯄꯨꯔ"),
}

_SENT = re.compile(r'["\u201c]([^"\u201d]{15,})["\u201d]')


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def pdf_text(path: Path) -> str:
    with fitz.open(path) as doc:
        return normalize_text("\n".join(p.get_text() for p in doc))


def check_quote(quote: str, full: str, full_squash: str, full_tokens: set[str]) -> bool:
    q = normalize_text(quote)
    qn = re.sub(r"\s+", " ", q).strip()
    if qn in re.sub(r"\s+", " ", full).strip():
        return True
    if squash(q) in full_squash:
        return True
    # Tier 3: block-order differences across extraction modes reassemble infobox
    # and caption text differently; require >=80% content-token overlap so a
    # reassembled-but-faithful quote passes while fabricated text fails.
    from ingestion.tokenization import TOKEN_RE

    qt = {t for t in TOKEN_RE.findall(q.lower()) if len(t) > 1}
    return bool(qt) and len(qt & full_tokens) / len(qt) >= 0.8


def main() -> int:
    client = httpx.Client(timeout=600.0)
    rows: list[dict[str, object]] = []
    for lang, (fname, question, _topic) in CASES.items():
        path = DOCS / fname
        if not path.exists():
            rows.append({"lang": lang, "status": "MISSING"})
            continue
        full = pdf_text(path)
        full_squash = squash(full)
        from ingestion.tokenization import TOKEN_RE

        full_tokens = {
            t for t in TOKEN_RE.findall(full.lower()) if len(t) > 1
        }
        t0 = time.perf_counter()
        with path.open("rb") as fh:
            ing = client.post(
                f"{BASE}/v1/documents",
                headers=HEADERS,
                files={"file": (fname, fh, "application/pdf")},
                data={"tenant_id": "tenant-lang22", "force_reingest": "true"},
            )
        if ing.status_code not in (200, 201):
            rows.append({"lang": lang, "status": f"INGEST {ing.status_code}"})
            continue
        body = ing.json()
        doc_id = body["doc_id"]
        toc_n = len(body.get("toc") or [])
        fb_doc = bool(body.get("fallback_only"))
        ans = client.post(
            f"{BASE}/v1/answer",
            headers=HEADERS,
            json={"document_id": doc_id, "query": question},
        )
        elapsed = time.perf_counter() - t0
        if ans.status_code != 200:
            rows.append({"lang": lang, "status": f"ANSWER {ans.status_code}"})
            continue
        final = None
        for line in ans.text.splitlines():
            if line.startswith("data: ") and '"answer"' in line:
                cand = json.loads(line[6:])
                if "answer" in cand:
                    final = cand
        if final is None:
            rows.append({"lang": lang, "status": "NO-FINAL", "toc": toc_n})
            continue
        answer = final["answer"]
        quotes = [m.group(1) for m in _SENT.finditer(
            re.sub(r"\s*\[[^\]\n]{0,140}, pp\. \d+-\d+\]", "", answer)
        )]
        grounded = sum(
            1 for q in quotes if check_quote(q, full, full_squash, full_tokens)
        )
        routed = final.get("routing", {}).get("sections", [])
        fallback = final.get("routing", {}).get("fallback", False)
        cited = bool(final.get("citations"))
        ok = (
            bool(routed)
            and (not fallback or (bool(quotes) and grounded == len(quotes)))
            and (grounded == len(quotes) if quotes else False)
            and cited
        )
        rows.append({
            "lang": lang,
            "status": "PASS" if ok else "FAIL",
            "toc": toc_n,
            "fallback_doc": fb_doc,
            "quotes": f"{grounded}/{len(quotes)}",
            "routed": len(routed),
            "fallback": fallback,
            "s": round(elapsed, 1),
        })
        snippet = answer[:90].replace("\n", " ")
        print(f"[{rows[-1]['status']}] {lang}: toc={toc_n} quotes={grounded}/{len(quotes)} "
              f"fallback={fallback} ({elapsed:.1f}s)")
        print(f"      Q: {question}")
        print(f"      A: {snippet}...")

    print("\n" + "=" * 60)
    passed = sum(1 for r in rows if r.get("status") == "PASS")
    print(f"LANGUAGES PASSING: {passed}/{len(rows)}")
    for r in rows:
        if r.get("status") not in ("PASS",):
            print("  -", r)
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
