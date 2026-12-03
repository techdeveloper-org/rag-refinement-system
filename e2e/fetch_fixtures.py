"""Fetch the real-PDF corpus used by ``e2e/run_eval.py``.

The retrieval-quality harness needs three published papers. They are fetched on
demand instead of being committed, so the repository stays small and does not
redistribute third-party PDFs. Every download is verified against a pinned
SHA-256, so the benchmark cannot silently drift to a different revision of a
paper (which would invalidate ``ground_truth.json``).

Usage:
    python e2e/fetch_fixtures.py            # fetch anything missing
    python e2e/fetch_fixtures.py --verify    # check only, no network
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "real"

# filename -> (arXiv id, sha256 of the exact PDF revision pinned in ground_truth.json)
CORPUS: dict[str, tuple[str, str]] = {
    "1706.03762.pdf": (
        "1706.03762",
        "bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697",
    ),
    "2005.11401.pdf": (
        "2005.11401",
        "23e3249e9a1e75418d82efecab0ea8c4d033b89c93742f63208d47ce01f21233",
    ),
    "2307.03172.pdf": (
        "2307.03172",
        "653b29619eae2ae4b361d7bdcdc06db4bedcb1b0eabe31814036beca8c1af0b1",
    ),
}

ARXIV_URL = "https://arxiv.org/pdf/{arxiv_id}"

# Real-world regulatory corpus (optional): gazette-style PDFs with no bookmarks and
# no bold headings - the document class that used to degrade to Scenario C.
REAL_WORLD: dict[str, tuple[str, str]] = {
    "dpdp_act_2023.pdf": (
        "https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf",
        "4deb23981d3010c8225a2ff6149e7243dc2268455b299e283afebdd7b72a7d15",
    ),
    "dpdp_rules_2025_bilingual.pdf": (
        "https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf",
        "eabc7d05e013144615d78ddc0e8b9c9aac1920e814f4fad38ce6560951f5aa08",
    ),
}
TIMEOUT_SECONDS = 60


def sha256_of(path: Path) -> str:
    """Return the hex SHA-256 of a file, streaming so large PDFs stay cheap."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(path: Path, expected: str) -> bool:
    """True when *path* exists and matches *expected*."""
    return path.is_file() and sha256_of(path) == expected


def download(url: str, filename: str, expected: str, destination: Path) -> bool:
    """Download one document and verify it. Returns True on success.

    Args:
        url: Fully-qualified source URL.
        filename: Destination file name (for messages only).
        expected: Expected hex SHA-256 of the bytes.
        destination: Where to write the verified file.

    Returns:
        True when the download matched the pinned hash.
    """
    request = urllib.request.Request(  # noqa: S310 - url is built from a pinned id
        url, headers={"User-Agent": "rag-refinement-system-e2e/1.0"}
    )
    # The URL is built from the pinned arXiv id above, never from user input.
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        payload = response.read()
    actual = hashlib.sha256(payload).hexdigest()
    if actual != expected:
        print(
            f"  ! {filename}: sha256 mismatch after download\n"
            f"    expected {expected}\n    actual   {actual}",
            file=sys.stderr,
        )
        return False
    destination.write_bytes(payload)
    print(f"  + {filename} ({len(payload) / 1e6:.1f} MB)")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="only verify the corpus already on disk; never touch the network",
    )
    parser.add_argument(
        "--real-world",
        action="store_true",
        help="also fetch the optional Indian regulatory corpus used by run_real_docs.py",
    )
    args = parser.parse_args(argv)

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    failures = 0
    corpus: dict[str, tuple[str, str]] = {
        name: (ARXIV_URL.format(arxiv_id=arxiv_id), sha)
        for name, (arxiv_id, sha) in CORPUS.items()
    }
    if args.real_world:
        corpus.update(REAL_WORLD)
    for filename, (url, expected) in corpus.items():
        destination = FIXTURE_DIR / filename
        if verify(destination, expected):
            print(f"  = {filename} (verified)")
            continue
        if args.verify:
            print(f"  ! {filename} missing or modified", file=sys.stderr)
            failures += 1
            continue
        if destination.is_file():
            print(f"  ~ {filename} has the wrong hash, re-downloading")
        if not download(url, filename, expected, destination):
            failures += 1

    if failures:
        print(
            f"\n{failures} fixture(s) unusable - re-run without --verify to re-fetch.",
            file=sys.stderr,
        )
        return 1
    print(f"\nCorpus ready in {FIXTURE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
