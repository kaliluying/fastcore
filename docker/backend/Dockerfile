FROM python:3.12-slim AS builder

ARG DB_EXTRA=mysql
ARG WITH_AI=true

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

RUN if [ "$WITH_AI" = "true" ]; then \
      uv sync --frozen --no-dev --group ai --extra "$DB_EXTRA"; \
    else \
      uv sync --frozen --no-default-groups --extra "$DB_EXTRA"; \
    fi

FROM python:3.12-slim

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENVIRONMENT=prod

RUN groupadd --gid 1000 fastcore \
    && useradd --uid 1000 --gid 1000 --create-home fastcore

WORKDIR /app

COPY . .
COPY --from=builder /app/.venv /app/.venv

RUN mkdir -p /app/logs /app/storage/upload /app/data/ip2region /app/data/chroma /app/data/fastembed \
    && chown -R fastcore:fastcore /app

USER fastcore

EXPOSE 8001

CMD ["python", "main.py", "run", "--env=prod"]
