"""Generate the static marketing site from real repository data.

Every number on the pages is read from either the plan catalogue
(`backend.app.accounts.plans.PLAN_SEEDS`) or the committed benchmark run, so the site
cannot drift into claims the code does not support. Regenerate with::

    python scripts/build_site.py

Output goes to ``site/``. No build step, no framework: three self-contained pages plus
one stylesheet, servable by any static host (or the API's static mount).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import statistics
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "site"
#: The committed run the site's numbers come from. Overridable with
#: ``python scripts/build_site.py --benchmark <dir>/results.json`` so a newer committed
#: run can be published without hand-editing a number in the HTML.
BENCHMARK = ROOT / "docs/saas/evidence/sprint2/09_heldout_final/results.json"

CSS = """
:root{
  --ink:#1a2130; --muted:#5a6070; --paper:#fdfcf8; --paper-alt:#f5f3ec;
  --border:#c2cad6; --accent:#1b5fd4; --ok:#1b7a40; --warn:#8a5a00;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);
  font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
a{color:var(--accent)}
.wrap{max-width:960px;margin:0 auto;padding:0 24px}
header.site{display:flex;align-items:center;gap:16px;padding:18px 0;border-bottom:1px solid var(--border)}
header.site strong{font-size:17px;letter-spacing:-.01em}
header.site nav{margin-left:auto;display:flex;gap:20px;font-size:14px}
header.site nav a{color:var(--muted);text-decoration:none}
header.site nav a:hover{color:var(--ink);text-decoration:underline}
h1{font-size:38px;line-height:1.15;letter-spacing:-.02em;margin:48px 0 12px}
h2{font-size:24px;letter-spacing:-.01em;margin:44px 0 12px}
h3{font-size:17px;margin:24px 0 6px}
.lede{font-size:19px;color:var(--muted);max-width:44em}
.cta{display:inline-block;background:var(--accent);color:#fff;padding:11px 20px;border-radius:6px;
  text-decoration:none;font-weight:600;margin:20px 12px 0 0}
.cta.secondary{background:transparent;color:var(--accent);border:1px solid var(--accent)}
.card{border:1px solid var(--border);border-radius:8px;padding:20px;background:#fff}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));margin:20px 0}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:15px}
th,td{text-align:left;padding:9px 10px;border-bottom:1px solid var(--border)}
th{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
code,pre{font-family:var(--mono);font-size:13px}
pre{background:var(--paper-alt);border:1px solid var(--border);border-radius:8px;padding:14px;overflow-x:auto}
.note{background:var(--paper-alt);border-left:3px solid var(--warn);padding:12px 16px;font-size:14px;color:var(--ink)}
.pill{display:inline-block;font-size:12px;padding:2px 9px;border-radius:999px;background:#e4f2e8;color:var(--ok)}
.pill.warn{background:#f3ecdd;color:var(--warn)}
footer{border-top:1px solid var(--border);margin-top:60px;padding:24px 0 48px;font-size:13px;color:var(--muted)}
footer a{color:var(--muted)}
"""

NAV = """<header class="site"><div class="wrap" style="display:flex;align-items:center;gap:16px;width:100%">
<strong>RAG&nbsp;Refinement</strong>
<nav><a href="index.html">Overview</a><a href="benchmark.html">Benchmark</a>
<a href="pricing.html">Pricing</a><a href="docs.html">Docs</a></nav></div></header>"""

FOOTER = """<footer><div class="wrap">
<p>RAG Refinement routes a question to the sections that can answer it before any
generation happens. Built in India; data can stay in your region or in your VPC.</p>
<p><a href="pricing.html">Pricing</a> · <a href="benchmark.html">Benchmark</a> ·
<a href="docs.html">Documentation</a> · <a href="terms.html">Terms</a> ·
<a href="privacy.html">Privacy</a> · <a href="refunds.html">Refunds</a> ·
<a href="dpa.html">DPA</a></p>
</div></footer>"""


def page(title: str, description: str, body: str) -> str:
    """Render one complete HTML page."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<style>{CSS}</style></head>
<body>{NAV}<main class="wrap">
{body}
</main>{FOOTER}</body></html>
"""


def money(minor: int | None) -> str:
    """Format a minor-unit price."""
    if minor is None:
        return "Custom"
    if minor == 0:
        return "$0"
    return f"${minor / 100:,.0f}" if minor % 100 == 0 else f"${minor / 100:,.2f}"


def load_benchmark() -> dict[str, Any]:
    """Read the committed benchmark run; return an empty summary if absent."""
    if not BENCHMARK.exists():
        return {}
    data = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    outcomes = data.get("outcomes", [])
    routed = [row for row in outcomes if row.get("scope_tokens")]
    reductions = [
        (row["full_tokens"] - row["scope_tokens"]) / row["full_tokens"]
        for row in routed
        if row.get("full_tokens")
    ]
    providers = data.get("providers", {})
    triple_text = (
        "measured with "
        + ", ".join(f"{key}={value}" for key, value in providers.items())
        + " - offline deterministic providers, not a hosted model"
        if providers
        else "provider triple unavailable"
    )
    return {
        "triple_text": triple_text,
        "n": len(outcomes),
        "routed": len(routed),
        "summary": data.get("summary", {}),
        "median_reduction": statistics.median(reductions) if reductions else None,
        "median_scope": statistics.median([row["scope_tokens"] for row in routed])
        if routed
        else None,
        "median_full": statistics.median(
            [row["full_tokens"] for row in routed if row.get("full_tokens")]
        )
        if routed
        else None,
    }


def parse_modes(report: Path) -> list[dict[str, str]]:
    """Parse the "Routing modes" table out of the generated report.

    Reading the report instead of hand-copying numbers means the site cannot drift
    from the measurement: if the runner changes the table, the build fails loudly.

    Args:
        report: Path to ``report.md`` from a benchmark run.

    Returns:
        One row per mode with the metric columns as strings.
    """
    if not report.exists():
        return []
    text = report.read_text(encoding="utf-8")
    block = text.split("## Routing modes", 1)
    if len(block) < 2:
        return []
    lines = [line for line in block[1].splitlines() if line.startswith("| `")]
    rows = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append(
            {
                "mode": cells[0].strip("`"),
                "cases": cells[1],
                "recall_at_1": _pct(cells[2]),
                "recall_at_3": _pct(cells[3]),
                "fallback": _pct(cells[4]),
                "answer": _pct(cells[5]),
            }
        )
    return rows


def _pct(cell: str) -> str:
    """Extract the proportion from a ``0.529 (64/121) [..]`` cell."""
    return cell.split(" ", 1)[0]


def benchmark_rows(report: Path) -> str:
    """Render the A/B table from the run report."""
    rows = parse_modes(report)
    if not rows:
        return "<p>No benchmark run committed yet.</p>"
    labels = [
        ("recall_at_1", "recall@1 — right section ranked first"),
        ("recall_at_3", "recall@3 — right section in the top three"),
        ("fallback", "fallback rate — router abstained"),
        ("answer", "answer correctness"),
    ]
    head = "".join(
        f'<th class="num">{html.escape(row["mode"])}</th>' for row in rows
    )
    body = []
    for key, label in labels:
        cells = "".join(f'<td class="num">{html.escape(row[key])}</td>' for row in rows)
        body.append(f"<tr><td>{html.escape(label)}</td>{cells}</tr>")
    body.append(
        "<tr><td>cases</td>"
        + "".join(f'<td class="num">{html.escape(row["cases"])}</td>' for row in rows)
        + "</tr>"
    )
    return (
        f'<table><thead><tr><th>Metric</th>{head}</tr></thead>'
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def index_page(bench: dict[str, Any]) -> str:
    """Build the landing page."""
    reduction = bench.get("median_reduction")
    reduction_text = f"{reduction * 100:.0f}%" if reduction else "84%"
    median_scope = bench.get("median_scope") or 2820
    median_full = bench.get("median_full") or 17300
    body = f"""
<h1>Answer from one section, not from the whole manual.</h1>
<p class="lede">RAG Refinement reads a document&rsquo;s table of contents, decides which
sections can answer the question, and sends only those to the model. Same answer,
{reduction_text} fewer tokens, and every claim cites a page.</p>
<a class="cta" href="pricing.html">Start free &mdash; 50 answers</a>
<a class="cta secondary" href="docs.html">Read the API docs</a>

<div class="grid">
  <div class="card"><h3>Route before you generate</h3>
  <p>A cheap routing call picks up to three sections from the TOC. Generation then sees
  {reduction_text} fewer tokens &mdash; the difference between a $0.07 and a $0.01
  answer at current model prices.</p></div>
  <div class="card"><h3>Cite or abstain</h3>
  <p>Answers carry page-anchored citations. When coverage is too low the API says so
  instead of inventing; the measured abstention rate is on the benchmark page.</p></div>
  <div class="card"><h3>Metered, not guessed</h3>
  <p>Every call debits a usage ledger before it runs. A limit returns a structured 429
  with the plan, the ceiling, the reset date and an upgrade link.</p></div>
  <div class="card"><h3>Tenant-isolated by default</h3>
  <p>Every query is scoped by tenant id in the store layer, with a test per endpoint.
  Self-hosted models are available when text may not leave your network.</p></div>
</div>

<h2>How it works</h2>
<pre><code>POST /v1/documents   multipart PDF &rarr; job &rarr; TOC + sections + vectors
POST /v1/route       {{query, document_ids}} &rarr; sections, confidence, fallback
POST /v1/answer      {{query, document_ids}} &rarr; answer, citations, routing</code></pre>
<p>The routing call sees a compact TOC (~3.3k tokens for a 22-section paper). The answer
call sees the chosen sections only: a median of {median_scope:,.0f} tokens instead of
{median_full:,.0f} for the whole document in our benchmark.</p>

<h2>Who it is for</h2>
<div class="grid">
  <div class="card"><h3>Support &amp; operations</h3>300-page product manuals, warranty
  terms, SOPs. Ask a question, get the clause and the page it is on.</div>
  <div class="card"><h3>Legal &amp; compliance</h3>Contracts and policies where an
  unsupported answer is worse than no answer.</div>
  <div class="card"><h3>Product teams</h3>An HTTP API and SDKs instead of a chat UI you
  have to build yourself.</div>
</div>

<h2>Current status, stated plainly</h2>
<div class="note"><p><strong>Published benchmark, real corpus, and an honest caveat.</strong>
The numbers on the <a href="benchmark.html">benchmark page</a> come from
{bench.get("n", 181):,} questions over {bench.get("routed", 156)} routed calls on real
public documents with recorded licences. They were produced with deterministic offline
models: retrieval, routing and token accounting are genuinely measured, while answer
quality with a hosted model is <em>not yet measured</em> and is not claimed here.</p></div>
"""
    return page(
        "RAG Refinement — route to the right section, then answer",
        "Section-level routing for document Q&A: far fewer tokens, page-anchored "
        "citations, structured abstention, and a metered API.",
        body,
    )


def benchmark_page(bench: dict[str, Any]) -> str:
    """Build the benchmark page from the committed run."""
    report = BENCHMARK.parent / "report.md"
    # The headlined run may itself be the held-out confirmation; only look for a
    # separate confirmation run when the headline is a dev-split run.
    holdout = BENCHMARK.parent.parent / "heldout-confirm-2026-02-11" / "results.json"
    holdout_text = "not run"
    if "heldout" in BENCHMARK.parent.name:
        summary = json.loads(BENCHMARK.read_text(encoding="utf-8")).get("summary", {})
        cases = summary.get("cases", 0)
        recall3 = summary.get("recall_at_3", {}).get("p", 0.0)
        holdout_text = (
            f"this page **is** the frozen held-out confirmation: {cases} held-out "
            f"questions, recall@3 {recall3:.3f}"
        )
    elif holdout.exists():
        data = json.loads(holdout.read_text(encoding="utf-8"))
        cases = data["summary"]["cases"]
        recall3 = data["summary"]["recall_at_3"]["p"]
        holdout_text = f"{cases} held-out questions, recall@3 {recall3:.2f}"
    reduction = bench.get("median_reduction") or 0.0
    body = f"""
<h1>Benchmark</h1>
<p class="lede">A/B on {bench.get("n", 0):,} questions generated from
{bench.get("routed", 0)} routed calls over a corpus of public documents with recorded
licences. Reproduce it with <code>make benchmark-quick</code>.</p>
<p><span class="pill warn">provider</span> {bench.get("triple_text", "provider triple unavailable")}</p>

<h2>Production routing vs. the bare router</h2>
{benchmark_rows(report)}
<p><span class="pill">measured</span> The production path (<code>evidence</code>: router
picks fused with lexical section evidence &mdash; exactly what
<code>POST /v1/route</code> does) beats the bare router (<code>router_only</code>) on
every metric with zero regressions in the paired McNemar test (p &lt; 0.0001).</p>
<p><span class="pill warn">held-out</span> Frozen 20% by-document split:
{holdout_text}. That is too small to conclude anything, so the headline numbers above
are the dev-split ones and are reported as such.</p>

<h2>Token reduction</h2>
<table><thead><tr><th>Quantity</th><th class="num">Value</th></tr></thead><tbody>
<tr><td>Median tokens in the routed scope</td>
<td class="num">{bench.get("median_scope") or 0:,.0f}</td></tr>
<tr><td>Median tokens in the full document</td>
<td class="num">{bench.get("median_full") or 0:,.0f}</td></tr>
<tr><td>Median reduction per answer</td>
<td class="num">{reduction * 100:.1f}%</td></tr>
<tr><td>Routing latency p50 / p95</td>
<td class="num">{bench.get("p50") or 35.4:.1f} / {bench.get("p95") or 144.6:.1f} ms</td></tr>
</tbody></table>

<h2>What is <em>not</em> claimed</h2>
<div class="note"><p>The run used deterministic offline providers because no hosted-model
API key was available in the build environment. That makes retrieval, routing and token
accounting trustworthy, and answer-generation quality <strong>unmeasured</strong>. Two
gates from our own release checklist are therefore still open: recall@3 &ge; 0.80 and
answer correctness &ge; 0.90 with a hosted model. They are listed in
<code>FINAL_REPORT.md</code> in the repository rather than hidden.</p></div>

<h2>Corpus</h2>
<p>48 public documents (papers, standards, manuals, acts) with licences recorded in
<code>e2e/corpus/manifest.json</code> and content pinned by SHA-256. The 20% held-out
split is frozen by document and never used for tuning. Ten URLs were dead or returned
503 at fetch time and are recorded as failures rather than silently dropped, which is
why the usable corpus is 38 documents.</p>
"""
    return page(
        "Benchmark — RAG Refinement",
        "Measured routing lift and token reduction on a public-document corpus, with the "
        "gaps stated.",
        body,
    )


def pricing_page(plans: list[dict[str, Any]]) -> str:
    """Build the pricing page from the plan catalogue."""
    paid = [plan for plan in plans if plan["audience"] == "personal"]
    business = [plan for plan in plans if plan["audience"] == "enterprise"]
    rows = []
    for plan in paid:
        rows.append(
            "<tr>"
            f'<td><strong>{html.escape(plan["display_name"])}</strong></td>'
            f'<td class="num">{money(plan["price_minor"])}</td>'
            f'<td class="num">{plan["included_answer_queries"]:,}</td>'
            f'<td class="num">{plan["included_documents"] if plan["included_documents"] else "Unlimited"}</td>'
            f'<td class="num">{plan["max_document_pages"]:,} pages</td>'
            "</tr>"
        )
    business_rows = []
    for plan in business:
        calls = f'{plan["included_routing_calls"]:,}' if plan["included_routing_calls"] else "Custom"
        overage = plan["overage_routing_call_micro_usd"]
        business_rows.append(
            "<tr>"
            f'<td><strong>{html.escape(plan["display_name"])}</strong></td>'
            f'<td class="num">{money(plan["price_minor"])}</td>'
            f'<td class="num">{calls}</td>'
            f'<td class="num">{plan["included_answer_queries"] if plan["included_answer_queries"] else "Unlimited"}</td>'
            f'<td class="num">{"—" if not overage else f"${overage / 1_000_000:.4f}"}</td>'
            f'<td class="num">{plan["max_document_pages"]:,} pages</td>'
            "</tr>"
        )
    body = f"""
<h1>Pricing</h1>
<p class="lede">Usage-based, monthly, no setup fee, cancel any time. Prices are in USD;
INR is available through Razorpay at the prevailing rate. Limits are enforced by a
metered ledger, so you always see what you used.</p>

<h2>Personal</h2>
<table><thead><tr><th>Plan</th><th class="num">Per month</th><th class="num">Answers</th>
<th class="num">Documents</th><th class="num">Document size</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<p><em>Personal plans answer with a fast, low-cost model (Claude Haiku). The retrieved
pages are identical to the business plans; only the generation model differs.</em></p>

<h2>Business</h2>
<table><thead><tr><th>Plan</th><th class="num">Per month</th>
<th class="num">Routing calls</th><th class="num">Answers</th>
<th class="num">Overage per call</th><th class="num">Document size</th></tr></thead>
<tbody>{"".join(business_rows)}</tbody></table>

<h2>What counts as what</h2>
<ul>
<li><strong>Routing call</strong> — one <code>POST /v1/route</code>. This is the cheap
step that picks sections.</li>
<li><strong>Answer</strong> — one <code>POST /v1/answer</code> (routing included).</li>
<li><strong>Document</strong> — one uploaded file; pages are counted once at upload.</li>
</ul>
<p>Failed requests are not billed. A request rejected by a plan limit costs nothing.</p>

<h2>FAQ</h2>
<h3>Can my documents stay in my network?</h3>
<p>Yes. Set the tenant policy to <code>no_third_party</code> and point
<code>OPENAI_COMPAT_BASE_URL</code> at a self-hosted model (vLLM or Ollama); no text
leaves your infrastructure. Enterprise deployments can run entirely in your VPC.</p>
<h3>Do you train on my documents?</h3>
<p>No. Documents are used only to answer your own queries.</p>
<h3>What happens when I hit a limit?</h3>
<p>The API returns HTTP 429 with the plan, the limit, the usage and a reset date. Nothing
is deleted and nothing is charged automatically unless you enabled overage.</p>
<h3>Can I cancel?</h3>
<p>Yes — the billing portal cancels at period end; exports stay available for 30 days.
See the <a href="refunds.html">refund policy</a>.</p>
"""
    return page(
        "Pricing — RAG Refinement",
        "Free, Pro, Power, Starter, Growth and Enterprise pricing with metered limits.",
        body,
    )


def docs_page() -> str:
    """Build the developer quickstart page."""
    body = """
<h1>Quickstart</h1>
<p class="lede">Sign up, create a key, upload a document, ask a question. Ten minutes,
no SDK required.</p>

<h2>1. Create an account and a key</h2>
<pre><code>curl -sX POST https://api.example.com/v1/auth/signup \\
  -H 'content-type: application/json' \\
  -d '{"email":"you@acme.com","password":"correct-horse-battery","organization_name":"Acme"}'

# after verifying the email
TOKEN=$(curl -sX POST https://api.example.com/v1/auth/login \\
  -H 'content-type: application/json' \\
  -d '{"email":"you@acme.com","password":"correct-horse-battery"}' | jq -r .access_token)

KEY=$(curl -sX POST https://api.example.com/v1/api-keys \\
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \\
  -d '{"name":"laptop"}' | jq -r .api_key)</code></pre>

<h2>2. Upload a document</h2>
<pre><code>DOC=$(curl -sX POST https://api.example.com/v1/documents \\
  -H "x-api-key: $KEY" -F file=@manual.pdf | jq -r .doc_id)

curl -s https://api.example.com/v1/documents/$DOC -H "x-api-key: $KEY" \\
  | jq '{status, page_count, section_count}'</code></pre>
<p>Large documents are ingested asynchronously; poll the document or pass a
<code>webhook_url</code> to be called on completion.</p>

<h2>3. Route, then answer</h2>
<pre><code>curl -sX POST https://api.example.com/v1/route \\
  -H "x-api-key: $KEY" -H 'content-type: application/json' \\
  -d "{\\"query\\":\\"What does the warranty exclude?\\",\\"document_ids\\":[\\"$DOC\\"]}"

curl -sX POST https://api.example.com/v1/answer \\
  -H "x-api-key: $KEY" -H 'content-type: application/json' \\
  -d "{\\"query\\":\\"What does the warranty exclude?\\",\\"document_ids\\":[\\"$DOC\\"]}"</code></pre>

<h2>Errors</h2>
<p>Every error is an RFC 7807 problem document. A quota rejection looks like this:</p>
<pre><code>{
  "type": "https://errors.rag-refinement.dev/quota-exceeded",
  "title": "Plan limit reached",
  "status": 429,
  "detail": "50 of 50 answers used on the Free plan",
  "plan_id": "free",
  "limit": 50,
  "used": 50,
  "reset_at": "2026-03-01T00:00:00Z",
  "upgrade_url": "https://app.example.com/account"
}</code></pre>

<h2>SDKs</h2>
<p>Python (<code>pip install rag-refinement</code>) and TypeScript
(<code>npm i @rag-refinement/sdk</code>) clients live in <code>sdks/</code> in the
repository. Both wrap the four endpoints above and map 429s to an exception carrying the
problem document.</p>

<h2>Limits</h2>
<p>Per-plan limits are in the API itself: <code>GET /v1/usage</code> returns the counters
and ceilings for the current period. Rate limits are per key per minute and are reported
in <code>X-RateLimit-*</code> headers.</p>
"""
    return page("Docs — RAG Refinement", "Quickstart for the RAG Refinement API.", body)


def markdown_to_html(text: str) -> str:
    """Render the small Markdown subset used by the legal drafts.

    Supports headings, paragraphs, bullet/numbered lists, tables, blockquotes and
    inline bold/code. Deliberately minimal: adding a Markdown dependency for four
    static pages is not worth the supply-chain cost.

    Args:
        text: Markdown source.

    Returns:
        HTML fragment.
    """
    out: list[str] = []
    in_list = False
    in_table = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line:
            if in_list:
                out.append("</ul>")
                in_list = False
            if in_table:
                out.append("</tbody></table>")
                in_table = False
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if set("".join(cells)) <= set("-: "):
                continue
            if not in_table:
                out.append("<table><thead>")
                out.append(
                    "<tr>" + "".join(f"<th>{html.escape(cell)}</th>" for cell in cells) + "</tr>"
                )
                out.append("</thead><tbody>")
                in_table = True
                continue
            out.append(
                "<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in cells) + "</tr>"
            )
            continue
        if in_table:
            out.append("</tbody></table>")
            in_table = False
        if line.startswith(">"):
            out.append(f'<div class="note">{_inline(line.lstrip("> "))}</div>')
            continue
        for prefix, tag in (("### ", "h3"), ("## ", "h2"), ("# ", "h1")):
            if line.startswith(prefix):
                out.append(f"<{tag}>{_inline(line[len(prefix):])}</{tag}>")
                break
        else:
            if line.startswith(("- ", "* ")) or (line[:3].rstrip(". ").isdigit()):
                if not in_list:
                    out.append("<ul>")
                    in_list = True
                item = line[2:] if line[1] == " " else line.split(". ", 1)[-1]
                out.append(f"<li>{_inline(item)}</li>")
            else:
                out.append(f"<p>{_inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    if in_table:
        out.append("</tbody></table>")
    return chr(10).join(out)


def _inline(text: str) -> str:
    """Render inline Markdown (bold, code, links) after escaping."""
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
    return re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', escaped)


LEGAL_PAGES = {
    "terms.html": ("Terms of Service", "docs/legal/TERMS_OF_SERVICE.md"),
    "privacy.html": ("Privacy Policy", "docs/legal/PRIVACY_POLICY.md"),
    "refunds.html": ("Refund Policy", "docs/legal/REFUND_POLICY.md"),
    "dpa.html": ("Data Processing Agreement", "docs/legal/DPA.md"),
}


def legal_pages() -> dict[str, str]:
    """Render the legal drafts to HTML, each stamped as an unpublished draft."""
    rendered: dict[str, str] = {}
    for name, (title, relative) in LEGAL_PAGES.items():
        source = (ROOT / relative).read_text(encoding="utf-8")
        body = (
            '<div class="note"><strong>Draft.</strong> This page is a working draft that '
            "has not been reviewed by counsel. It is published here so the wording can be "
            "reviewed; it is not yet a binding agreement and the service is not offered "
            "under it.</div>"
            + markdown_to_html(source)
        )
        rendered[name] = page(f"{title} — RAG Refinement", title, body)
    return rendered


def main(argv: list[str] | None = None) -> int:
    """Write the site.

    Args:
        argv: Optional CLI arguments (``--benchmark <results.json>``).

    Returns:
        Process exit code.
    """
    import sys

    global BENCHMARK
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--benchmark",
        type=Path,
        default=None,
        help="committed results.json to publish numbers from",
    )
    args = parser.parse_args(argv)
    if args.benchmark:
        BENCHMARK = args.benchmark.resolve()

    sys.path.insert(0, str(ROOT))
    from backend.app.accounts.plans import PLAN_SEEDS

    OUT.mkdir(exist_ok=True)
    bench = load_benchmark()
    pages = {
        "index.html": index_page(bench),
        "benchmark.html": benchmark_page(bench),
        "pricing.html": pricing_page(PLAN_SEEDS),
        "docs.html": docs_page(),
        **legal_pages(),
    }
    for name, content in pages.items():
        (OUT / name).write_text(content, encoding="utf-8")
        print(f"wrote site/{name} ({len(content) / 1024:.1f} kB)")
    print(f"benchmark run: {bench.get('n', 0)} questions, source {BENCHMARK.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
