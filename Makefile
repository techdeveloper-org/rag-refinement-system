# Developer task runner for the RAG Refinement System.

.PHONY: install lint type test up down e2e e2e-local e2e-fixtures

install:
	pip install ".[dev]"

lint:
	ruff check backend ingestion tests

type:
	mypy backend ingestion

test:
	pytest -q

up:
	docker compose up -d --build

down:
	docker compose down

# Live end-to-end verification (see docs/phase_outputs/A0_fullstack_completion_sprint.md).
e2e:
	python e2e/run_e2e.py

# Zero-dependency stack (SQLite + embedded Qdrant + offline providers), then verify.
e2e-local:
	python e2e/local_stack.py start
	python e2e/run_e2e.py

# Fetch + hash-verify the real-PDF corpus used by e2e/run_eval.py.
e2e-fixtures:
	python e2e/fetch_fixtures.py

# ---------------------------------------------------------------------------
# Real-document benchmark (the "web-data testing system"). See
# docs/saas/RUN_BENCHMARK.md. Corpus files are downloaded to .cache/corpus and
# are never committed; the manifest pins URL + licence + SHA-256.
# ---------------------------------------------------------------------------
corpus:
	python -m e2e.corpus.build_manifest 2>/dev/null || python e2e/corpus/build_manifest.py
	python -m benchmark.fetch --pin

benchmark:
	python -m benchmark.runner --split heldout --out docs/saas/evidence/benchmark

benchmark-quick:
	python -m benchmark.runner --split dev --limit 10 --out docs/saas/evidence/benchmark-quick

benchmark-all:
	python -m benchmark.runner --split all --out docs/saas/evidence/benchmark-all
