"""Real-world document smoke test: gazette/statute structure + multilingual tokens.

The benchmark in ``run_eval.py`` measures retrieval quality on academic papers with
PDF bookmarks. This script covers the other document class the product is sold for -
Indian regulatory PDFs - because that is where structure extraction silently failed
before: the DPDP Act 2023 has no bookmarks and no bold headings, so it used to come
back as Scenario C (no structure at all) and fall back to whole-document search.

It runs entirely offline (parser + TOC extractor + tokenizer, no server) and checks:

1. the Act yields a usable TOC (>= 30 sections, incl. its real marginal-note titles);
2. chapter markers are recovered as top-level sections;
3. drop caps are rejoined ("MINISTRY", not "M INISTRY");
4. Devanagari text produces tokens (Hindi queries used to tokenise to nothing);
5. the nested page ranges are valid (1 <= start <= end <= page_count).

Usage:
    python e2e/fetch_fixtures.py --real-world      # download the corpus first
    python e2e/run_real_docs.py
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

FIXTURES = HERE / "fixtures" / "real"

CASES: dict[str, dict[str, object]] = {
    "dpdp_act_2023.pdf": {
        "min_sections": 30,
        "expected_titles": [
            "Definitions.",
            "Notice.",
            "Consent.",
            "Grounds for processing personal data.",
            "Penalties.",
        ],
        "expected_level1": "CHAPTER",
        "forbidden_fragments": ["M INISTRY", "T HE DIGITAL"],
    },
    "dpdp_rules_2025_bilingual.pdf": {
        "min_sections": 5,
        "expected_titles": ["FIRST SCHEDULE"],
        "expected_level1": None,
        "forbidden_fragments": ["F IRST", "M INISTRY"],
    },
}


def _check(condition: bool, message: str, failures: list[str]) -> None:
    """Record a check result.

    Args:
        condition: The assertion to evaluate.
        message: Description of the check.
        failures: Accumulator for failed check descriptions.
    """
    print(f"  {'PASS' if condition else 'FAIL'}  {message}")
    if not condition:
        failures.append(message)


def main() -> int:
    """Run the real-world structural checks.

    Returns:
        0 when every check passes, 1 otherwise.
    """
    from retrieval.lexical import tokenize

    from ingestion.parser import PyMuPDFParser
    from ingestion.toc_extractor import extract_toc

    failures: list[str] = []
    parser = PyMuPDFParser()

    for filename, spec in CASES.items():
        path = FIXTURES / filename
        if not path.is_file():
            print(f"  SKIP  {filename} (run: python e2e/fetch_fixtures.py --real-world)")
            continue
        print(f"\n{filename}")
        doc = parser.parse(path.read_bytes())
        result = extract_toc(doc)
        titles = [entry.title for entry in result.entries]

        print(f"  info  {doc.page_count} pages, {len(titles)} sections, scenario {result.scenario}")
        _check(
            len(titles) >= int(spec["min_sections"]),  # type: ignore[arg-type]
            f"extracts >= {spec['min_sections']} sections (got {len(titles)})",
            failures,
        )
        for expected in spec["expected_titles"]:  # type: ignore[union-attr]
            _check(expected in titles, f"finds section {expected!r}", failures)
        for fragment in spec["forbidden_fragments"]:  # type: ignore[union-attr]
            _check(
                not any(fragment in title for title in titles),
                f"no drop-cap split {fragment!r}",
                failures,
            )
        if spec["expected_level1"]:
            _check(
                any(
                    entry.level == 1 and entry.title.startswith(str(spec["expected_level1"]))
                    for entry in result.entries
                ),
                "recovers chapter markers as level-1 sections",
                failures,
            )
        _check(
            all(
                1 <= entry.page_start <= entry.page_end <= doc.page_count
                for entry in result.entries
            ),
            "all page ranges valid",
            failures,
        )

    print("\nDevanagari tokenisation")
    hindi = tokenize("डेटा प्रिंसिपल के अधिकार क्या हैं?")
    _check(len(hindi) >= 5, f"Hindi query yields tokens (got {hindi})", failures)
    _check("डेटा" in hindi, "combining marks stay inside the token", failures)
    mixed = tokenize("Data Fiduciary की obligations 0.42 RAG-Token")
    _check("0.42" in mixed and "rag-token" in mixed, "identifiers survive tokenisation", failures)

    if failures:
        print(f"\nFAILED: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nAll real-world structural checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
