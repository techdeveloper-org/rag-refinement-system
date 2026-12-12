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

# ---------------------------------------------------------------------------
# SaaS operations (ADR-0011). `make up` is the whole stack in one command.
# ---------------------------------------------------------------------------
COMPOSE = docker compose -f docker-compose.yml -f docker-compose.saas.yml

up:
	$(COMPOSE) up -d --build
	@echo "API:      http://127.0.0.1:8000"
	@echo "SPA:      http://127.0.0.1:4173"
	@echo "Next:     make smoke"

up-local:
	python e2e/local_stack.py start --fresh --port 8000

down:
	$(COMPOSE) down

down-local:
	python e2e/local_stack.py stop

logs:
	$(COMPOSE) logs -f --tail=100

migrate:
	python -m scripts.apply_migration --all

seed:
	python -c "from backend.app.accounts.plans import seed_plans; print('seeded', seed_plans(), 'plans')"

smoke:
	python e2e/saas/smoke_test.py --base-url $${BASE_URL:-http://127.0.0.1:8000}

acceptance:
	python e2e/saas/signup_to_quota.py --base-url $${BASE_URL:-http://127.0.0.1:8000}

worker-drain:
	python -m backend.worker --drain

load-test:
	python scripts/load_test.py --base-url $${BASE_URL:-http://127.0.0.1:8000}

backup-drill:
	python scripts/backup_restore_drill.py
