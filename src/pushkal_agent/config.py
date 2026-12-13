"""All settings in one place, read once from environment variables.

`.env` is loaded automatically, so `cp .env.example .env` is all the setup a
learner needs. Nothing else in the package reads os.environ directly.
"""
from __future__ import annotations

import json
import os
import pathlib
from dataclasses import dataclass, field
from urllib.parse import quote

from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _database_url() -> str:
    """DATABASE_URL, or one assembled from DB_HOST/DB_USER/DB_PASSWORD/DB_NAME.

    On AWS the database password is injected by ECS as its own env var (from
    the secret RDS generated), never as a ready-made URL, so the URL is built
    here. User and password are URL-encoded: a generated password can hold
    characters such as : ? # % that would otherwise break the URL.
    """
    if url := os.getenv("DATABASE_URL", ""):
        return url
    host, user, password, name = (os.getenv(f"DB_{k}", "") for k in
                                  ("HOST", "USER", "PASSWORD", "NAME"))
    if not (host and user and password and name):
        return ""
    port = os.getenv("DB_PORT", "") or "5432"
    url = f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/{name}"
    sslmode = os.getenv("DB_SSLMODE", "")
    return f"{url}?sslmode={sslmode}" if sslmode else url


def load_aws_secrets(client=None) -> list[str]:
    """Copy the keys of the JSON secret named by AWS_SECRETS_ID into env vars.

    Called once at startup (API, Streamlit) before settings are read, so the
    rest of the code just sees ordinary env vars: model keys, LANGFUSE_*,
    API_TOKENS. Read at runtime rather than injected one field at a time by
    ECS, because a missing field would stop the task from starting while a
    human is still filling the secret in.

    Values already in the environment win (a local .env, an ECS env var);
    empty strings count as unset, since copies of .env.example have `KEY=`.
    Returns the names it set, never the values. Needs:  uv sync --extra aws
    """
    secret_id = os.getenv("AWS_SECRETS_ID", "")
    if not secret_id:
        return []
    if client is None:
        import boto3
        client = boto3.client("secretsmanager")
    raw = client.get_secret_value(SecretId=secret_id).get("SecretString") or "{}"
    try:
        values = json.loads(raw)
    except json.JSONDecodeError:
        values = None
    if not isinstance(values, dict):   # never echo the value: it's a secret
        raise ValueError(f"Secret {secret_id} must be a JSON object of NAME: value")
    loaded = []
    for name, value in values.items():
        if value not in (None, "") and not os.getenv(name):
            os.environ[name] = str(value)
            loaded.append(name)
    return sorted(loaded)


