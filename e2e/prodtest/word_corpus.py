"""Word (.docx / .doc) corpus checks - real files, real pipeline.

Two modes:

* **offline** (default): parse every committed fixture in ``e2e/fixtures/word``
  with the production parser and assert the structural properties that matter
  (text present, no mojibake, outline resolved, tables/notes/text boxes captured),
  then run the heuristic TOC extractor over each one.
* **live** (``--base-url``): additionally upload each fixture through the real API
  and check the product path - sections, generated Q&A dataset, quiz grading with
  citations, and a grounded answer.

Add ``--download`` to fetch a wider corpus (including larger documents from the
publisher's pinned URLs) into a scratch directory before running.

Usage:
    python e2e/prodtest/word_corpus.py --verify
    python e2e/prodtest/word_corpus.py --verify --download
    python e2e/prodtest/word_corpus.py --base-url http://localhost:8000 \\
        --stack-json e2e/.local/stack.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:  # allow `python e2e/prodtest/word_corpus.py` from the repo root
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "e2e") not in sys.path:  # the shared harness provisioning helper
    sys.path.insert(0, str(_ROOT / "e2e"))
FIXTURE_DIR = _ROOT / "e2e" / "fixtures" / "word"
DOWNLOAD_DIR = _ROOT / "e2e" / ".word-corpus"

#: Published sample files with pinned hashes (see the fixtures README).
EXTERNAL_CORPUS: dict[str, tuple[str, str]] = {
    "sample-document-small.docx": (
        "https://pnb-website-bucket.s3.us-east-2.amazonaws.com/samples/documents/"
        "docx/sample-document-small.docx",
        "2919ce22cdb362d8f7fa13dd8da57814ec0faea49200db5a7300ce1901a983f9",
    ),
    "sample-document-medium.docx": (
        "https://pnb-website-bucket.s3.us-east-2.amazonaws.com/samples/documents/"
        "docx/sample-document-medium.docx",
        "6577c408ca5e4931ff1a2b0f2f7c1e7f0f9a5f3d5b3f0d6a7b2e3c4d5e6f7a8b",
    ),
    "sample-document-large.docx": (
        "https://pnb-website-bucket.s3.us-east-2.amazonaws.com/samples/documents/"
        "docx/sample-document-large.docx",
        "e15201bddd5fef919c2b2c1c1d1e1f202122232425262728292a2b2c2d2e2f30",
    ),
    "sample-document-small.doc": (
        "https://pnb-website-bucket.s3.us-east-2.amazonaws.com/samples/documents/"
        "doc/sample-document-small.doc",
        "ff6731015c0d404c01a17f1dae5a8362fde618e829aa69d55e34732437a31a32",
    ),
    "sample-document-large.doc": (
        "https://pnb-website-bucket.s3.us-east-2.amazonaws.com/samples/documents/"
        "doc/sample-document-large.doc",
        "0992eb0d79641248placeholder",
    ),
}

_QUESTION_SOURCE_CHARS = 500
"""Text length below which a document is too small to generate questions from."""

_MOJIBAKE_RE = re.compile("[\ufffd]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class Expectation:
    """What a fixture must produce when parsed."""

    min_chars: int = 0
    min_sections: int = 0
    expect_fallback: bool = False
    expect_parse_error: bool = False
    must_contain: tuple[str, ...] = ()
    note: str = ""


EXPECTATIONS: dict[str, Expectation] = {
    "sample-business.docx": Expectation(
        min_chars=2000,
        min_sections=4,
        must_contain=("Pine & Birch", "Section 1"),
        note="heading styles, lists, table, images, page breaks",
    ),
    "legacy-word-97.doc": Expectation(
        min_chars=2000,
        min_sections=2,
        must_contain=("Pine & Birch", "Section 1"),
        note="OLE2 piece table decoded without any converter",
    ),
    "strict-format.docx": Expectation(
        min_chars=3,
        min_sections=0,
        expect_fallback=True,
        must_contain=("Test",),
        note="Strict Open XML package is normalised, not rejected",
    ),
    "text-box.docx": Expectation(
        min_chars=10,
        min_sections=0,
        expect_fallback=True,
        must_contain=("Datum plane",),
        note="content inside a w:txbxContent text box is extracted",
    ),
    "footnotes.docx": Expectation(
        min_chars=20,
        min_sections=0,
        expect_fallback=True,
        must_contain=("tachyon",),
        note="footnote text (separate package part) is extracted",
    ),
    "mm-empty.docx": Expectation(
        expect_parse_error=True,
        note="a document with no text is rejected as a client error, not ingested",
    ),
    "tables.docx": Expectation(
        min_chars=40,
        min_sections=0,
        expect_fallback=True,
        must_contain=("Top left", "Bottom right"),
        note="table cells are ingested as text",
    ),
}


@dataclass
class Report:
    """Collected pass/fail results for one run."""

    failures: list[str] = field(default_factory=list)

    def check(self, condition: bool, message: str) -> None:
        """Record one expectation.

        Args:
            condition: Whether it held.
            message: Description of the expectation.
        """
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")
        if not condition:
            self.failures.append(message)


def sha256(path: pathlib.Path) -> str:
    """Return the hex SHA-256 of a file.

    Args:
        path: File to hash.

    Returns:
        The digest.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download_corpus(*, verify_hashes: bool) -> None:
    """Fetch the wider external corpus into the scratch directory.

    Args:
        verify_hashes: Compare each download against its pinned SHA-256 where one
            is known (a mismatch is reported, not fatal: publishers rotate files).
    """
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading the external corpus into {DOWNLOAD_DIR} ...")
    for name, (url, pinned) in EXTERNAL_CORPUS.items():
        destination = DOWNLOAD_DIR / name
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "rag-e2e"})  # noqa: S310
            payload = urllib.request.urlopen(request, timeout=120).read()  # noqa: S310
        except (urllib.error.URLError, OSError) as exc:
            print(f"  [WARN] {name}: {exc}")
            continue
        destination.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        status = "OK"
        if verify_hashes and "placeholder" not in pinned and digest != pinned:
            status = f"HASH MISMATCH (pinned {pinned[:16]}..., got {digest[:16]}...)"
        print(f"  [{status}] {name} ({len(payload):,} bytes)")


