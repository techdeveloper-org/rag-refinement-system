"""Application settings sourced from the 12-factor environment.

All configuration is read from environment variables (or an optional local
``.env`` file in development) via pydantic-settings. No secret values are
defaulted here; provider keys resolve to ``None`` when unset so the process
starts in development without credentials, while readiness reporting still
reflects which dependencies are configured.
"""

from __future__ import annotations

import os
import warnings
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed view over the runtime environment.

    Attributes:
        app_name: Human-readable service name surfaced in probes and logs.
        app_version: Service version string reported by the liveness probe.
        database_url: Async PostgreSQL DSN (``postgresql+asyncpg://``) used by
            the async document store and readiness probe.
        database_sync_url: Synchronous PostgreSQL DSN
            (``postgresql+psycopg://``) used by the synchronous ingestion
            section store. Defaults to ``database_url`` when unset, which is
            safe if the URL already carries a sync driver scheme.
        qdrant_url: Qdrant base URL used by the readiness probe.
        readiness_timeout_seconds: Per-dependency probe timeout budget.
        max_upload_bytes: Maximum accepted upload body size in bytes; an upload
            exceeding this is rejected with 413 before the body is fully read
            (DoS guard, NFR-008). Defaults to 50 MiB.
        generation_max_tokens: Maximum number of tokens the generation model may
            produce per response. Defaults to 16 000.
        cors_allowed_origins: List of origins permitted by the CORS middleware.
            Defaults to ``["*"]`` (all origins) for development convenience;
            should be restricted to known front-end origins in production.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="rag-refinement-system")
    app_version: str = Field(default="0.1.0")
    app_env: Literal["development", "production"] = Field(
        default="development",
        alias="APP_ENV",
        description=(
            "Deployment posture. 'production' enables fail-fast startup checks: "
            "placeholder or weak JWT/API-key secrets are rejected, a wildcard "
            "CORS allow-list is rejected, and the interactive docs/OpenAPI are "
            "disabled."
        ),
    )

    database_url: str | None = Field(default=None, alias="DATABASE_URL")
    database_sync_url: str | None = Field(default=None, alias="DATABASE_SYNC_URL")
    qdrant_url: str | None = Field(default=None, alias="QDRANT_URL")
    qdrant_local_path: str | None = Field(
        default=None,
        alias="QDRANT_LOCAL_PATH",
        description=(
            "Directory for embedded (in-process) Qdrant storage. When set, the "
            "vector store runs locally with no Docker/Qdrant server - the "
            "zero-dependency development and CI mode."
        ),
    )

    readiness_timeout_seconds: float = Field(
        default=2.0, alias="READINESS_TIMEOUT_SECONDS"
    )

    jwt_secret: str | None = Field(default=None, alias="JWT_SECRET")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = Field(
        default="HS256",
        alias="JWT_ALGORITHM",
        description=(
            "JWT signing algorithm - restricted to HMAC-SHA variants"
            " to prevent alg:none bypass."
        ),
    )
    jwt_audience: str | None = Field(default=None, alias="JWT_AUDIENCE")
    jwt_issuer: str | None = Field(default=None, alias="JWT_ISSUER")

    api_key_salt: str | None = Field(default=None, alias="API_KEY_SALT")

    api_keys_seed: str | None = Field(
        default=None,
        alias="API_KEYS",
        description=(
            "Bootstrap enterprise API keys, comma-separated plaintext|tenant|subject "
            'entries, e.g. API_KEYS="ak_live_abc123|tenant-acme|ops". Seeded into '
            "the durable api_keys store at startup (idempotent); the plaintext is "
            "hashed immediately and never persisted."
        ),
    )

    llm_provider: str = Field(
        default="anthropic",
        alias="LLM_PROVIDER",
        description=(
            "Generation + routing provider family. 'anthropic' (default) uses the "
            "hosted Claude models; 'offline' selects the deterministic local "
            "providers so the stack runs end to end with no API key or network."
        ),
    )
    embedding_provider: str = Field(
        default="openai",
        alias="EMBEDDING_PROVIDER",
        description=(
            "Embedding provider family. 'openai' (default) uses the ADR-6 chain "
            "(OpenAI primary, BGE-M3 fallback); 'offline' uses the deterministic "
            "hashing embedder so ingestion and retrieval need no credentials."
        ),
    )

    qa_generator_provider: str = Field(
        default="auto",
        alias="QA_GENERATOR_PROVIDER",
        description=(
            "Self-study Q&A dataset generator (STORY-039). 'auto' (default) uses "
            "Gemini when GEMINI_API_KEY is configured and the deterministic "
            "offline generator otherwise; 'gemini' forces the hosted generator; "
            "'offline' forces the deterministic one; 'off' disables the dataset."
        ),
    )
    gemini_api_key: str | None = Field(
        default=None,
        alias="GEMINI_API_KEY",
        description=(
            "Google Gemini API key used by the Q&A dataset generator. Read from "
            "the environment only; never persisted or logged."
        ),
    )
    gemini_model: str = Field(
        default="gemini-2.5-flash",
        alias="GEMINI_MODEL",
        description="Gemini model id used for Q&A dataset generation.",
    )

    erasure_sweep_interval_seconds: float = Field(
        default=60.0,
        alias="ERASURE_SWEEP_INTERVAL_SECONDS",
        description=(
            "Interval between erasure-outbox reconciliation sweeps (OAQ-2, "
            "DPDP FR-025). 0 disables the background sweeper (e.g. when an "
            "external worker owns erasure)."
        ),
    )
    erasure_object_store_mode: Literal["none", "external"] = Field(
        default="none",
        alias="ERASURE_OBJECT_STORE_MODE",
        description=(
            "What holds the document's raw bytes. 'none' (default): this "
            "service never persists raw uploads, so the sweep marks "
            "object_store outbox rows done. 'external': the deployment stores "
            "raw bytes in an external object store, so the sweep skips those "
            "rows (leaves them pending) for the external worker that owns raw "
            "byte deletion - marking them done here would fake erasure "
            "compliance."
        ),
    )
    qa_pairs_per_section: int = Field(
        default=3,
        alias="QA_PAIRS_PER_SECTION",
        description="Maximum question/answer pairs generated per document section.",
        ge=1,
        le=20,
    )

    @property
    def is_offline_llm(self) -> bool:
        """Return True when the deterministic local LLM providers are selected.

        Returns:
            True for the offline/local/none provider aliases, else False.
        """
        return self.llm_provider.strip().lower() in {
            "offline", "local", "none", "deterministic", "heuristic", "extractive",
        }

    @property
    def is_offline_embeddings(self) -> bool:
        """Return True when the deterministic hashing embedder is selected.

        Returns:
            True for the offline/local/none provider aliases, else False.
        """
        return self.embedding_provider.strip().lower() in {
            "offline", "local", "none", "hashing", "deterministic",
        }

    generation_thinking_budget_tokens: int = Field(
        default=5000, alias="GENERATION_THINKING_BUDGET_TOKENS"
    )
    generation_max_tokens: int = Field(
        default=16000, alias="GENERATION_MAX_TOKENS"
    )
    toc_split_coarse_clauses: bool = Field(
        default=False,
        alias="TOC_SPLIT_COARSE_CLAUSES",
        description=(
            "Split a coarse chapter-level TOC entry at the numbered clause headings "
            "printed inside it (4.2.1, Article 12, Section 3(b)) so routing and "
            "citations reach clause granularity. Default false: the offline dev "
            "measurement was flat, so it stays off until a real-model dev run "
            "supports it (Sprint 4 Step 4b)."
        ),
    )
    router_prompt_token_budget: int = Field(
        default=12000,
        alias="ROUTER_PROMPT_TOKEN_BUDGET",
        ge=1000,
        description=(
            "Router prompt budget in tokens. A document whose whole-TOC digest "
            "would exceed it is routed hierarchically over its chapter tree "
            "(router/hierarchy.py) instead of being sent in one call, so a manual "
            "or statute with thousands of TOC rows can still be routed. Read by "
            "the router from the environment."
        ),
    )
    # PRODUCTION SECURITY: default ["*"] allows all origins. Set CORS_ALLOWED_ORIGINS
    # to your known front-end origins (e.g. ["https://app.example.com"]) before deploying.
    cors_allowed_origins: list[str] = Field(
        default=["*"], alias="CORS_ALLOWED_ORIGINS"
    )

    rate_limit_default_per_minute: int = Field(
        default=60, alias="RATE_LIMIT_DEFAULT_PER_MINUTE"
    )
    rate_limit_sensitive_per_minute: int = Field(
        default=20, alias="RATE_LIMIT_SENSITIVE_PER_MINUTE"
    )

    hybrid_search: bool = Field(
        default=True,
        alias="HYBRID_SEARCH",
        description=(
            "Enable hybrid retrieval (dense vector + BM25 lexical, FR-013). Set "
            "false for dense-only A/B comparison."
        ),
    )
    retrieval_fusion: Literal["rrf", "weighted"] = Field(
        default="rrf",
        alias="RETRIEVAL_FUSION",
        description="Fusion strategy for hybrid retrieval (rrf | weighted).",
    )
    retrieval_top_k: int = Field(
        default=6,
        alias="RETRIEVAL_TOP_K",
        description="Chunks retrieved inside the routed scope per answer.",
    )
    query_rewrite: bool = Field(
        default=True,
        alias="QUERY_REWRITE",
        description=(
            "Enable query rewriting: TOC alias expansion + pseudo-relevance "
            "feedback (FR-015)."
        ),
    )
    rerank_default: bool = Field(
        default=False,
        alias="RERANK_DEFAULT",
        description="Apply reranking even when the request does not ask for it.",
    )

    max_upload_bytes: int = Field(
        default=50 * 1024 * 1024, alias="MAX_UPLOAD_BYTES"
    )

    # --- SaaS: infrastructure the paid tiers need ---------------------------
    redis_url: str | None = Field(
        default=None,
        alias="REDIS_URL",
        description=(
            "Redis DSN for the distributed rate limiter and job wake-ups. When "
            "unset the limiter falls back to process-local memory (dev/test only; "
            "the budget is then multiplied by the replica count)."
        ),
    )
    openai_compat_base_url: str | None = Field(
        default=None, alias="OPENAI_COMPAT_BASE_URL"
    )
    openai_compat_api_key: str | None = Field(
        default=None, alias="OPENAI_COMPAT_API_KEY"
    )
    router_model: str | None = Field(default=None, alias="ROUTER_MODEL")
    generation_model: str | None = Field(default=None, alias="GENERATION_MODEL")

    # --- Billing -------------------------------------------------------------
    billing_provider: str = Field(
        default="fake",
        alias="BILLING_PROVIDER",
        description=(
            "'fake' (default; tests and local runs), 'stripe', 'razorpay' or "
            "'manual'. Never point a deployment at a live provider without the "
            "webhook secret configured."
        ),
    )
    stripe_secret_key: str | None = Field(default=None, alias="STRIPE_SECRET_KEY")
    stripe_webhook_secret: str | None = Field(
        default=None, alias="STRIPE_WEBHOOK_SECRET"
    )
    stripe_price_ids: str = Field(
        default="",
        alias="STRIPE_PRICE_IDS",
        description="Comma-separated plan_id=price_id pairs for Checkout.",
    )
    razorpay_key_id: str | None = Field(default=None, alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: str | None = Field(
        default=None, alias="RAZORPAY_KEY_SECRET"
    )
    razorpay_webhook_secret: str | None = Field(
        default=None, alias="RAZORPAY_WEBHOOK_SECRET"
    )
    billing_success_url: str = Field(
        default="http://localhost:5173/billing/success", alias="BILLING_SUCCESS_URL"
    )
    billing_cancel_url: str = Field(
        default="http://localhost:5173/billing/cancel", alias="BILLING_CANCEL_URL"
    )
    billing_grace_days: int = Field(default=7, alias="BILLING_GRACE_DAYS", ge=0, le=60)
    invoice_tax_rate_bps: int = Field(
        default=0,
        alias="INVOICE_TAX_RATE_BPS",
        ge=0,
        le=10000,
        description=(
            "Tax rate applied to generated invoices in basis points (1800 = 18% "
            "GST). The accountant sets this; the code only stores and applies it."
        ),
    )

    # --- Product limits -----------------------------------------------------
    async_ingest_threshold_bytes: int = Field(
        default=2 * 1024 * 1024,
        alias="ASYNC_INGEST_THRESHOLD_BYTES",
        description=(
            "Uploads at or above this size return 202 + job id and are processed "
            "by the worker; smaller files still ingest synchronously for backward "
            "compatibility (ADR-0001)."
        ),
    )
    email_delivery_enabled: bool = Field(
        default=False,
        alias="EMAIL_DELIVERY_ENABLED",
        description=(
            "When false (default outside production) verification/reset tokens are "
            "returned in the API response so a single-machine install is usable "
            "without SMTP. Set true once SMTP is configured (HANDOFF item)."
        ),
    )

    extractive_min_query_coverage: float = Field(
        default=0.45,
        alias="EXTRACTIVE_MIN_QUERY_COVERAGE",
        ge=0.0,
        le=1.0,
        description=(
            "Offline extractive answerer: fraction of the question's content terms "
            "the retrieved evidence must cover before an answer is asserted. 0.45 "
            "was selected on the benchmark dev split (correctness 0.675, "
            "unanswerable refusal 0.776); see docs/saas/evidence/01_quality."
        ),
    )

    @model_validator(mode="after")
    def warn_cors_wildcard(self) -> Settings:
        """Emit a startup warning when CORS is configured to allow all origins.

        Returns:
            This settings instance, unchanged.
        """
        if "*" in self.cors_allowed_origins:
            warnings.warn(
                "CORS is configured to allow all origins ('*'). "
                "Set CORS_ALLOWED_ORIGINS to restrict access in production.",
                stacklevel=2,
            )
        return self

    @model_validator(mode="after")
    def enforce_production_posture(self) -> Settings:
        """Fail fast on insecure configuration when APP_ENV=production.

        A deployment that copied ``.env.example`` without replacing the
        placeholder JWT secret would otherwise run production traffic with a
        key any attacker can read on GitHub - the exact failure mode this
        guard exists to prevent. Development keeps working unchanged so tests
        and local runs are unaffected.

        Returns:
            This settings instance when the production posture is acceptable.

        Raises:
            ValueError: On a placeholder/weak secret or wildcard CORS in
                production.
        """
        if self.app_env != "production":
            return self
        problems: list[str] = []
        placeholder_markers = (
            "replace-with",
            "change-me",
            "changeme",
            "__inject_from_secret_manager__",
            "test-secret",
            "local-dev-only",
            "example",
        )
        if not self.jwt_secret:
            problems.append("JWT_SECRET must be set in production")
        else:
            lowered = self.jwt_secret.lower()
            if any(marker in lowered for marker in placeholder_markers):
                problems.append("JWT_SECRET looks like a placeholder value")
            elif len(self.jwt_secret) < 32:
                problems.append(
                    "JWT_SECRET must be at least 32 characters (HMAC signing key)"
                )
        if not self.api_key_salt:
            problems.append("API_KEY_SALT must be set in production")
        else:
            lowered = self.api_key_salt.lower()
            if any(marker in lowered for marker in placeholder_markers):
                problems.append("API_KEY_SALT looks like a placeholder value")
            elif len(self.api_key_salt) < 16:
                problems.append("API_KEY_SALT must be at least 16 characters")
        # An empty list is not "safe by omission": it silently denies every
        # browser origin, so a production manifest that forgot the variable
        # deploys a same-origin-only API and nobody notices until the web client
        # breaks. Blank entries are equivalent to an empty list.
        origins = [origin.strip() for origin in self.cors_allowed_origins]
        if not [origin for origin in origins if origin]:
            problems.append(
                "CORS_ALLOWED_ORIGINS must list the exact frontend origins in "
                "production - it is empty"
            )
        if "*" in self.cors_allowed_origins:
            problems.append(
                "CORS_ALLOWED_ORIGINS must not contain '*' in production - "
                "list the exact frontend origins"
            )
        if problems:
            raise ValueError(
                "Refusing to start with APP_ENV=production: " + "; ".join(problems)
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a process-wide cached Settings instance.

    The ``.env`` file is loaded unless ``RAG_SETTINGS_ENV_FILE`` overrides it. The
    test suite sets that variable to an empty string so it never inherits a
    developer's populated ``.env`` (which would otherwise point the suite at live
    Postgres/Qdrant endpoints and break hermeticity).

    Returns:
        The singleton Settings built from the current environment.
    """
    override = os.environ.get("RAG_SETTINGS_ENV_FILE")
    env_file: str | None = ".env" if override is None else (override or None)
    # mypy 1.20 + pydantic-settings 2.14 false positive: BaseSettings.__init__
    # does accept ``_env_file`` at runtime (verified via inspect.signature), but
    # mypy's synthesised signature rejects it.
    return Settings(_env_file=env_file)  # type: ignore[call-arg]
