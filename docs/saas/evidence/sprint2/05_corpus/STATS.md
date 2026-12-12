# Benchmark corpus composition

## Documents

| Split | In manifest | Cached | Parsed with a TOC |
|---|---|---|---|
| dev | 105 | 98 | 90 |
| heldout | 27 | 25 | 24 |

## Targets

| Target | Required | Measured (heldout) | Verdict |
|---|---|---|---|
| held-out documents | >= 25 | 25 | PASS |
| held-out cases | >= 150 | 194 | PASS |
| unanswerable share | >= 10% | 24.7% | PASS |
| multi-section share | >= 15% | 1.0% | SHORTFALL |

## Cases by split

| Split | Cases |
|---|---|
| dev | 729 |
| heldout | 194 |

## Question types (heldout)

| Type | Count | Share |
|---|---|---|
| definition | 14 | 7.2% |
| factoid | 130 | 67.0% |
| multi-section | 2 | 1.0% |
| unanswerable | 48 | 24.7% |

## Question style (both splits)

| Split | Style | Count |
|---|---|---|
| dev | keyword | 729 |
| heldout | keyword | 194 |

## Domains (heldout)

| Domain | Docs | Cases |
|---|---|---|
| database | 4 | 32 |
| finance | 5 | 41 |
| legal | 2 | 17 |
| ml | 5 | 40 |
| networking | 2 | 16 |
| security | 3 | 24 |
| statistics | 3 | 24 |

## Documents cached but unusable (no TOC / parse error)

- `edge-onepage`: no toc
- `edge-scanned`: no toc
- `edge-encrypted`: ParseError: Document is password-protected and cannot be parsed. Provide the document password with the upload (pdf_pass
- `edge-garbage`: ParseError: File is not a readable PDF (corrupt, truncated or not PDF at all)
- `edge-injection`: no toc
- `arxiv-2012-11325v1`: no toc
- `arxiv-2012-11375v1`: no toc
- `arxiv-2012-13677v1`: no toc
- `arxiv-1905-00152v5`: no toc