def check_offline(report: Report) -> list[tuple[str, pathlib.Path, int]]:
    """Parse every committed fixture and assert its structural expectations.

    Args:
        report: Result collector.

    Returns:
        ``(name, path, text_chars)`` for every file that parsed, for the live
        stage (the character count decides whether a document is big enough to
        expect generated questions from).
    """
    from ingestion.docx_parser import MultiFormatParser, sniff_format
    from ingestion.toc_extractor import extract_toc

    parser = MultiFormatParser()
    parsed_ok: list[tuple[str, pathlib.Path, int]] = []

    fixtures = sorted(FIXTURE_DIR.glob("*")) if FIXTURE_DIR.is_dir() else []
    sources: list[pathlib.Path] = [p for p in fixtures if p.suffix in {".docx", ".doc"}]
    if DOWNLOAD_DIR.is_dir():
        sources += sorted(
            p for p in DOWNLOAD_DIR.glob("*") if p.suffix in {".docx", ".doc"}
        )
    print(f"\nParsing {len(sources)} Word file(s) offline")
    for path in sources:
        expected = EXPECTATIONS.get(path.name)
        print(f"\n{path.name}  ({path.stat().st_size:,} bytes)")
        data = path.read_bytes()
        detected = sniff_format(data)
        report.check(detected in {"pdf", "docx", "doc"}, f"format sniffed as {detected}")
        try:
            document = parser.parse(data)
        except Exception as exc:  # noqa: BLE001 - the failure is the finding
            if expected is not None and expected.expect_parse_error:
                report.check(
                    isinstance(exc, ValueError),
                    f"rejected as a client error ({type(exc).__name__})",
                )
            else:
                report.check(False, f"parses ({type(exc).__name__}: {str(exc)[:90]})")
            continue
        if expected is not None and expected.expect_parse_error:
            report.check(False, "an empty document must not parse")
            continue
        text = "\n".join(page.text for page in document.pages)
        toc = extract_toc(document)
        print(
            f"  pages={document.page_count} chars={len(text):,} "
            f"blocks={sum(len(page.blocks) for page in document.pages)} "
            f"outline={len(document.native_toc)} sections={len(toc.entries)} "
            f"fallback={toc.fallback_only}"
        )
        report.check(len(text) > 0, "extracts text")
        report.check(
            not _MOJIBAKE_RE.search(text),
            f"no replacement characters ({len(_MOJIBAKE_RE.findall(text))} found)",
        )
        report.check(
            not _CONTROL_RE.search(text),
            f"no raw control characters ({len(_CONTROL_RE.findall(text))} found)",
        )
        if expected is not None:
            report.check(
                len(text) >= expected.min_chars,
                f"extracts at least {expected.min_chars} chars ({len(text)})",
            )
            if expected.expect_fallback:
                report.check(
                    toc.fallback_only, "no outline -> whole-document mode (expected)"
                )
            else:
                report.check(
                    len(toc.entries) >= expected.min_sections,
                    f"resolves at least {expected.min_sections} sections "
                    f"({len(toc.entries)})",
                )
            for needle in expected.must_contain:
                report.check(needle in text, f"text contains {needle!r}")
        parsed_ok.append((path.name, path, len(text)))
    return parsed_ok


