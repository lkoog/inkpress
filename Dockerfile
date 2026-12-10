# inkpress as a Home Assistant app. Built on the Pi by the Supervisor.
FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir "uv>=0.5"
WORKDIR /app

# dependencies first (cached layer), then the code
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY newspaper ./newspaper
COPY fixtures ./fixtures
RUN uv sync --frozen --no-dev

CMD ["/app/.venv/bin/python", "-m", "inkpress.addon"]
