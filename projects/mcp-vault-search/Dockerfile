FROM ghcr.io/astral-sh/uv:0.10.4@sha256:4cac394b6b72846f8a85a7a0e577c6d61d4e17fe2ccee65d9451a8b3c9efb4ac AS uv

FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d AS base

FROM base AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

WORKDIR /app
COPY docker/requirements-cpu.txt docker/requirements-cpu.txt
COPY uv.lock ./
RUN python - <<'PY'
import hashlib
from pathlib import Path
lock_bytes = Path("uv.lock").read_text(encoding="utf-8").encode("utf-8")
lock_hash = hashlib.sha256(lock_bytes).hexdigest()
requirements = Path("docker/requirements-cpu.txt").read_text()
if f"# Source uv.lock SHA-256: {lock_hash}\n" not in requirements:
    raise ValueError("Regenerate docker/requirements-cpu.txt for this uv.lock")
PY
RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /app/.venv --python /usr/local/bin/python \
    && uv pip sync --python /app/.venv/bin/python --require-hashes docker/requirements-cpu.txt

COPY pyproject.toml README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /app/.venv/bin/python --no-deps . \
    && uv pip check --python /app/.venv/bin/python

FROM base AS runtime
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home app \
    && mkdir -p /home/app/.cache/huggingface \
    && chown app:app /home/app/.cache/huggingface
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/home/app/.cache/huggingface \
    VAULT_PATH=/vault
WORKDIR /app
USER app
ENTRYPOINT ["mcp-vault-search"]

FROM builder AS model
ENV HF_HUB_DISABLE_XET=1
COPY docker/bundle_model.py docker/bundle_model.py
RUN --mount=type=cache,id=guildit-mcp-minilm,target=/root/.cache/huggingface,sharing=locked \
    /app/.venv/bin/python docker/bundle_model.py
COPY docker/APACHE-2.0.txt /opt/huggingface/APACHE-2.0.txt

FROM runtime AS bundled
COPY --from=model /opt/huggingface /opt/huggingface
ENV HF_HOME=/opt/huggingface \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    VAULT_SEMANTIC=1 \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2

# Service target shares the CPU dependencies and baked-in offline MiniLM cache.
FROM bundled AS service
USER root
RUN apt-get update && apt-get install --yes --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
USER app
COPY docker/runtime.py /app/docker/runtime.py
ENTRYPOINT ["python", "/app/docker/runtime.py"]
CMD ["mcp-vault-search"]

# Keep docker build's historical default as the stdio-ready image.
FROM bundled AS ready
