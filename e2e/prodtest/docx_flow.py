"""End-to-end check of Word (.docx) ingestion against a running stack.

Word support is only real if a Word document travels the whole product path:
upload -> byte sniffing -> outline TOC -> sectioned chunks -> Q&A dataset ->
quiz (server-side grading with citations) -> grounded answer with sources.
This script exercises all of it over HTTP, exactly as a client would, so a
regression anywhere in that chain fails loudly instead of showing up as a
half-empty library card.

Usage:
    python e2e/local_stack.py start --port 8026 --data-dir e2e/.docx
    python e2e/prodtest/docx_flow.py --base-url http://localhost:8026 \
        --stack-json e2e/.docx/stack.json

Exit code 0 means every stage passed; any failed check exits 1 with the reason.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import io
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_QUIZ_CHOICES = 4

_HANDBOOK_SECTIONS: list[tuple[int, str, list[str]]] = [
    (
        1,
        "1. Purpose",
        [
            "This policy explains how Acme employees work remotely, including "
            "eligibility, equipment and expense rules."
        ],
    ),
    (
        2,
        "1.1 Eligibility",
        [
            "Any employee who has completed ninety days of continuous service is "
            "eligible for remote work."
        ],
    ),
    (
        1,
        "2. Equipment Allowance",
        [
            "Acme provides a one-time home office allowance of 500 USD for approved "
            "equipment purchases.",
            "Equipment purchases must be approved by a manager before the expense is "
            "submitted.",
        ],
    ),
    (
        2,
        "2.1 Internet Reimbursement",
        ["Acme reimburses 40 USD per month towards home internet for fully remote employees."],
    ),
    (
        1,
        "3. Travel To Office",
        [
            "When a remote employee travels to the office, the standard mileage "
            "reimbursement rate is 0.42 USD per kilometre for approved business travel."
        ],
    ),
]


class Checks:
    """Collect pass/fail results so one run reports every problem it found."""

    def __init__(self) -> None:
        """Start a run with no recorded failures."""
        self.failures: list[str] = []

    def check(self, condition: bool, message: str) -> None:
        """Record a named expectation.

        Args:
            condition: Whether the expectation held.
            message: Human-readable description of the expectation.
        """
        status = "PASS" if condition else "FAIL"
        print(f"  [{status}] {message}")
        if not condition:
            self.failures.append(message)


def _b64(payload: dict[str, Any]) -> bytes:
    """Base64url-encode a JSON object without padding.

    Args:
        payload: The object to encode.

    Returns:
        The unpadded base64url bytes.
    """
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=")


def mint_token(stack: dict[str, str], tenant_id: str) -> str:
    """Mint an HS256 JWT for the local stack's configured secret.

    Args:
        stack: The stack state (``JWT_SECRET``/``JWT_ISSUER``/``JWT_AUDIENCE``).
        tenant_id: Tenant the token speaks for.

    Returns:
        The signed token.
    """
    now = int(time.time())
    header = _b64({"alg": "HS256", "typ": "JWT"})
    claims = _b64(
        {
            "sub": "docx-flow",
            "tenant_id": tenant_id,
            "iss": stack["JWT_ISSUER"],
            "aud": stack["JWT_AUDIENCE"],
            "iat": now,
            "exp": now + 3600,
        }
    )
    signature = base64.urlsafe_b64encode(
        hmac.new(stack["JWT_SECRET"].encode(), header + b"." + claims, hashlib.sha256).digest()
    ).rstrip(b"=")
    return (header + b"." + claims + b"." + signature).decode()


def build_docx() -> bytes:
    """Build the Word fixture (headings, body text, a table).

    Returns:
        The DOCX bytes.
    """
    import docx

    document = docx.Document()
    document.core_properties.title = "Acme Remote Work Policy"
    for level, title, paragraphs in _HANDBOOK_SECTIONS:
        document.add_heading(title, level=level)
        for paragraph in paragraphs:
            document.add_paragraph(paragraph)
    table = document.add_table(rows=3, cols=2)
    for row_index, row in enumerate(
        [["Item", "Limit"], ["Meals", "50 USD per day"], ["Hotels", "180 USD per night"]]
    ):
        for column_index, cell in enumerate(row):
            table.cell(row_index, column_index).text = cell
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def upload_docx(base_url: str, token: str, content: bytes) -> tuple[int, dict[str, Any]]:
    """Upload the DOCX through the real multipart endpoint.

    Args:
        base_url: API base URL.
        token: Bearer token.
        content: DOCX bytes.

    Returns:
        The status code and decoded JSON body (or an ``error`` dict).
    """
    boundary = "----docxflowboundary"
    fields = {
        "title": "Acme Remote Work Policy",
        "domain": "hr-policy",
        "residency_region": "GLOBAL",
    }
    parts: list[bytes] = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            'filename="remote_work_policy.docx"\r\n'
            "Content-Type: application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document\r\n\r\n"
        ).encode()
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return _call(
        base_url,
        token,
        "POST",
        "/v1/documents",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def _call(
    base_url: str,
    token: str,
    method: str,
    path: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Perform one JSON API call.

    Args:
        base_url: API base URL.
        token: Bearer token.
        method: HTTP method.
        path: Request path.
        data: Optional request body.
        headers: Extra headers.

    Returns:
        The status code and decoded body (an ``error`` dict on failure).
    """
    request = urllib.request.Request(base_url + path, method=method, data=data)  # noqa: S310
    request.add_header("Authorization", f"Bearer {token}")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            body = response.read()
            return response.status, json.loads(body or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": raw[:400].decode("utf-8", "replace")}


def stream_answer(base_url: str, token: str, document_id: str, query: str) -> tuple[str, list[dict[str, Any]]]:
    """Ask one question and collect the streamed answer plus its citations.

    Args:
        base_url: API base URL.
        token: Bearer token.
        document_id: The document to answer from.
        query: The question.

    Returns:
        The concatenated answer text and the citation list.
    """
    request = urllib.request.Request(  # noqa: S310 - operator-supplied base URL
        base_url + "/v1/answer",
        method="POST",
        data=json.dumps({"document_id": document_id, "query": query}).encode(),
    )
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
        raw = response.read().decode("utf-8", "replace")

    tokens: list[str] = []
    citations: list[dict[str, Any]] = []
    current_event: str | None = None
    for line in raw.splitlines():
        if line.startswith("event: "):
            current_event = line[7:].strip()
            continue
        if not line.startswith("data: "):
            continue
        try:
            payload = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        if current_event == "token":
            tokens.append(str(payload.get("token", "")))
        elif current_event == "final":
            citations = list(payload.get("citations") or payload.get("sources") or [])
        current_event = None
    return "".join(tokens), citations


def run(base_url: str, token: str) -> int:
    """Run the whole DOCX flow and report each stage.

    Args:
        base_url: API base URL.
        token: Bearer token.

    Returns:
        Process exit code (0 when every check passed).
    """
    checks = Checks()
    content = build_docx()
    print(f"Word fixture: {len(content):,} bytes")

    print("\n[1] upload + outline TOC")
    status, body = upload_docx(base_url, token, content)
    checks.check(status == 201, f"upload returns 201 (got {status})")
    if status != 201:
        print(json.dumps(body)[:400])
        return 1
    document_id = body["doc_id"]
    titles = [entry["title"] for entry in body.get("toc", [])]
    checks.check(
        titles == [title for _level, title, _paragraphs in _HANDBOOK_SECTIONS],
        f"every Word heading becomes a section (got {titles})",
    )
    checks.check(
        [entry["level"] for entry in body.get("toc", [])]
        == [level for level, _title, _paragraphs in _HANDBOOK_SECTIONS],
        "heading levels are preserved",
    )
    checks.check(
        body.get("ingest_status") == "indexed",
        f"document is indexed, not fallback-only (got {body.get('ingest_status')})",
    )
    checks.check(
        (body.get("qa_pairs_generated") or 0) > 0,
        f"Q&A dataset generated ({body.get('qa_pairs_generated')} pairs)",
    )

    print("\n[2] idempotent re-upload")
    status, body = upload_docx(base_url, token, content)
    checks.check(status == 200 and body.get("deduplicated") is True, "same bytes dedup to 200")

    print("\n[3] Q&A dataset")
    status, dataset = _call(base_url, token, "GET", f"/v1/documents/{document_id}/qa-dataset?limit=50")
    checks.check(status == 200, f"dataset readable (got {status})")
    pairs = dataset.get("data", [])
    checks.check(len(pairs) > 0, f"dataset holds pairs ({len(pairs)})")
    checks.check(
        any(pair.get("options") for pair in pairs),
        "dataset includes multiple-choice pairs for the quiz",
    )

    print("\n[4] quiz: start withholds answers, submit grades server-side")
    status, quiz = _call(
        base_url,
        token,
        "POST",
        f"/v1/documents/{document_id}/quiz",
        data=json.dumps({"count": 5}).encode(),
        headers={"Content-Type": "application/json"},
    )
    checks.check(status == 201, f"quiz starts (got {status})")
    questions = quiz.get("questions", [])
    checks.check(len(questions) > 0, f"questions served ({len(questions)})")
    leaked = [
        question
        for question in questions
        if "answer_index" in question or "correct" in question or "answer" in question
    ]
    checks.check(not leaked, "start payload never contains the answers")
    checks.check(
        all(0 < len(question.get("options", [])) <= _QUIZ_CHOICES for question in questions),
        "each question offers at most four options",
    )
    if questions:
        answers = [{"question_id": question["question_id"], "choice": 0} for question in questions]
        status, result = _call(
            base_url,
            token,
            "POST",
            f"/v1/documents/{document_id}/quiz/{quiz['session_id']}/submit",
            data=json.dumps({"answers": answers}).encode(),
            headers={"Content-Type": "application/json"},
        )
        checks.check(status == 200, f"submit grades the attempt (got {status})")
        checks.check(result.get("total") == len(questions), "all answers are graded")
        cited = [item for item in result.get("results", []) if item.get("citation")]
        checks.check(len(cited) == len(questions), "every graded answer carries a citation")
        if cited:
            citation = cited[0]["citation"]
            checks.check(
                bool(citation.get("title")),
                f"citation names a real Word section ({citation.get('title')})",
            )

    print("\n[5] grounded answer over the Word document")
    answer, citations = stream_answer(
        base_url,
        token,
        document_id,
        "What is the standard mileage reimbursement rate for business travel?",
    )
    checks.check(len(answer) > 0, f"answer text streamed ({len(answer)} chars)")
    checks.check("0.42" in answer, "answer quotes the document's own fact (0.42 USD/km)")
    checks.check(len(citations) > 0, f"answer cites its sources ({len(citations)})")

    print()
    if checks.failures:
        print(f"FAILED ({len(checks.failures)} problem(s)):")
        for failure in checks.failures:
            print(f"  - {failure}")
        return 1
    print("Word (.docx) flow: all checks passed")
    return 0


def main() -> int:
    """CLI entry point.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8026", help="API base URL")
    parser.add_argument(
        "--stack-json",
        default="e2e/.local/stack.json",
        help="stack state written by e2e/local_stack.py (holds the JWT secret)",
    )
    parser.add_argument("--tenant-id", default="tenant-prodtest", help="tenant to act as")
    arguments = parser.parse_args()

    stack_path = Path(arguments.stack_json)
    if not stack_path.is_file():
        print(f"missing stack state at {stack_path}; start the stack first")
        return 1
    stack = json.loads(stack_path.read_text(encoding="utf-8"))
    token = mint_token(stack, arguments.tenant_id)
    return run(arguments.base_url, token)


if __name__ == "__main__":
    raise SystemExit(main())
