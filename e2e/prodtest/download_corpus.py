"""Prod-test corpus downloader: large, diverse PDF set from the internet.

Categories covered (production-like diversity):
  A. arXiv academic papers  - bookmarked TOCs (Scenario A)
  B. Government / regulatory gazettes - no bookmarks, heuristic headers (Scenario B)
  C. Long technical reports (NIST/WHO/NASA style) - mixed structure
  D. RFCs - plain two-column-ish text, weak structure
  E. Books / long documents - many pages

Every download is verified (magic bytes + size floor) and retried.
Usage:
    python e2e/prodtest/download_corpus.py            # fetch missing
    python e2e/prodtest/download_corpus.py --force    # refetch all
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "corpus"

# name -> (url, min_bytes_floor)
CORPUS: dict[str, tuple[str, int]] = {
    # --- A. arXiv papers (bookmarked) ---
    "arxiv_1706.03762_attention.pdf": ("https://arxiv.org/pdf/1706.03762", 200_000),
    "arxiv_2005.11401_rag.pdf": ("https://arxiv.org/pdf/2005.11401", 200_000),
    "arxiv_2307.03172_lora.pdf": ("https://arxiv.org/pdf/2307.03172", 200_000),
    "arxiv_1810.04805_bert.pdf": ("https://arxiv.org/pdf/1810.04805", 200_000),
    "arxiv_2006.11239_ddpm.pdf": ("https://arxiv.org/pdf/2006.11239", 300_000),
    "arxiv_1910.01108_longformer.pdf": ("https://arxiv.org/pdf/1910.01108", 300_000),
    "arxiv_2204.02311_minilm.pdf": ("https://arxiv.org/pdf/2204.02311", 200_000),
    "arxiv_2312.10766_videopoet.pdf": ("https://arxiv.org/pdf/2312.10766", 300_000),
    "arxiv_2401.04088_mixtral.pdf": ("https://arxiv.org/pdf/2401.04088", 300_000),
    "arxiv_2407.07722_llama3.pdf": ("https://arxiv.org/pdf/2407.07722", 300_000),
    "arxiv_2010.11929_vit.pdf": ("https://arxiv.org/pdf/2010.11929", 200_000),
    "arxiv_1904.02204_electra.pdf": ("https://arxiv.org/pdf/1904.02204", 250_000),
    "arxiv_2305.10601_treeofthoughts.pdf": ("https://arxiv.org/pdf/2305.10601", 200_000),
    "arxiv_2402.06196_deepseekmath.pdf": ("https://arxiv.org/pdf/2402.06196", 300_000),
    "arxiv_2201.11903_chainofthought.pdf": ("https://arxiv.org/pdf/2201.11903", 150_000),
    "arxiv_2302.13971_llama.pdf": ("https://arxiv.org/pdf/2302.13971", 300_000),
    "arxiv_2205.11916_flan.pdf": ("https://arxiv.org/pdf/2205.11916", 400_000),
    "arxiv_1812.03378_bart.pdf": ("https://arxiv.org/pdf/1812.03378", 200_000),
    "arxiv_1911.02150_vitalik_evm.pdf": ("https://arxiv.org/pdf/1911.02150", 200_000),
    "arxiv_2106.09685_clip.pdf": ("https://arxiv.org/pdf/2106.09685", 400_000),
    "arxiv_2304.07187_gpt4tech.pdf": ("https://arxiv.org/pdf/2304.07187", 300_000),
    # --- B. Government / regulatory (no bookmarks) ---
    "gov_dpdp_act_2023.pdf": (
        "https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf",
        300_000,
    ),
    "gov_nist_sp800_53.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-53r5.pdf",
        1_000_000,
    ),
    "gov_nist_ai_rmf.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf",
        500_000,
    ),
    "gov_uscode_title17_sample.pdf": (
        "https://www.uspto.gov/sites/default/files/web/offices/pac/mpep/consolidated_rules.pdf",
        500_000,
    ),
    "gov_who_sdg_report.pdf": (
        "https://cdn.who.int/media/docs/default-source/world-health-data-platform/whdh/world-health-statistics-2023-monitoring-health-for-the-sdgs.pdf",
        1_000_000,
    ),
    "gov_rbi_prudential.pdf": (
        "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT168MS13FL64E5F7E96E40EA59D80FC65A9F9.PDF",
        200_000,
    ),
    "gov_india_gst_guide.pdf": (
        "https://cbic-gst.gov.in/pdf/faq-gst.pdf",
        500_000,
    ),
    "gov_faa_pilot_handbook.pdf": (
        "https://www.faa.gov/sites/faa.gov/files/16_phak_ch1.pdf",
        500_000,
    ),
    "gov_epa_air_quality.pdf": (
        "https://www.epa.gov/sites/default/files/2021-03/documents/fast_facts_guide_to_air_pollution_and_health.pdf",
        100_000,
    ),
    "gov_us_census_guide.pdf": (
        "https://www2.census.gov/programs-surveys/popest/technical-documentation/methodology/2023-state-methodology.pdf",
        300_000,
    ),
    # --- C. Long technical / reference docs ---
    "book_postgresql_16_manual.pdf": (
        "https://www.postgresql.org/files/documentation/pdf/16/postgresql-16-A4.pdf",
        5_000_000,
    ),
    "report_bis_qt1603.pdf": (
        "https://www.bis.org/publ/qtrpdf/r_qt1603.pdf",
        500_000,
    ),
    "report_nist_sp800_57.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-57pt1r5.pdf",
        500_000,
    ),
    "report_nist_csf.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.04162018.pdf",
        300_000,
    ),
    "report_nist_fips140.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.140-3.pdf",
        200_000,
    ),
    "report_nist_sp800_63b.pdf": (
        "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-63b.pdf",
        400_000,
    ),
}

HEADERS = {"User-Agent": "Mozilla/5.0 (prodtest-corpus-fetcher)"}


def fetch(name: str, url: str, floor: int, force: bool) -> tuple[str, str]:
    """Download one PDF with retries; return (name, status)."""
    dest = OUT / name
    if dest.exists() and not force and dest.stat().st_size >= floor:
        return name, "cached"
    last_err = "unknown"
    for _attempt in range(3):
        try:
            # S310: URLs come from the hardcoded CORPUS table, not user input.
            req = urllib.request.Request(url, headers=HEADERS)  # noqa: S310
            with urllib.request.urlopen(req, timeout=90) as resp:  # noqa: S310
                data = resp.read()
            if not data.startswith(b"%PDF"):
                return name, f"REJECT not-pdf ({len(data)} bytes)"
            if len(data) < floor:
                return name, f"REJECT too-small ({len(data)} < {floor})"
            dest.write_bytes(data)
            return name, f"ok ({len(data) // 1024} KB)"
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
    return name, f"FAIL {last_err}"


def main() -> int:
    """Download the corpus concurrently and print a summary."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    ok, bad = 0, 0
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(fetch, n, u, f, args.force) for n, (u, f) in CORPUS.items()]
        for fut in cf.as_completed(futures):
            name, status = fut.result()
            mark = "PASS" if status.startswith(("ok", "cached")) else "FAIL"
            if mark == "PASS":
                ok += 1
            else:
                bad += 1
            print(f"  [{mark}] {name}: {status}", flush=True)
    print(f"\ncorpus: {ok} usable, {bad} failed, {len(CORPUS)} attempted")
    return 0 if ok >= len(CORPUS) - 5 else 1


if __name__ == "__main__":
    sys.exit(main())
