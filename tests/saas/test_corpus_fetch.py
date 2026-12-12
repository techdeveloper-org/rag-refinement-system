"""Tests for the corpus fetcher (the code that makes the benchmark reproducible).

The important properties are: content is pinned by SHA-256 and a mismatch is never
silently accepted; dead URLs are recorded rather than dropped; reused seed files are
re-hashed; and the size cap is enforced. The HTTP tests run against a loopback server
started inside the test, so nothing touches the public internet.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from benchmark import fetch
from benchmark.manifest import CorpusEntry

PAYLOAD = b"%PDF-1.4 synthetic benchmark document for tests\n"


class _Handler(BaseHTTPRequestHandler):
    """Serves a fixed payload, a 404, or an oversized header depending on the path."""

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
        if self.path.startswith("/dead"):
            self.send_error(404, "not here")
            return
        if self.path.startswith("/huge"):
            self.send_response(200)
            self.send_header("Content-Length", str(10**12))
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *args: object) -> None:
        """Silence the default stderr logging."""


@pytest.fixture()
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Run a loopback HTTP server and remove the politeness delay."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(fetch, "DEFAULT_HOST_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(fetch.time, "sleep", lambda _seconds: None)
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _entry(url: str, sha: str | None = None, **extra: object) -> CorpusEntry:
    entry = CorpusEntry(id="doc1", url=url, licence="CC-BY-4.0", sha256=sha)
    entry.extra.update(extra)
    return entry


class TestHashes:
    """Pinning and verification."""

    def test_sha256_of_matches_hashlib(self, tmp_path: Path) -> None:
        path = tmp_path / "f.bin"
        path.write_bytes(PAYLOAD)
        assert fetch.sha256_of(path) == hashlib.sha256(PAYLOAD).hexdigest()


class TestHostDelay:
    """Politeness delays are per host and default to one second."""

    def test_known_host_uses_its_delay(self) -> None:
        known = next(iter(fetch.PER_HOST_DELAY_SECONDS))
        expected = fetch.PER_HOST_DELAY_SECONDS[known]
        assert fetch._host_delay(f"https://{known}/x.pdf") == expected

    def test_subdomain_of_a_known_host_is_matched(self) -> None:
        known = next(iter(fetch.PER_HOST_DELAY_SECONDS))
        expected = fetch.PER_HOST_DELAY_SECONDS[known]
        assert fetch._host_delay(f"https://www.{known}/x.pdf") == expected

    def test_unknown_host_uses_the_default(self) -> None:
        assert fetch._host_delay("https://example.invalid/x.pdf") == (
            fetch.DEFAULT_HOST_DELAY_SECONDS
        )


class TestFetchOne:
    """The state machine of one manifest entry."""

    def test_a_fresh_download_is_pinned_and_verified(
        self, server: str, tmp_path: Path
    ) -> None:
        entry = _entry(f"{server}/doc.pdf")
        result = fetch.fetch_one(entry, tmp_path, pin=True)
        assert result.status == "pinned"
        assert result.ok
        assert entry.sha256 == hashlib.sha256(PAYLOAD).hexdigest()
        assert (tmp_path / "doc1.pdf").read_bytes() == PAYLOAD

    def test_a_second_call_is_served_from_cache(self, server: str, tmp_path: Path) -> None:
        entry = _entry(f"{server}/doc.pdf")
        fetch.fetch_one(entry, tmp_path, pin=True)
        again = fetch.fetch_one(entry, tmp_path)
        assert again.status == "cached"
        assert again.ok

    def test_unpinned_cache_is_reported_as_unpinned(self, server: str, tmp_path: Path) -> None:
        entry = _entry(f"{server}/doc.pdf")
        fetch.fetch_one(entry, tmp_path)
        assert fetch.fetch_one(entry, tmp_path).detail == "unpinned"

    def test_a_corrupt_cache_triggers_a_refetch(self, server: str, tmp_path: Path) -> None:
        entry = _entry(f"{server}/doc.pdf")
        fetch.fetch_one(entry, tmp_path, pin=True)
        (tmp_path / "doc1.pdf").write_bytes(b"tampered")
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "ok"
        assert (tmp_path / "doc1.pdf").read_bytes() == PAYLOAD

    def test_a_hash_mismatch_is_reported_not_hidden(
        self, server: str, tmp_path: Path
    ) -> None:
        entry = _entry(f"{server}/doc.pdf", sha="0" * 64)
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "mismatch"
        assert not result.ok
        assert "pinned 000000000000" in result.detail

    def test_a_dead_url_is_recorded_in_the_manifest_entry(
        self, server: str, tmp_path: Path
    ) -> None:
        url = f"{server}/dead.pdf"
        entry = _entry(url)
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "dead"
        assert entry.extra["dead_urls"] == [url]

    def test_a_second_failure_does_not_duplicate_the_dead_url(
        self, server: str, tmp_path: Path
    ) -> None:
        url = f"{server}/dead.pdf"
        entry = _entry(url)
        fetch.fetch_one(entry, tmp_path)
        fetch.fetch_one(entry, tmp_path)
        assert entry.extra["dead_urls"] == [url]

    def test_an_oversized_response_is_refused(self, server: str, tmp_path: Path) -> None:
        entry = _entry(f"{server}/huge.pdf")
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "dead"
        assert "cap" in result.detail

    def test_an_html_entry_is_skipped_with_a_reason(self, tmp_path: Path) -> None:
        entry = _entry("https://example.invalid/page", format="html")
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "skipped"
        assert not result.ok

    def test_a_seed_file_is_reused_and_re_verified(
        self, server: str, tmp_path: Path
    ) -> None:
        seed_dir = tmp_path / "seed"
        seed_dir.mkdir()
        (seed_dir / "doc1.pdf").write_bytes(PAYLOAD)
        entry = _entry(f"{server}/doc.pdf")
        result = fetch.fetch_one(entry, tmp_path / "cache", pin=True, seed_dirs=[seed_dir])
        assert result.status == "pinned"
        assert "seeded" in result.detail

    def test_a_seed_file_with_the_wrong_hash_is_ignored(
        self, server: str, tmp_path: Path
    ) -> None:
        seed_dir = tmp_path / "seed"
        seed_dir.mkdir()
        (seed_dir / "doc1.pdf").write_bytes(b"not the pinned bytes")
        entry = _entry(f"{server}/doc.pdf", sha=hashlib.sha256(PAYLOAD).hexdigest())
        result = fetch.fetch_one(entry, tmp_path / "cache", seed_dirs=[seed_dir])
        # The seed copy is rejected, so the real download runs and matches the pin.
        assert result.status == "ok"


class TestFixtures:
    """Repository-owned fixtures (synthetic edge cases)."""

    def test_a_missing_fixture_is_dead(self, tmp_path: Path) -> None:
        entry = _entry("fixture://edge", source="e2e/does-not-exist.pdf")
        result = fetch.fetch_one(entry, tmp_path)
        assert result.status == "dead"
        assert "fixture missing" in result.detail

    def test_a_present_fixture_is_copied_and_pinned(self, tmp_path: Path) -> None:
        source = tmp_path / "fixture.pdf"
        source.write_bytes(PAYLOAD)
        entry = CorpusEntry(
            id="edge", url="fixture://edge", licence="CC0-1.0", sha256=None,
            extra={"source": str(source)},
        )
        result = fetch.fetch_one(entry, tmp_path / "cache", pin=True)
        assert result.status == "pinned"
        assert (tmp_path / "cache" / "edge.pdf").read_bytes() == PAYLOAD

    def test_a_changed_fixture_is_a_mismatch(self, tmp_path: Path) -> None:
        source = tmp_path / "fixture.pdf"
        source.write_bytes(b"new bytes")
        entry = CorpusEntry(
            id="edge", url="fixture://edge", licence="CC0-1.0", sha256="0" * 64,
            extra={"source": str(source)},
        )
        result = fetch.fetch_one(entry, tmp_path / "cache")
        assert result.status == "mismatch"
        assert "fixture changed" in result.detail
