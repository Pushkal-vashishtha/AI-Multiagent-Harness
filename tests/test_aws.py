"""AWS adapters, all offline: stubs stand in for Bedrock, S3, Secrets Manager
and Redis, so these run in CI with no credentials and no network."""
import io
import os
from types import SimpleNamespace

import pytest

from pushkal_agent import docs_source, models
from pushkal_agent.config import ROOT, Settings, load_aws_secrets
from pushkal_agent.docs_source import load_docs, parse_s3_uri
from pushkal_agent.models import PROVIDERS, get_model
from pushkal_agent.service.ratelimit import (
    BUCKET_LUA,
    RedisTokenBucket,
    TokenBucket,
    make_limiter,
)
from pushkal_agent.tools import search_docs
from pushkal_agent.user_context import DEMO_USERS


# ---------------------------------------------------------------- Bedrock
def test_bedrock_needs_no_api_key():
    assert "bedrock_converse" in PROVIDERS and PROVIDERS["bedrock_converse"] is None


def test_bedrock_model_is_built_by_init_chat_model(monkeypatch):
    seen = {}
    monkeypatch.setattr(models, "_installed", lambda module: True)
    monkeypatch.setattr(models, "init_chat_model",
                        lambda name, **kw: seen.update(name=name, **kw) or "built")
    assert get_model("bedrock_converse:us.example.model-v1:0") == "built"
    assert seen == {"name": "bedrock_converse:us.example.model-v1:0",
                    "temperature": 0, "max_retries": 2}


def test_bedrock_model_id_keeps_its_version_suffix(monkeypatch):
    pytest.importorskip("langchain_aws")   # the `aws` extra; builds, never calls
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    model = get_model("bedrock_converse:us.anthropic.example-model-v1:0")
    assert type(model).__name__ == "ChatBedrockConverse"
    assert model.model_id == "us.anthropic.example-model-v1:0"


def test_bedrock_without_the_extra_says_how_to_install(monkeypatch):
    monkeypatch.setattr(models, "_installed", lambda module: False)
    with pytest.raises(ImportError, match="uv sync --extra aws"):
        get_model("bedrock_converse:us.example.model-v1:0")


# ---------------------------------------------------------------- docs from S3
class StubS3:
    """Just the two S3 calls docs_source makes, serving the real handbook,
    one object per page so pagination is exercised."""

    def __init__(self, files):
        self.files, self.lists, self.gets = files, 0, 0
        self.down = False

    def get_paginator(self, op):
        assert op == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix):
        assert (Bucket, Prefix) == ("handbook", "docs/")
        if self.down:
            raise ConnectionError("S3 unreachable")
        self.lists += 1
        keys = [Prefix + n for n in self.files] + [Prefix + "notes.csv"]
        return [{"Contents": [{"Key": k}]} for k in keys]

    def get_object(self, Bucket, Key):
        self.gets += 1
        return {"Body": io.BytesIO(self.files[Key.rsplit("/", 1)[-1]])}


@pytest.fixture
def s3(monkeypatch):
    docs_source.clear_cache()
    files = {p.name: p.read_bytes() for p in (ROOT / "data" / "docs").iterdir()
             if p.suffix in docs_source.SUPPORTED}
    stub = StubS3(files)
    monkeypatch.setattr(docs_source, "_s3_client", lambda cfg=None: stub)
    yield stub
    docs_source.clear_cache()


def test_s3_uri_is_parsed_as_bucket_and_folder():
    assert parse_s3_uri("s3://handbook/docs") == ("handbook", "docs/")
    assert parse_s3_uri("s3://handbook") == ("handbook", "")
    with pytest.raises(ValueError):
        parse_s3_uri("https://handbook/docs")


def test_s3_source_returns_the_same_docs_as_the_folder(s3):
    from_s3 = load_docs(Settings(docs_s3_uri="s3://handbook/docs"))
    assert from_s3 == load_docs(Settings())          # supported types only, same order


def test_s3_docs_are_cached_for_a_short_time(s3):
    now, cfg = [0.0], Settings(docs_s3_uri="s3://handbook/docs", docs_cache_seconds=60)
    load_docs(cfg, clock=lambda: now[0])
    now[0] = 59
    load_docs(cfg, clock=lambda: now[0])
    assert s3.lists == 1
    now[0] = 61
    load_docs(cfg, clock=lambda: now[0])
    assert s3.lists == 2


def test_stale_docs_are_served_if_s3_fails_after_the_first_load(s3):
    now, cfg = [0.0], Settings(docs_s3_uri="s3://handbook/docs")
    first = load_docs(cfg, clock=lambda: now[0])
    s3.down, now[0] = True, 120
    assert load_docs(cfg, clock=lambda: now[0]) == first
    docs_source.clear_cache()
    with pytest.raises(ConnectionError):
        load_docs(cfg, clock=lambda: now[0])


@pytest.mark.parametrize("user", ["pushkal", "alex"])
def test_search_and_role_filter_are_identical_with_s3(s3, monkeypatch, user):
    run = SimpleNamespace(context=DEMO_USERS[user])
    questions = ["salary bands", "annual leave days", "expense limit"]
    local = [search_docs.func(q, run) for q in questions]
    monkeypatch.setenv("DOCS_S3_URI", "s3://handbook/docs")
    assert [search_docs.func(q, run) for q in questions] == local
    assert ("band" in local[0].lower()) == (user == "alex")    # HR-only doc


# ---------------------------------------------------------------- database settings
DB_PARTS = {"DB_HOST": "db.internal", "DB_USER": "assistant",
            "DB_PASSWORD": "p@ss:w/rd#1%", "DB_NAME": "assistant"}


