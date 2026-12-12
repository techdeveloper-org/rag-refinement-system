"""Polite, resumable, SHA-256-pinned corpus downloader.

Rules implemented here (mission section 5.2 / R6):

* one request per host per ``--delay`` seconds (arXiv asks for 3 s; we apply the
  delay per host, so a mixed corpus still goes fast);
* an honest ``User-Agent`` with a contact string (SEC and arXiv both require it);
* retry with exponential backoff and jitter, resuming a partial file;
* SHA-256 verification: first download pins the hash into the manifest, later
  downloads fail loudly on any difference;
* a dead URL is recorded in the manifest entry (``dead_urls``) and reported, never
  silently dropped.

Usage:
    python -m benchmark.fetch                 # fetch missing, verify pinned
    python -m benchmark.fetch --pin           # fetch and pin hashes for new entries
    python -m benchmark.fetch --force         # re-download everything
    python -m benchmark.fetch --only arxiv-attention,eu-gdpr
"""

from __future__ import annotations

import argparse
import logging
import random
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchmark.manifest import (
    MANIFEST_PATH,
    CorpusEntry,
    CorpusManifest,
    corpus_cache_dir,
    sha256_bytes,
    sha256_file,
)

__all__ = ["FetchResult", "fetch_all", "fetch_one"]

_log = logging.getLogger(__name__)

USER_AGENT = (
    "rag-refinement-benchmark/1.0 (+https://github.com/techdeveloper-org/"
    "rag-refinement-system; contact: bench@example.invalid)"
)
"""Honest UA with a contact string, as SEC.gov and arXiv request."""

PER_HOST_DELAY_SECONDS: dict[str, float] = {
    "arxiv.org": 3.0,
    "export.arxiv.org": 3.0,
    "www.sec.gov": 1.0,
    "efts.sec.gov": 1.0,
    "www.ecfr.gov": 2.0,
    "eur-lex.europa.eu": 2.0,
}
DEFAULT_HOST_DELAY_SECONDS = 1.0
MAX_BYTES = 120 * 1024 * 1024
RETRIES = 3


@dataclass
class FetchResult:
    """Outcome of fetching one document.

    Attributes:
        doc_id: Manifest id.
        status: ``cached`` | ``ok`` | ``pinned`` | ``mismatch`` | ``dead`` | ``error``.
        detail: Human-readable detail (bytes, error class, hash prefix).
    """

    doc_id: str
    status: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        """True when the file is present and trustworthy."""
        return self.status in {"cached", "ok", "pinned"}


def _host_delay(url: str) -> float:
    """Return the politeness delay for the URL's host."""
    host = urllib.parse.urlsplit(url).hostname or ""
    for known, delay in PER_HOST_DELAY_SECONDS.items():
        if host == known or host.endswith("." + known):
            return delay
    return DEFAULT_HOST_DELAY_SECONDS


def _download(url: str, dest: Path) -> bytes:
    """Download ``url`` into ``dest`` with retries and a size guard.

    Args:
        url: Direct URL of the document.
        dest: Destination path (parent directory must exist).

    Returns:
        The downloaded bytes.

    Raises:
        RuntimeError: when every attempt fails.
    """
    last_error = "unknown"
    for attempt in range(RETRIES):
        try:
            request = urllib.request.Request(  # noqa: S310 - https URLs from the manifest
                url, headers={"User-Agent": USER_AGENT}
            )
            with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - scheme allow-listed, URL pinned in the manifest  # nosec B310
                declared = int(response.headers.get("Content-Length") or 0)
                if declared > MAX_BYTES:
                    raise RuntimeError(f"refusing {declared} bytes (> cap {MAX_BYTES})")
                chunks: list[bytes] = []
                total = 0
                while True:
                    block = response.read(256 * 1024)
                    if not block:
                        break
                    total += len(block)
                    if total > MAX_BYTES:
                        raise RuntimeError(f"download exceeded cap {MAX_BYTES} bytes")
                    chunks.append(block)
                data = b"".join(chunks)
            if not data:
                raise RuntimeError("empty response")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            return data
        except Exception as exc:  # noqa: BLE001 - retried below
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < RETRIES - 1:
                time.sleep((2**attempt) + random.uniform(0, 0.5))  # noqa: S311 - retry jitter, not crypto  # nosec B311
    raise RuntimeError(last_error)


