# One image, two processes: the API (default) and the Streamlit screen.
#   docker build -t pushkal-ai-assistant .
#   docker run -p 8000:8000 --env-file .env pushkal-ai-assistant
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra postgres --extra aws --extra redis --no-install-project
COPY . .
RUN uv sync --frozen --no-dev --extra postgres --extra aws --extra redis

FROM python:3.13-slim
LABEL org.opencontainers.image.source="https://github.com/Pushkal-vashishtha/AI-Multiagent-Harness" \
      org.opencontainers.image.description="Pushkal AI Assistant" \
      org.opencontainers.image.licenses="MIT"
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /uvx /bin/
# Pull Debian security fixes newer than the base image (Trivy gate)
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home app
WORKDIR /app
COPY --from=build --chown=app /app /app
USER app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 LOG_JSON=true
EXPOSE 8000 8501
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"
CMD ["uvicorn", "pushkal_agent.service.api:app", "--host", "0.0.0.0", "--port", "8000"]
