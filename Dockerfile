# =====================================================================
# STAGE 1: Compilation Sandbox
# =====================================================================
FROM python:3.11-slim AS builder

WORKDIR /build

# Inject high-performance packaging toolkit
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Copy local packages to build container
COPY packages /packages

# Mount caches to prevent unnecessary compilation on multi-agent builds
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --target=/build/deps /packages/openclaw-core

# =====================================================================
# STAGE 2: Hardened Runtime Sandbox
# =====================================================================
FROM python:3.11-slim

WORKDIR /app

# Non-root system operational privileges for container safety
RUN groupadd -g 10001 agentuser && \
    useradd -u 10001 -g agentuser -m -s /bin/bash agentuser

# Copy pre-compiled dependency trees from Stage 1
COPY --from=builder /build/deps /usr/local/lib/python3.11/site-packages
COPY . /app

RUN chown -R agentuser:agentuser /app
USER agentuser

ENTRYPOINT ["python", "-m", "openclaw.core.start"]