@dataclass(frozen=True)
class Settings:
    """Every knob of the system. Defaults run fully offline (fake model)."""

    model: str = "fake"            # provider:model, e.g. anthropic:claude-haiku-5-5
    docs_dir: pathlib.Path = field(default=ROOT / "data" / "docs")
    mcp_servers: tuple[str, ...] = ("directory",)   # see mcp_tools.py
    tavily_api_key: str = ""
    backup_model: str = ""         # ModelFallbackMiddleware when MODEL fails
    tool_selector_model: str = ""  # LLMToolSelectorMiddleware ("" = off)
    max_model_calls: int = 8       # per run (ModelCallLimitMiddleware)
    max_tool_calls: int = 6        # per run (ToolCallLimitMiddleware)
    summarize_after: int = 30      # messages (SummarizationMiddleware)
    keep_messages: int = 10
    db_path: str = str(ROOT / "data" / "state.sqlite")   # chats (+ -memory)
    memory_model: str = ""         # extracts facts ("" = MODEL)
    memory_k: int = 5              # facts put into each prompt
    company_domain: str = "@pvlabs.example"   # emails only go here
    decision_model: str = ""       # guardrails: rules | provider:model | openai-decisions:m
    guard_threshold: float = 0.5   # block / escalate / withhold at or above
    guard_fail_open: bool = False  # classifier down → refuse (False) or allow
    judge_model: str = ""          # LLM-as-judge in evals ("" = MODEL)
    langfuse_enabled: bool = False # both LANGFUSE keys set (the SDK reads them)
    small_model: str = ""          # ModelRouterMiddleware: both set = routing on
    large_model: str = ""
    # ---- service (branch 09)
    app_env: str = "dev"           # dev | prod (prod refuses unsafe settings)
    database_url: str = ""         # postgresql://… or DB_* parts ("" = SQLite)
    api_tokens: str = ""           # "token:user_id,…" ("" in dev = demo tokens)
    rate_limit_per_min: int = 20   # requests per user per minute
    log_json: bool = False
    # ---- AWS (branch 10)
    docs_s3_uri: str = ""          # s3://bucket/prefix ("" = docs_dir on disk)
    docs_cache_seconds: int = 60   # how long S3 docs are reused before re-listing
    redis_url: str = ""            # shared rate limits across containers ("" = in memory)
    # ---- RAG
    s3_endpoint_url: str = ""      # S3-compatible store (SeaweedFS, MinIO…); "" = AWS S3
    embedding_model: str = ""      # provider:model for embeddings ("" = offline hash vectors)
    max_upload_mb: int = 10        # largest document a user can upload

    def problems(self) -> list[str]:
        """Settings that are fine for a laptop but unsafe in production."""
        if self.app_env != "prod":
            return []
        issues = []
        if self.model == "fake":
            issues.append("MODEL is fake")
        if not self.database_url:
            issues.append("DATABASE_URL is empty (SQLite is single-process)")
        if not self.api_tokens:
            issues.append("API_TOKENS is empty (demo tokens are for dev)")
        if self.guard_fail_open:
            issues.append("GUARD_FAIL_OPEN is true")
        return issues

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model=os.getenv("MODEL", "fake"),
            docs_dir=pathlib.Path(os.getenv("DOCS_DIR") or ROOT / "data" / "docs"),
            mcp_servers=tuple(s.strip() for s in os.getenv(
                "MCP_SERVERS", "directory").split(",") if s.strip()),
            tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
            backup_model=os.getenv("BACKUP_MODEL", ""),
            tool_selector_model=os.getenv("TOOL_SELECTOR_MODEL", ""),
            max_model_calls=_int("MAX_MODEL_CALLS", 8),
            max_tool_calls=_int("MAX_TOOL_CALLS", 6),
            summarize_after=_int("SUMMARIZE_AFTER", 30),
            keep_messages=_int("KEEP_MESSAGES", 10),
            db_path=os.getenv("DB_PATH", str(ROOT / "data" / "state.sqlite")),
            memory_model=os.getenv("MEMORY_MODEL", ""),
            memory_k=_int("MEMORY_K", 5),
            company_domain=os.getenv("COMPANY_DOMAIN", "@pvlabs.example"),
            decision_model=os.getenv("DECISION_MODEL", ""),
            guard_threshold=float(os.getenv("GUARD_THRESHOLD", "0.5")),
            guard_fail_open=os.getenv("GUARD_FAIL_OPEN", "").lower() == "true",
            judge_model=os.getenv("JUDGE_MODEL", ""),
            langfuse_enabled=bool(os.getenv("LANGFUSE_PUBLIC_KEY")
                                  and os.getenv("LANGFUSE_SECRET_KEY")),
            small_model=os.getenv("SMALL_MODEL", ""),
            large_model=os.getenv("LARGE_MODEL", ""),
            app_env=os.getenv("APP_ENV", "dev"),
            database_url=_database_url(),
            api_tokens=os.getenv("API_TOKENS", ""),
            rate_limit_per_min=_int("RATE_LIMIT_PER_MIN", 20),
            log_json=os.getenv("LOG_JSON", "").lower() == "true",
            docs_s3_uri=os.getenv("DOCS_S3_URI", ""),
            docs_cache_seconds=_int("DOCS_CACHE_SECONDS", 60),
            redis_url=os.getenv("REDIS_URL", ""),
            s3_endpoint_url=os.getenv("S3_ENDPOINT_URL", ""),
            embedding_model=os.getenv("EMBEDDING_MODEL", ""),
            max_upload_mb=_int("MAX_UPLOAD_MB", 10),
        )


def settings() -> Settings:
    """Fresh settings from the current environment (cheap; call freely)."""
    return Settings.from_env()
