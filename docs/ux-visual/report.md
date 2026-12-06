# UX Visual — RAG Refinement System (STORY-040 refresh)

Scope: whole SPA (sign-in, library, document view, chat) at desktop viewport.
Vision reads were unavailable this run (HTTP 403), so findings rely on DOM
measurements (layout-audit) and interactive snapshots; hierarchy judgments below
are design-intent statements, not vision-verified.

## What changed (implemented clusters)

| Cluster | Decision | Why it won | Verified |
|---|---|---|---|
| Ambient brand surface | Body sits on a fixed soft brand gradient (`--gradient-hero`); frosted sticky header; gradient logo mark | One continuous product feel across screens with zero layout change; cheapest fix, biggest perceived-quality lift | layout-audit: no overlaps, no dead space, no off-screen primaries |
| Sign-in split hero | Two-panel hero: gradient brand story + elevated credential card; segmented credential tabs | First-run users see what the product does before they authenticate; collapses to one column on mobile | Snapshot: full flow reachable; contrast fixes applied |
| Gradient primary actions | Primary buttons + upload CTA use `--gradient-brand` with elevation | Single focal action per surface; consistent across Dropzone/Chat/Sign-in | lint + vitest green (69/69) |
| Library cards | White cards on the ambient surface, hover lift, Q&A badge (`N Q&A pairs`) | Cards read as objects on a desk instead of grey-on-grey; Q&A count is the new sellable signal | typecheck + tests green |
| Study set panel (new) | `QaDatasetPanel`: headline `N Q&A` stat, page-ordered pairs, expand/collapse | Makes the generated dataset visible — the feature users pay for | Live run: 21 pairs rendered; "Show all" works |
| Contrast fixes | `--color-teal` darkened to #0B6B62 (3.65 → ~5.5:1); separator made `aria-hidden` | Audit-found low-contrast text | layout-audit re-run clean for teal |

## Audit results (layout-audit.js, 1264x625)

- sign-in: 0 overlaps, 0 small targets (sr-only skip link excluded by design), 0 low contrast, 0 dead space.
- document view: 0 overlaps, 0 offscreen primaries; page scroll only after intentionally expanding all 21 pairs (content page, acceptable).
- chat: answer renders with citations + routing confidence; streaming caret visible.

## Deferred

- Mobile/tablet viewport sweep (390x844, 768x1024) — no agent-browser visual reads available this run; DOM audits only.
- MessageBubble/CitationCard micro-polish beyond color/depth tokens.

## Excellent as is

- TOC sidebar tree semantics (treeitem roles) — kept untouched.
- Chat explainability panel + confidence meter structure.
- GIGW skip-link and focus-ring system.
