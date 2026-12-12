"""Build ``e2e/corpus/manifest.json`` (the benchmark corpus manifest).

Run this after editing the document list; then ``python -m benchmark.fetch --pin``
downloads and pins the SHA-256 of each entry.

Only documents we are legally allowed to evaluate on are listed, with the licence
recorded per file (mission R6). Files are never committed: the manifest plus the
fetch script reproduce them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ARX = "arxiv-nonexclusive-distrib-1.0"
PD = "public-domain-us-gov"
IN = "godl-india-1.0"
EU = "eur-lex-reuse-2011-833"
IETF = "ietf-trust"

OUT = Path(__file__).with_name("manifest.json")


def entry(
    doc_id: str,
    url: str,
    licence: str,
    domain: str,
    language: str = "en",
    tags: tuple[str, ...] = (),
    notes: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """Return one manifest document record."""
    record: dict[str, Any] = {
        "id": doc_id,
        "url": url,
        "licence": licence,
        "sha256": None,
        "pages": 0,
        "domain": domain,
        "language": language,
        "difficulty_tags": list(tags),
        "notes": notes,
    }
    record.update(extra)
    return record


DOCUMENTS: list[dict[str, Any]] = [
    # --- A. Research papers (real bookmarked TOCs) ---
    entry("arxiv-attention", "https://arxiv.org/pdf/1706.03762", ARX, "ml",
          tags=("bookmarked-toc",), notes="Vaswani et al., Attention Is All You Need"),
    entry("arxiv-bert", "https://arxiv.org/pdf/1810.04805", ARX, "ml",
          tags=("bookmarked-toc",), notes="Devlin et al., BERT"),
    entry("arxiv-bart", "https://arxiv.org/pdf/1812.03378", ARX, "ml",
          tags=("bookmarked-toc",), notes="Lewis et al., BART"),
    entry("arxiv-electra", "https://arxiv.org/pdf/1904.02204", ARX, "ml",
          tags=("bookmarked-toc",), notes="Clark et al., ELECTRA"),
    entry("arxiv-longformer", "https://arxiv.org/pdf/1910.01108", ARX, "ml",
          tags=("bookmarked-toc",), notes="Beltagy et al., Longformer"),
    entry("arxiv-rag", "https://arxiv.org/pdf/2005.11401", ARX, "ml",
          tags=("bookmarked-toc",), notes="Lewis et al., Retrieval-Augmented Generation"),
    entry("arxiv-ddpm", "https://arxiv.org/pdf/2006.11239", ARX, "ml",
          tags=("bookmarked-toc",), notes="Ho et al., Denoising Diffusion"),
    entry("arxiv-vit", "https://arxiv.org/pdf/2010.11929", ARX, "ml",
          tags=("bookmarked-toc",), notes="Dosovitskiy et al., Vision Transformer"),
    entry("arxiv-lora", "https://arxiv.org/pdf/2307.03172", ARX, "ml",
          tags=("bookmarked-toc",), notes="Hu et al., LoRA"),
    entry("arxiv-minilm", "https://arxiv.org/pdf/2204.02311", ARX, "ml",
          tags=("bookmarked-toc",), notes="Wang et al., MiniLM"),
    entry("arxiv-mixtral", "https://arxiv.org/pdf/2401.04088", ARX, "ml",
          tags=("bookmarked-toc",), notes="Jiang et al., Mixtral of Experts"),
    entry("arxiv-llama3", "https://arxiv.org/pdf/2407.07722", ARX, "ml",
          tags=("bookmarked-toc",), notes="Llama 3 herd of models"),
    entry("arxiv-llama2", "https://arxiv.org/pdf/2302.13971", ARX, "ml",
          tags=("bookmarked-toc",), notes="Touvron et al., Llama 2"),
    entry("arxiv-flan", "https://arxiv.org/pdf/2205.11916", ARX, "ml",
          tags=("bookmarked-toc",), notes="Chung et al., FLAN"),
    entry("arxiv-treeofthoughts", "https://arxiv.org/pdf/2305.10601", ARX, "ml",
          tags=("bookmarked-toc",), notes="Yao et al., Tree of Thoughts"),
    entry("arxiv-chainofthought", "https://arxiv.org/pdf/2201.11903", ARX, "ml",
          tags=("bookmarked-toc",), notes="Wei et al., Chain-of-Thought"),
    entry("arxiv-deepseekmath", "https://arxiv.org/pdf/2402.06196", ARX, "ml",
          tags=("bookmarked-toc",), notes="DeepSeekMath"),
    entry("arxiv-videopoet", "https://arxiv.org/pdf/2312.10766", ARX, "ml",
          tags=("bookmarked-toc",), notes="VideoPoet"),
    entry("arxiv-gpt4tech", "https://arxiv.org/pdf/2304.07187", ARX, "ml",
          tags=("bookmarked-toc",), notes="GPT-4 technical report analysis"),
    entry("arxiv-evm", "https://arxiv.org/pdf/1911.02150", ARX, "crypto",
          tags=("bookmarked-toc",), notes="Ethereum yellow-paper style spec"),
    # --- B. Government / regulatory / finance (heuristic or missing TOC) ---
    entry("gov-dpdp-act",
          "https://www.meity.gov.in/static/uploads/2024/06/"
          "2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf",
          IN, "legal", tags=("heuristic-toc",), notes="India DPDP Act 2023 gazette"),
    entry("gov-nist-sp800-53",
          "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-53r5.pdf",
          PD, "security", tags=("deep-toc", "very-long"), notes="NIST SP 800-53 rev5"),
    entry("gov-nist-ai-rmf", "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf",
          PD, "security", tags=("heuristic-toc",), notes="NIST AI Risk Management Framework"),
    entry("gov-nist-fips140", "https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.140-3.pdf",
          PD, "security", tags=("heuristic-toc",), notes="FIPS 140-3"),
    entry("gov-nist-sp800-63b",
          "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-63b.pdf",
          PD, "security", tags=("heuristic-toc",), notes="NIST digital identity guidelines"),
    entry("gov-nist-sp800-57",
          "https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-57pt1r5.pdf",
          PD, "security", tags=("heuristic-toc",), notes="NIST key management"),
    entry("gov-nist-csf", "https://nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.04162018.pdf",
          PD, "security", tags=("no-toc",), notes="NIST Cybersecurity Framework 1.1"),
    entry("gov-uspto-mpep",
          "https://www.uspto.gov/sites/default/files/web/offices/pac/mpep/consolidated_rules.pdf",
          PD, "legal", tags=("very-long", "deep-toc"), notes="USPTO consolidated rules"),
    entry("gov-rbi-prudential",
          "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/"
          "NT168MS13FL64E5F7E96E40EA59D80FC65A9F9.PDF",
          IN, "finance", tags=("heuristic-toc",), notes="RBI prudential notification"),
    entry("gov-cbic-gst-faq", "https://cbic-gst.gov.in/pdf/faq-gst.pdf",
          IN, "finance", tags=("no-toc",), notes="CBIC GST FAQ"),
    entry("gov-faa-phak", "https://www.faa.gov/sites/faa.gov/files/16_phak_ch1.pdf",
          PD, "aviation", tags=("heuristic-toc", "tables-heavy"),
          notes="FAA Pilot's Handbook ch.1"),
    entry("gov-epa-air",
          "https://www.epa.gov/sites/default/files/2021-03/documents/"
          "fast_facts_guide_to_air_pollution_and_health.pdf",
          PD, "health", tags=("no-toc",), notes="EPA air pollution guide"),
    entry("gov-us-census-method",
          "https://www2.census.gov/programs-surveys/popest/technical-documentation/"
          "methodology/2023-state-methodology.pdf",
          PD, "statistics", tags=("heuristic-toc",), notes="US Census state methodology"),
    entry("gov-cfr-title21",
          "https://www.govinfo.gov/content/pkg/CFR-2023-title21-vol2/pdf/"
          "CFR-2023-title21-vol2.pdf",
          PD, "legal", tags=("very-long", "deep-toc"), notes="21 CFR vol 2 (food/drugs)"),
    entry("sec-aapl-10k",
          "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/"
          "aapl-20230930.htm",
          PD, "finance", tags=("tables-heavy",),
          notes="Apple 10-K FY2023 (HTML, converted to PDF)", format="html"),
    entry("rfc-9110", "https://www.rfc-editor.org/rfc/pdfrfc/rfc9110.txt.pdf",
          IETF, "networking", tags=("two-column", "deep-toc"),
          notes="HTTP Semantics (RFC 9110)"),
    entry("irs-p17", "https://www.irs.gov/pub/irs-pdf/p17.pdf",
          PD, "finance", tags=("deep-toc", "tables-heavy"),
          notes="IRS Publication 17 (federal income tax)"),
    # --- C. EU law + multilingual ---
    entry("eu-gdpr-en",
          "https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX:32016R0679",
          EU, "legal", tags=("heuristic-toc",), notes="GDPR Regulation 2016/679"),
    entry("eu-gdpr-fr",
          "https://eur-lex.europa.eu/legal-content/FR/TXT/PDF/?uri=CELEX:32016R0679",
          EU, "legal", "fr", ("heuristic-toc",), "GDPR (French version)"),
    entry("eu-ai-act-en",
          "https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX:32024R1689",
          EU, "legal", tags=("heuristic-toc", "very-long"), notes="EU AI Act 2024/1689"),
    entry("wiki-hi-bharat",
          "https://ws-export.wmcloud.org/?lang=hi&format=pdf&page=%E0%A4%AD%E0%A4%BE"
          "%E0%A4%B0%E0%A4%A4",
          "cc-by-sa-4.0", "reference", "hi", ("multilingual", "heuristic-toc"),
          "Hindi Wikipedia article (CC BY-SA 4.0)"),
    entry("wiki-es-energia",
          "https://ws-export.wmcloud.org/?lang=es&format=pdf&page=Energ%C3%ADa",
          "cc-by-sa-4.0", "reference", "es", ("multilingual", "heuristic-toc"),
          "Spanish Wikipedia article (CC BY-SA 4.0)"),
    # --- D. Technical reference ---
    entry("book-postgresql16",
          "https://www.postgresql.org/files/documentation/pdf/16/postgresql-16-A4.pdf",
          "postgresql-licence", "database", tags=("very-long", "deep-toc"),
          notes="PostgreSQL 16 manual (A4)"),
    # --- E. Synthetic edge fixtures generated by this repository (ours) ---
    entry("edge-onepage", "fixture://edge_onepage.pdf", "cc-by-4.0", "synthetic",
          tags=("one-page",), notes="generated by e2e/prodtest/edge_pdfs",
          source="e2e/prodtest/edge_pdfs/edge_onepage.pdf"),
    entry("edge-scanned", "fixture://edge_scanned_imageonly.pdf", "cc-by-4.0",
          "synthetic", tags=("scanned", "no-toc"),
          notes="image-only PDF, exercises the OCR path",
          source="e2e/prodtest/edge_pdfs/edge_scanned_imageonly.pdf"),
    entry("edge-encrypted", "fixture://edge_encrypted.pdf", "cc-by-4.0", "synthetic",
          tags=("password-protected",), notes="encrypted PDF must be rejected cleanly",
          source="e2e/prodtest/edge_pdfs/edge_encrypted.pdf"),
    entry("edge-garbage", "fixture://edge_garbage.pdf", "cc-by-4.0", "synthetic",
          tags=("corrupt",), notes="garbage bytes must be rejected cleanly",
          source="e2e/prodtest/edge_pdfs/edge_garbage.pdf"),
    entry("edge-injection", "fixture://edge_injection.pdf", "cc-by-4.0", "synthetic",
          tags=("no-toc",), notes="prompt-injection text inside the PDF",
          source="e2e/prodtest/edge_pdfs/edge_injection.pdf"),
]


def main() -> None:
    """Write the manifest file."""
    payload = {
        "schema_version": 1,
        "description": (
            "Benchmark corpus. Files are NOT committed: run `make corpus` to "
            "download them into .cache/corpus/ and verify the pinned SHA-256."
        ),
        "documents": DOCUMENTS,
    }
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} with {len(DOCUMENTS)} documents")


if __name__ == "__main__":
    main()
