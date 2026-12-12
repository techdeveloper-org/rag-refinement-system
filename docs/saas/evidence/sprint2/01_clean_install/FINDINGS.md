# STEP 1 — clean-install audit

## Reproduced failure (before the fix)

Command (fresh venv, runtime dependencies only):

```
python -m venv /tmp/clean_before
/tmp/clean_before/Scripts/python.exe -m pip install .
/tmp/clean_before/Scripts/python.exe -c "import backend.app.main; print('OK')"
```

Result: `INSTALL_EXIT=0`, `IMPORT_EXIT=1` — see `clean_venv_BEFORE.log`:

```
ModuleNotFoundError: No module named 'email_validator'
  File ".../pydantic/networks.py", line 1042, in import_email_validator
    raise ImportError("email-validator is not installed, run `pip install 'pydantic[email]'`") from e
ImportError: email-validator is not installed, run `pip install 'pydantic[email]'`
```

Cause: `backend/app/api/accounts.py` annotates request bodies with
`pydantic.EmailStr`; pydantic only accepts that annotation when
`email-validator` is importable, and it is pulled in by the `pydantic[email]`
extra, not by pydantic itself. The developer venv hid the bug because the
package happened to be installed there (2.3.0).

## Second bug found by the same method

`[tool.setuptools] packages` did not list `retrieval`, although
`backend/app/adapters/retrieval.py` (module level), `backend/app/adapters/router.py`
and `backend/app/api/routing.py` all import from it. A wheel built before the fix
therefore shipped `backend/`, `ingestion/`, `router/`, `db/` and left
`retrieval/` behind: the import would have failed with
`ModuleNotFoundError: No module named 'retrieval'` as soon as pydantic got past
the first error.

Verified on the built wheel:

```
$ python -m pip wheel --no-deps -w <tmp> .
$ python -c "..."   # inspect wheel
retrieval files: 6
['retrieval/fusion.py', 'retrieval/lexical.py', 'retrieval/query.py',
 'retrieval/rerank.py', 'retrieval/section_rerank.py', 'retrieval/stemmer.py']
Requires-Dist: pydantic[email]<3.0,>=2.6
```

## After the fix

`clean_venv_AFTER.log`: `INSTALL_EXIT=0`, `OK`, `IMPORT_EXIT=0`.

## Undeclared-import scan (`undeclared_import_scan_before.txt` / `..._after.txt`)

Script walks every `Import`/`ImportFrom` in `backend/ ingestion/ router/ db/ benchmark/`,
drops stdlib and first-party modules, and maps each remaining top-level module to
the distributions that provide it (`importlib.metadata.packages_distributions`).
Findings and disposition:

| module | where | disposition |
| --- | --- | --- |
| `email_validator` (via `pydantic.EmailStr`) | `backend/app/api/accounts.py` | **FIXED** — `pydantic[email]` in runtime deps |
| `retrieval` | `backend/app/adapters/retrieval.py`, `adapters/router.py`, `api/routing.py` | **FIXED** — added to `[tool.setuptools] packages` |
| `numpy` | `backend/app/adapters/retrieval.py` (lazy, local-Qdrant path) | **FIXED** — now declared explicitly instead of relying on qdrant-client's transitive dependency |
| `FlagEmbedding` | `ingestion/embedder.py` (lazy) | Declared as optional extra `local-embeddings`; the code raises a clear `RuntimeError` when absent, so a clean install still starts |
| `langgraph` | `router/graph.py` (guarded `try/except`) | Declared as optional extra `langgraph`; the router falls back to `async-pipeline` |
| `pytest` | `db/tests/*` | Test-only, already in the `dev` extra — no action |

No other undeclared runtime import exists in the shipped packages, so the
clean-venv import is now sufficient evidence that a customer install starts.
