# syntax=docker/dockerfile:1
# crewai-bot: one long-running process (chat engine, scheduler, webhook).
# Built in CI and pulled by the server; nothing secret is ever baked in.

# Base images are pinned by digest; Dependabot proposes updates.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.18@sha256:78bc42400d77b0678ba95765305c826652ed5431f399257271dda681d0318f03 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# Dependencies first, from the lockfile only, so code changes rebuild fast.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra aws --no-install-project
COPY . .
RUN uv sync --frozen --no-dev --extra aws

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin bot \
 && mkdir -p /data && chown bot:bot /data
COPY --from=build --chown=root:root /app /app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    CREWAI_BOT_HOME=/app \
    CREWAI_BOT_DATA=/data \
    BOT_BIND=0.0.0.0 \
    HOME=/tmp
WORKDIR /app
USER bot
VOLUME ["/data"]
EXPOSE 8787
CMD ["python", "-m", "crewai_bot", "--daemon"]
