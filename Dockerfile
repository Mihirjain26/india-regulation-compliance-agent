FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    REGAGENT_REPO_ROOT=/app \
    REGAGENT_SLICE_CONFIG_PATH=/app/configs/slice.yaml \
    REGAGENT_SERIES_GRAPH_PATH=/app/knowledge/series.yaml \
    REGAGENT_SYNTHETIC_MEMOS_DIR=/app/knowledge/synthetic_memos \
    REGAGENT_API_HOST=0.0.0.0 \
    REGAGENT_API_PORT=8000

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.7.12 /uv /bin/uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY README.md ./
COPY src ./src
COPY configs ./configs
COPY knowledge ./knowledge

RUN uv sync --frozen --no-dev --no-editable \
    && useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD /app/.venv/bin/python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/healthz', timeout=3)"

CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn --factory regagent.api.app:create_live_app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
