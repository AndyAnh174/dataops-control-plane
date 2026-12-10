FROM ghcr.io/astral-sh/uv:0.11.33 AS uv

FROM python:3.11.15-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    DATAOPS_DATABASE_URL="sqlite:////data/dataops.db"

WORKDIR /app

# Take every Debian security fix published since the base image was built, not a hand-kept
# list of packages: the CI scan fails on any fixed HIGH/CRITICAL vulnerability.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser \
    && mkdir /data \
    && chown appuser:appuser /data

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev --no-editable \
    && uv cache clean

# Build tooling is not needed at runtime and carries avoidable transitive CVEs.
RUN rm -rf \
    /usr/local/lib/python3.11/site-packages/setuptools* \
    /usr/local/lib/python3.11/site-packages/wheel*

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

CMD ["fastapi", "run", "--host", "0.0.0.0", "--port", "8000"]