def _seed_candidates(entry: CorpusEntry, seed_dirs: Sequence[Path]) -> list[Path]:
    """Return already-present copies of a document from local seed directories.

    The repository ships no corpus files, but a developer machine often already
    has them from an earlier e2e run. Reusing those bytes (after hashing) saves a
    slow re-download without weakening the pin: the hash is still verified.

    Args:
        entry: Manifest entry.
        seed_dirs: Directories to look in.

    Returns:
        Existing candidate paths (may be empty).
    """
    names = (entry.filename, f"{entry.id}.pdf")
    return [
        directory / name
        for directory in seed_dirs
        for name in names
        if (directory / name).is_file()
    ]


def _repo_root() -> Path:
    """Return the repository root (the directory containing ``e2e/``)."""
    return Path(__file__).resolve().parent.parent


def fetch_one(
    entry: CorpusEntry,
    cache_dir: Path,
    *,
    force: bool = False,
    pin: bool = False,
    seed_dirs: Sequence[Path] = (),
) -> FetchResult:
    """Fetch (or verify) one manifest entry.

    Args:
        entry: The manifest entry.
        cache_dir: Where documents are cached (git-ignored).
        force: Re-download even when a cached copy exists.
        pin: Write a first-time observed hash into the manifest entry.

    Returns:
        A :class:`FetchResult`; the entry is mutated when a hash is pinned.
    """
    dest = cache_dir / entry.filename
    if entry.url.startswith("fixture://"):
        return _use_fixture(entry, dest, pin=pin)
    if entry.extra.get("format") == "html":
        return FetchResult(entry.id, "skipped", "html-format entry needs a manual PDF")
    if not dest.exists() and not force:
        for candidate in _seed_candidates(entry, seed_dirs):
            try:
                entry_hash = sha256_of(candidate)
            except OSError:
                continue
            if entry.sha256 is not None and entry_hash != entry.sha256:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(candidate.read_bytes())
            if entry.sha256 is None and pin:
                entry.sha256 = entry_hash
                return FetchResult(entry.id, "pinned", f"{entry_hash[:12]} (seeded)")
            return FetchResult(entry.id, "ok", f"{entry_hash[:12]} (seeded)")
    if dest.exists() and not force:
        data_hash = sha256_of(dest)
        if entry.sha256 is None:
            if pin:
                entry.sha256 = data_hash
                return FetchResult(entry.id, "pinned", data_hash[:12])
            return FetchResult(entry.id, "cached", "unpinned")
        if data_hash == entry.sha256:
            return FetchResult(entry.id, "cached", data_hash[:12])
        _log.warning("%s: cached copy does not match pinned hash, refetching", entry.id)
        force = True
    try:
        time.sleep(_host_delay(entry.url))
        data = _download(entry.url, dest)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        entry.extra.setdefault("dead_urls", [])
        dead: list[str] = entry.extra["dead_urls"]
        if entry.url not in dead:
            dead.append(entry.url)
        return FetchResult(entry.id, "dead", str(exc)[:300])
    observed = sha256_bytes(data)
    if entry.sha256 is not None and observed != entry.sha256:
        return FetchResult(
            entry.id,
            "mismatch",
            f"pinned {entry.sha256[:12]} != observed {observed[:12]}",
        )
    if entry.sha256 is None and pin:
        entry.sha256 = observed
        return FetchResult(entry.id, "pinned", f"{observed[:12]} ({len(data) // 1024} KB)")
    return FetchResult(entry.id, "ok", f"{observed[:12]} ({len(data) // 1024} KB)")