@pytest.fixture
def db_env(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for k in ("DB_PORT", "DB_SSLMODE"):
        monkeypatch.delenv(k, raising=False)
    for k, v in DB_PARTS.items():
        monkeypatch.setenv(k, v)
    return monkeypatch


def test_database_url_is_built_from_db_parts(db_env):
    assert Settings.from_env().database_url == (
        "postgresql://assistant:p%40ss%3Aw%2Frd%231%25@db.internal:5432/assistant")


def test_db_port_and_sslmode_are_optional_extras(db_env):
    db_env.setenv("DB_PORT", "6543")
    db_env.setenv("DB_SSLMODE", "require")
    assert Settings.from_env().database_url.endswith(
        "@db.internal:6543/assistant?sslmode=require")


def test_database_url_wins_and_missing_parts_mean_sqlite(db_env):
    db_env.setenv("DATABASE_URL", "postgresql://a:b@c/d")
    assert Settings.from_env().database_url == "postgresql://a:b@c/d"
    db_env.delenv("DATABASE_URL")
    db_env.delenv("DB_PASSWORD")
    assert Settings.from_env().database_url == ""


# ---------------------------------------------------------------- Secrets Manager
class StubSecrets:
    def __init__(self, secret_string):
        self.secret_string, self.asked = secret_string, []

    def get_secret_value(self, SecretId):
        self.asked.append(SecretId)
        return {"SecretString": self.secret_string}


@pytest.fixture
def secret_env(monkeypatch):
    monkeypatch.setenv("AWS_SECRETS_ID", "pushkal-ai/app")
    for k in ("ANTHROPIC_API_KEY", "LANGFUSE_SECRET_KEY", "API_TOKENS"):
        monkeypatch.setenv(k, "")   # empty = unset, and restored after the test
    return monkeypatch


def test_secret_fills_only_unset_env_vars(secret_env):
    secret_env.setenv("API_TOKENS", "tok-local:pushkal")      # already set: kept
    stub = StubSecrets('{"ANTHROPIC_API_KEY": "sk-1", "LANGFUSE_SECRET_KEY": "sk-lf",'
                       ' "API_TOKENS": "tok-aws:alex", "UNUSED": ""}')
    assert load_aws_secrets(stub) == ["ANTHROPIC_API_KEY", "LANGFUSE_SECRET_KEY"]
    assert stub.asked == ["pushkal-ai/app"]
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-1"
    assert os.environ["API_TOKENS"] == "tok-local:pushkal"
    assert Settings.from_env().api_tokens == "tok-local:pushkal"


def test_no_secret_id_means_no_call(monkeypatch):
    monkeypatch.delenv("AWS_SECRETS_ID", raising=False)
    stub = StubSecrets("{}")
    assert load_aws_secrets(stub) == [] and stub.asked == []


def test_an_empty_secret_is_fine_and_a_bad_one_is_clear(secret_env):
    assert load_aws_secrets(StubSecrets("{}")) == []
    with pytest.raises(ValueError, match="JSON object") as err:
        load_aws_secrets(StubSecrets("not-json-hunter2"))
    assert "hunter2" not in str(err.value)


# ---------------------------------------------------------------- Redis rate limit
class FakeRedis:
    """A minimal stand-in for redis.Redis: one shared dict and a clock.
    It can't run Lua, so register_script returns the same bucket arithmetic
    in Python; what's tested here is the wiring (shared state across
    replicas, keys per user, fallback), not the Lua itself."""

    def __init__(self):
        self.hashes, self.now, self.down = {}, 0.0, False

    def register_script(self, lua):
        assert lua == BUCKET_LUA

        def run(keys, args):
            if self.down:
                raise ConnectionError("Redis unreachable")
            rate, cap = float(args[0]), float(args[1])
            tokens, last = self.hashes.get(keys[0], (cap, self.now))
            tokens = min(cap, tokens + max(0.0, self.now - last) * rate)
            ok = tokens >= 1
            self.hashes[keys[0]] = (tokens - 1 if ok else tokens, self.now)
            return int(ok)
        return run


def test_redis_buckets_are_shared_by_every_container():
    redis = FakeRedis()
    replica_a, replica_b = RedisTokenBucket(redis, 4), RedisTokenBucket(redis, 4)
    calls = [r.allow("pushkal") for r in (replica_a, replica_b) * 3]
    assert calls == [True] * 4 + [False] * 2       # 4 per minute in total, not 8
    assert replica_b.allow("alex")                  # per user
    assert set(redis.hashes) == {"ratelimit:pushkal", "ratelimit:alex"}
    redis.now += 15                                 # 4/min: one token back
    assert replica_a.allow("pushkal") and not replica_b.allow("pushkal")


def test_redis_down_falls_back_to_a_local_bucket():
    redis = FakeRedis()
    redis.down = True
    now = [0.0]
    limiter = RedisTokenBucket(redis, 2, fallback=TokenBucket(2, clock=lambda: now[0]))
    assert [limiter.allow("pushkal") for _ in range(3)] == [True, True, False]


def test_in_memory_limiter_is_the_default():
    assert isinstance(make_limiter(Settings()), TokenBucket)


def test_redis_url_selects_the_shared_limiter():
    pytest.importorskip("redis")      # the `redis` extra; client connects lazily
    limiter = make_limiter(Settings(redis_url="redis://localhost:6379/0"))
    assert isinstance(limiter, RedisTokenBucket)


def test_groq_is_a_provider(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    model = get_model("groq:some-model")
    assert type(model).__name__ == "ChatGroq" and model.model_name == "some-model"
