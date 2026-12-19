# syntax=docker/dockerfile:1

# ---- Builder stage: install dependencies into an isolated prefix ----
FROM python:3.11-slim AS builder

# Patch the base OS packages to the current Debian point release: the shipped
# python:3.11-slim snapshot carries HIGH CVEs in libc/libssl/libzstd/passwd that
# are already fixed upstream (trivy blocks the build on them).
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY pyproject.toml ./
COPY backend ./backend
COPY ingestion ./ingestion
COPY router ./router
COPY db ./db
COPY retrieval ./retrieval
COPY README.md ./

RUN pip install --prefix=/install .

# ---- Runtime stage: minimal, non-root, no build toolchain ----
FROM python:3.11-slim AS runtime

# Same OS patch level as the builder: the runtime image must not ship the
# base image's fixed-in-point-release CVEs.
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_PORT=8000

# Create an unprivileged user; the app never runs as root.
RUN groupadd --system app && useradd --system --gid app --create-home app

WORKDIR /app

COPY --from=builder /install /usr/local
COPY backend ./backend
COPY ingestion ./ingestion
COPY router ./router
COPY db ./db
COPY retrieval ./retrieval

# The install prefix overlays the base image's bundled toolchain, which leaves
# setuptools 79's vendored copies (setuptools/_vendor) of jaraco.context 5.3.0
# and wheel 0.45.1 on disk - both with fixed HIGH CVEs that the image scan
# blocks on. Replace the whole toolchain cleanly instead of overlaying:
# uninstall first (removes the stale vendored files their RECORDs list), then
# install fixed versions. None of these is a project dependency.
RUN pip uninstall -y setuptools wheel jaraco.context jaraco.context 2>/dev/null; \
    pip install --no-cache-dir \
      "setuptools>=83.0.0" "wheel>=0.46.2" "jaraco.context>=6.1.0"

USER app

EXPOSE 8000

# Liveness healthcheck hits /health (NFR-009). No secrets are referenced.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0) if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else sys.exit(1)"

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