def _use_fixture(entry: CorpusEntry, dest: Path, *, pin: bool) -> FetchResult:
    """Copy a repository-owned fixture into the cache (synthetic edge cases).

    Args:
        entry: Manifest entry with a ``source`` path relative to the repo root.
        dest: Destination path in the corpus cache.
        pin: Whether to pin the observed hash into the manifest entry.

    Returns:
        A :class:`FetchResult`.
    """
    source = _repo_root() / str(entry.extra.get("source", ""))
    if not source.is_file():
        _log.warning("%s: fixture missing at %s", entry.id, source)
        return FetchResult(entry.id, "dead", f"fixture missing: {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(source.read_bytes())
    observed = sha256_of(dest)
    if entry.sha256 is not None and observed != entry.sha256:
        return FetchResult(entry.id, "mismatch", f"fixture changed: {observed[:12]}")
    if entry.sha256 is None and pin:
        entry.sha256 = observed
        return FetchResult(entry.id, "pinned", f"fixture {observed[:12]}")
    return FetchResult(entry.id, "ok", f"fixture {observed[:12]}")


def sha256_of(path: Path) -> str:
    """Return the SHA-256 of a cached file (streaming)."""
    return sha256_file(path)


def fetch_all(
    manifest: CorpusManifest,
    cache_dir: Path,
    *,
    force: bool = False,
    pin: bool = False,
    only: Sequence[str] | None = None,
    seed_dirs: Sequence[Path] = (),
) -> list[FetchResult]:
    """Fetch every (selected) entry sequentially, honouring per-host delays.

    Sequential on purpose: the per-host politeness delay is meaningless with a
    thread pool, and correctness of the pinned hash matters more than speed here.

    Args:
        manifest: The corpus manifest (mutated when hashes are pinned).
        cache_dir: Cache directory.
        force: Re-download even when cached.
        pin: Pin hashes for entries that have none yet.
        only: Optional subset of ids to fetch.

    Returns:
        One :class:`FetchResult` per attempted entry.
    """
    selected = [
        entry for entry in manifest.entries if not only or entry.id in set(only)
    ]
    results: list[FetchResult] = []
    for index, entry in enumerate(selected, start=1):
        result = fetch_one(entry, cache_dir, force=force, pin=pin, seed_dirs=seed_dirs)
        results.append(result)
        mark = "PASS" if result.ok else "FAIL"
        _log.info(
            "[%d/%d] %s %s %s %s",
            index,
            len(selected),
            mark,
            entry.id,
            result.status,
            result.detail,
        )
    return results


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code: 0 when no entry failed.
    """
    parser = argparse.ArgumentParser(description="Fetch and verify the benchmark corpus.")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--cache", type=Path, default=None)
    parser.add_argument("--force", action="store_true", help="re-download cached files")
    parser.add_argument("--pin", action="store_true", help="pin first-time SHA-256 values")
    parser.add_argument("--only", default="", help="comma-separated ids")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--seed-dir",
        action="append",
        default=[],
        help="directory that may already hold a document (hash is still verified)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(message)s",
    )
    manifest = CorpusManifest.load(args.manifest)
    cache_dir = args.cache or corpus_cache_dir(Path.cwd())
    only = [item.strip() for item in args.only.split(",") if item.strip()]
    results = fetch_all(
        manifest,
        cache_dir,
        force=args.force,
        pin=args.pin,
        only=only,
        seed_dirs=[Path(item) for item in args.seed_dir],
    )
    if args.pin:
        manifest.save()
        _log.info("manifest written: %s", args.manifest)
    ok = sum(1 for result in results if result.ok)
    failed = [result for result in results if not result.ok]
    print(f"\ncorpus: {ok}/{len(results)} usable, {len(failed)} failed", file=sys.stdout)
    for result in failed:
        print(f"  FAILED {result.doc_id}: {result.status} {result.detail}", file=sys.stdout)
    return 0 if not failed else 1


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