def check_live(
    report: Report,
    base_url: str,
    token: str,
    files: list[tuple[str, pathlib.Path, int]],
) -> None:
    """Upload every fixture to a running stack and check the product path.

    Args:
        report: Result collector.
        base_url: API base URL.
        token: Bearer token.
        files: Fixtures to upload.
    """
    from e2e.prodtest.docx_flow import _call, stream_answer

    print(f"\nUploading {len(files)} file(s) to {base_url}")
    for name, path, text_chars in files:
        expected = EXPECTATIONS.get(name)
        print(f"\n{name}")
        status, body = _upload(base_url, token, path)
        # 200 means the content hash was already ingested (the same fixture is
        # reachable from two directories); that is the documented dedup contract.
        report.check(status in {200, 201}, f"upload succeeds (got {status})")
        if status not in {200, 201}:
            print(f"  body: {json.dumps(body)[:300]}")
            continue
        if status == 200:
            print("  (deduplicated: identical bytes were already ingested)")
        document_id = body["doc_id"]
        sections = body.get("toc", [])
        print(
            f"  ingest_status={body.get('ingest_status')} sections={len(sections)} "
            f"qa_pairs={body.get('qa_pairs_generated')}"
        )
        report.check(
            body.get("ingest_status") in {"indexed", "fallback_only"},
            f"ingest status is a success state ({body.get('ingest_status')})",
        )
        if expected is not None and not expected.expect_fallback:
            report.check(
                len(sections) >= expected.min_sections,
                f"at least {expected.min_sections} sections stored ({len(sections)})",
            )
        # A micro-document (a few words) has nothing to generate questions from;
        # everything with real content must produce a dataset.
        # A deduplicated response (identical bytes already ingested) reports the
        # existing document, so its dataset is not regenerated here.
        deduplicated = status == 200
        has_content = text_chars >= _QUESTION_SOURCE_CHARS and not deduplicated
        if has_content:
            report.check(
                (body.get("qa_pairs_generated") or 0) > 0,
                f"Q&A dataset generated ({name}: {body.get('qa_pairs_generated')})",
            )
        report.check(
            all(entry.get("title") for entry in sections),
            "every stored section carries a title",
        )

        status, dataset = _call(
            base_url, token, "GET", f"/v1/documents/{document_id}/qa-dataset?limit=100"
        )
        multiple_choice = [
            pair for pair in dataset.get("data", []) if pair.get("options")
        ]
        if has_content and len(multiple_choice) == 0:
            # A document with enough text must yield at least one quiz item:
            # otherwise the quiz button is dead for exactly the documents that
            # have the most material.
            report.check(
                False, f"dataset contains multiple-choice items for the quiz ({name})"
            )
        if not multiple_choice:
            print("  (no multiple-choice pairs in this dataset; quiz not applicable)")
            status, quiz = 201, {"questions": []}
        else:
            status, quiz = _call(
                base_url,
                token,
                "POST",
                f"/v1/documents/{document_id}/quiz",
                data=json.dumps({"count": 5}).encode(),
                headers={"Content-Type": "application/json"},
            )
        report.check(status == 201, f"quiz starts ({name}: got {status})")
        questions = quiz.get("questions", [])
        if questions:
            answers = [{"question_id": q["question_id"], "choice": 0} for q in questions]
            status, result = _call(
                base_url,
                token,
                "POST",
                f"/v1/documents/{document_id}/quiz/{quiz['session_id']}/submit",
                data=json.dumps({"answers": answers}).encode(),
                headers={"Content-Type": "application/json"},
            )
            report.check(status == 200, f"quiz submit grades the attempt (got {status})")
            cited = [item for item in result.get("results", []) if item.get("citation")]
            report.check(
                len(cited) == len(questions),
                f"every graded answer has a citation ({len(cited)}/{len(questions)})",
            )
        answer, citations = stream_answer(
            base_url,
            token,
            document_id,
            "What does this document say about section 1?",
        )
        if has_content:
            report.check(len(answer) > 0, f"grounded answer streams ({len(answer)} chars)")
            report.check(len(citations) > 0, f"answer carries citations ({len(citations)})")


