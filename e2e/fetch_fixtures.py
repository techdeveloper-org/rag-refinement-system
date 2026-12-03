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


def download(filename: str, arxiv_id: str, expected: str, destination: Path) -> bool:
    """Download one paper and verify it. Returns True on success."""
    url = ARXIV_URL.format(arxiv_id=arxiv_id)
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
    args = parser.parse_args(argv)

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    failures = 0
    for filename, (arxiv_id, expected) in CORPUS.items():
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
        if not download(filename, arxiv_id, expected, destination):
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
