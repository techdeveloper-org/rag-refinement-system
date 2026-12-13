"""Provider smoke test: prove a REAL model answers before benchmarking it.

One routing call and one generation call, against a small in-memory document, using
the shipped adapters (``OpenAICompatChatLLM`` for both) so the latency, tokens and
cost this script prints are the numbers the product actually incurs. The endpoint's
``/models`` list is fetched first and printed, so the model ids are evidence rather
than a guess, and an id the endpoint does not list is a hard failure.

Usage::

    # OpenAI-compatible endpoint (DeepSeek, vLLM, Ollama, ...)
    export OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1
    export OPENAI_COMPAT_API_KEY=...            # never committed, never logged
    python scripts/provider_smoke.py

    # validate configuration without spending money
    python scripts/provider_smoke.py --dry-run

Exit codes: 0 success, 2 blocked (no credentials), 1 failure.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
# The smoke test writes its own machine log, so a run in any sprint lands in that
# sprint's evidence folder instead of appending rows to a previous sprint's
# hand-written log.
COST_LOG = ROOT / "docs/saas/evidence/sprint3/02_real_baseline_dev/provider_smoke_cost_rows.md"
EVIDENCE = ROOT / "docs/saas/evidence/sprint3/02_real_baseline_dev"

#: The environment variable names this script reads. They are the names declared in
#: ``backend/app/settings.py`` and documented in ``.env.example``.
ENV_BASE_URL = "OPENAI_COMPAT_BASE_URL"
ENV_API_KEY = "OPENAI_COMPAT_API_KEY"  # pragma: allowlist secret - a variable NAME, not a value
ENV_ROUTER_MODEL = "ROUTER_MODEL"
ENV_GENERATION_MODEL = "GENERATION_MODEL"
ENV_EMBEDDING_PROVIDER = "EMBEDDING_PROVIDER"

SMOKE_TOC: list[dict[str, Any]] = [
    {
        "section_id": "001",
        "title": "Safety Notice",
        "page_start": 1,
        "page_end": 1,
        "level": 1,
        "summary": "Scoped safety notice and revision history.",
    },
    {
        "section_id": "002",
        "title": "2.3 Interest Rate Risk",
        "page_start": 2,
        "page_end": 3,
        "level": 2,
        "summary": "Interest rate risk limits, measurement and reporting cadence.",
    },
    {
        "section_id": "003",
        "title": "3. Annual Return Filing",
        "page_start": 4,
        "page_end": 6,
        "level": 2,
        "summary": "Prudential filing schedule, forms and deadlines.",
    },
]

SMOKE_QUERY = "What are the interest rate risk limits and how often are they reported?"
SMOKE_PASSAGE = (
    "[2.3 Interest Rate Risk pp. 2-3] The bank shall set interest rate risk limits "
    "as a share of net interest income and review them monthly. The risk committee "
    "reports breaches to the board quarterly."
)


def normalize_model_id(model: str) -> str:
    """Return a model id that can be compared across provider naming conventions.

    Gemini's OpenAI-compatible endpoint lists ids as ``models/gemini-2.5-flash`` but
    rejects that exact string in a chat request (404); it expects ``gemini-2.5-flash``.
    Comparing the ids without the ``models/`` prefix accepts either form while still
    refusing a model the endpoint never listed.

    Args:
        model: A model id from the environment or from ``GET /models``.

    Returns:
        The id without a leading ``models/`` prefix, lower-cased and stripped.
    """
    cleaned = model.strip()
    if cleaned.lower().startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned.lower()


def _require(name: str) -> str:
    """Return an environment variable or exit BLOCKED (exit code 2).

    Args:
        name: Environment variable name.

    Returns:
        The variable's value.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        print(
            f"BLOCKED: {name} is not set. A real-model measurement cannot run.\n"
            "  Export it in the shell (never write it to a file in the repository):\n"
            f"    export {ENV_BASE_URL}=https://<host>/v1\n"
            f"    export {ENV_API_KEY}=<key>",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return value


async def _list_models(base_url: str, api_key: str) -> list[str]:
    """Fetch the endpoint's model ids (``GET {base_url}/models``).

    Args:
        base_url: Provider base URL ending in ``/v1`` (or the vendor's equivalent).
        api_key: Bearer token.

    Returns:
        Sorted model ids the endpoint reports.

    Raises:
        SystemExit: When the endpoint is unreachable or does not expose ``/models``.
    """
    import httpx

    url = base_url.rstrip("/") + "/models"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
            response.raise_for_status()
            payload = json.loads(response.text)
    except (httpx.HTTPError, ValueError) as exc:
        print(f"FAIL: GET {url} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    ids = sorted(
        str(entry.get("id"))
        for entry in payload.get("data", [])
        if isinstance(entry, dict) and entry.get("id")
    )
    if not ids:
        print(f"FAIL: {url} listed no models", file=sys.stderr)
        raise SystemExit(1)
    return ids