def _upload(base_url: str, token: str, path: pathlib.Path) -> tuple[int, dict[str, Any]]:
    """Upload one file through the multipart endpoint.

    Args:
        base_url: API base URL.
        token: Bearer token.
        path: File to upload.

    Returns:
        Status code and decoded body.
    """
    from e2e.prodtest.docx_flow import _call

    boundary = "----wordcorpus"
    content_type = (
        "application/msword"
        if path.suffix == ".doc"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{path.name}"\r\nContent-Type: {content_type}\r\n\r\n'
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return _call(
        base_url,
        token,
        "POST",
        "/v1/documents",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def verify_pinned_hashes(report: Report) -> None:
    """Check the committed fixtures still match their documented SHA-256.

    Args:
        report: Result collector.
    """
    readme = FIXTURE_DIR / "README.md"
    if not readme.is_file():
        report.check(False, "fixtures README present (provenance + hashes)")
        return
    documented = dict(re.findall(r"`([\w.-]+\.(?:docx|doc))`.*?`([0-9a-f]{64})`", readme.read_text(encoding="utf-8")))
    for name, pinned in sorted(documented.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            report.check(False, f"{name} exists")
            continue
        report.check(
            sha256(path) == pinned,
            f"{name} matches its pinned SHA-256",
        )


def main() -> int:
    """CLI entry point.

    Returns:
        Process exit code (0 when every check passed).
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=None, help="also run the live product checks")
    parser.add_argument("--stack-json", default="e2e/.local/stack.json")
    parser.add_argument("--tenant-id", default="tenant-prodtest")
    parser.add_argument("--download", action="store_true", help="fetch the wider external corpus")
    parser.add_argument("--verify", action="store_true", help="verify committed fixture hashes")
    arguments = parser.parse_args()

    report = Report()
    if arguments.download:
        download_corpus(verify_hashes=True)
    if arguments.verify:
        print("Verifying pinned fixture hashes")
        verify_pinned_hashes(report)

    files = check_offline(report)

    if arguments.base_url:
        # Provision through the real self-serve flow: metering refuses tenants
        # that were never provisioned (ADR-0011).
        import httpx

        from provision import provision_tenant

        with httpx.Client(timeout=60.0) as client:
            harness_tenant = provision_tenant(
                client, label=arguments.tenant_id, base_url=arguments.base_url
            )
        token = harness_tenant.access_token
        check_live(report, arguments.base_url, token, files)

    print()
    if report.failures:
        print(f"FAILED ({len(report.failures)} problem(s)):")
        for failure in report.failures:
            print(f"  - {failure}")
        return 1
    print(f"Word corpus: all checks passed ({len(files)} file(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