async def _probe_embeddings(base_url: str, api_key: str, model: str) -> tuple[bool, str]:
    """Check whether the endpoint serves embeddings at all.

    Args:
        base_url: Provider base URL.
        api_key: Bearer token.
        model: Embedding model id to try.

    Returns:
        ``(available, detail)``.
    """
    import httpx

    url = base_url.rstrip("/") + "/embeddings"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "input": ["smoke test"]},
            )
        if response.status_code == 200:
            vectors = response.json().get("data", [])
            dimension = len(vectors[0].get("embedding", [])) if vectors else 0
            return True, f"HTTP 200, dimension={dimension}"
        return False, f"HTTP {response.status_code}"
    except httpx.HTTPError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Cost one call from the repository price table (raises on unknown models).

    Args:
        model: Model id.
        input_tokens: Prompt tokens.
        output_tokens: Completion tokens.

    Returns:
        Cost in USD.
    """
    from backend.app.providers.base import TokenUsage
    from backend.app.providers.pricing import get_price_table

    usage = TokenUsage(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        provider="openai_compat",
    )
    return get_price_table().cost(usage).usd


async def _routing_call(model: str, base_url: str, api_key: str) -> dict[str, Any]:
    """Make ONE routing call through the shipped router prompt + adapter."""
    from router.prompts import build_router_messages

    from backend.app.providers.openai_compat import OpenAICompatChatLLM

    llm = OpenAICompatChatLLM(
        model=model, base_url=base_url, api_key=api_key, max_tokens=512, temperature=0.0
    )
    allowed = [str(entry["section_id"]) for entry in SMOKE_TOC]
    system, messages = build_router_messages(SMOKE_QUERY, SMOKE_TOC, allowed, json.dumps(SMOKE_TOC))
    started = time.perf_counter()
    reply = await llm.complete_with_usage(system, messages)
    latency_ms = (time.perf_counter() - started) * 1000
    return {
        "latency_ms": round(latency_ms, 1),
        "input_tokens": reply.usage.input_tokens,
        "output_tokens": reply.usage.output_tokens,
        "cost_usd": _cost_usd(
            reply.usage.model, reply.usage.input_tokens, reply.usage.output_tokens
        ),
        "reply_head": reply.text[:400],
    }


async def _generation_call(model: str, base_url: str, api_key: str) -> dict[str, Any]:
    """Make ONE grounded generation call through the shipped generation adapter."""
    from backend.app.api.interfaces import RoutedSection
    from backend.app.providers.openai_compat import OpenAICompatChatLLM

    llm = OpenAICompatChatLLM(
        model=model, base_url=base_url, api_key=api_key, max_tokens=300, temperature=0.0
    )
    section = RoutedSection(
        section_id="002",
        title="2.3 Interest Rate Risk",
        page_start=2,
        page_end=3,
        confidence=0.9,
        document_id="smoke-doc",
        context=SMOKE_PASSAGE,
    )
    started = time.perf_counter()
    fragments = [chunk async for chunk in llm.stream_answer(SMOKE_QUERY, [section])]
    latency_ms = (time.perf_counter() - started) * 1000
    text = "".join(fragments).strip()
    # stream_answer yields text only; re-run the same prompt once to read usage.
    from router.prompts import build_generation_prompt

    system, messages = build_generation_prompt(SMOKE_QUERY, [SMOKE_PASSAGE])
    reply = await llm.complete_with_usage(system, messages)
    return {
        "latency_ms": round(latency_ms, 1),
        "input_tokens": reply.usage.input_tokens,
        "output_tokens": reply.usage.output_tokens,
        "cost_usd": _cost_usd(
            reply.usage.model, reply.usage.input_tokens, reply.usage.output_tokens
        ),
        "answer": text,
    }


def _append_cost_log(rows: list[dict[str, Any]], triple: dict[str, str]) -> None:
    """Append this run to COST_LOG.md (creating the table on first use)."""
    COST_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not COST_LOG.exists():
        COST_LOG.write_text(
            "# Provider smoke — machine cost log\n\n"
            "One row per provider call made by `scripts/provider_smoke.py`. The\n"
            "authoritative spend record is `docs/saas/evidence/sprint3/COST_LOG.md`;\n"
            "prices come from `config/model_prices.yaml`, so a model missing from\n"
            "that table shows the conservative default (today: Gemini free tier).\n\n"
            "| step | run | router model | generation model | embedder | calls | "
            "input tok | output tok | cost USD | cumulative USD |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n",
            encoding="utf-8",
        )
    total_previous = _cumulative_usd()
    total = total_previous + sum(row["cost_usd"] for row in rows)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = []
    for row in rows:
        lines.append(
            f"| 03 | provider_smoke {stamp} | {triple['router_model']} | "
            f"{triple['generation_model']} | {triple['embedder']} | 1 | "
            f"{row['input_tokens']} | {row['output_tokens']} | "
            f"{row['cost_usd']:.6f} | {total:.6f} |"
        )
    with COST_LOG.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"\ncost log: {COST_LOG.relative_to(ROOT)} (cumulative USD {total:.6f} of 15.00)")


def _cumulative_usd() -> float:
    """Sum the cost column of an existing COST_LOG.md (0.0 when absent)."""
    if not COST_LOG.exists():
        return 0.0
    total = 0.0
    for line in COST_LOG.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 10 and cells[0] == "03":
            try:
                total = max(total, float(cells[-1]))
            except ValueError:
                continue
    return total


async def main(dry_run: bool = False) -> int:
    """Run the smoke test.

    Args:
        dry_run: Validate configuration only; make no network calls.

    Returns:
        Process exit code.
    """
    base_url = os.environ.get(ENV_BASE_URL, "").strip()
    api_key = os.environ.get(ENV_API_KEY, "").strip()
    router_model = os.environ.get(ENV_ROUTER_MODEL, "").strip()
    generation_model = os.environ.get(ENV_GENERATION_MODEL, "").strip()
    embedder = os.environ.get(ENV_EMBEDDING_PROVIDER, "unset").strip()

    print("provider triple (must be printed at the top of every report)")
    print(f"  router_model:     {router_model or '<unset>'}")
    print(f"  generation_model: {generation_model or '<unset>'}")
    print(f"  embedder:         {embedder}")
    print(f"  base_url:         {base_url or '<unset>'}")
    print()

    if dry_run:
        missing = [
            name
            for name, value in (
                (ENV_BASE_URL, base_url),
                (ENV_API_KEY, api_key),
                (ENV_ROUTER_MODEL, router_model),
                (ENV_GENERATION_MODEL, generation_model),
            )
            if not value
        ]
        if missing:
            print("dry-run: missing " + ", ".join(missing))
        else:
            print("dry-run: configuration complete")
        return 0 if not missing else 2

    _require(ENV_API_KEY)
    base_url = _require(ENV_BASE_URL)

    ids = await _list_models(base_url, api_key)
    print(f"{base_url}/models → {ids}")
    normalized_ids = {normalize_model_id(model_id) for model_id in ids}
    for label, model in (("ROUTER_MODEL", router_model), ("GENERATION_MODEL", generation_model)):
        if not model:
            print(f"SWITCH IT: set {label} to one of {ids}", file=sys.stderr)
            return 1
        if normalize_model_id(model) not in normalized_ids:
            print(
                f"SWITCH IT: {label}={model} is not listed by the endpoint {ids}",
                file=sys.stderr,
            )
            return 1
    embedding_model = next((i for i in ids if "embed" in i.lower()), ids[0])
    embeddings_ok, embeddings_detail = await _probe_embeddings(base_url, api_key, embedding_model)
    print(f"embeddings: {embeddings_ok} ({embeddings_detail}) via model {embedding_model}")
    actual_embedder = (
        f"openai_compat:{embedding_model}" if embeddings_ok else f"offline hashing ({embedder})"
    )

    started = time.perf_counter()
    routing = await _routing_call(router_model, base_url, api_key)
    generation = await _generation_call(generation_model, base_url, api_key)
    wall_ms = (time.perf_counter() - started) * 1000

    print("\nrouting call")
    print(f"  latency: {routing['latency_ms']} ms")
    print(f"  tokens:  in={routing['input_tokens']} out={routing['output_tokens']}")
    print(f"  cost:    USD {routing['cost_usd']:.6f}")
    print(f"  reply:   {routing['reply_head']!r}")
    print("\ngeneration call")
    print(f"  latency: {generation['latency_ms']} ms")
    print(f"  tokens:  in={generation['input_tokens']} out={generation['output_tokens']}")
    print(f"  cost:    USD {generation['cost_usd']:.6f}")
    print(f"  answer:  {generation['answer'][:300]!r}")
    print(f"\ntotal wall time: {wall_ms:.0f} ms")

    triple = {
        "router_model": router_model,
        "generation_model": generation_model,
        "embedder": actual_embedder,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "smoke_result.json").write_text(
        json.dumps(
            {
                "triple": triple,
                "models_listed": ids,
                "embeddings": {"available": embeddings_ok, "detail": embeddings_detail},
                "routing": routing,
                "generation": generation,
                "wall_ms": round(wall_ms, 1),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    _append_cost_log([routing, generation], triple)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="validate configuration only")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.dry_run)))
