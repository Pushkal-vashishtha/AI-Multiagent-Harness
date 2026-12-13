"""Per-user rate limits: a token bucket.

Each user has a bucket of `per_minute` tokens that refills continuously; a
request takes one. Two implementations of the same `RateLimiter` interface:

    REDIS_URL empty   TokenBucket in memory: right for one process
    REDIS_URL=redis:// RedisTokenBucket: every API container shares the
                      buckets, so N replicas still allow per_minute, not N×
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Protocol

from ..config import Settings

log = logging.getLogger("pushkal_agent.ratelimit")


class RateLimiter(Protocol):
    def allow(self, key: str) -> bool: ...


class TokenBucket:
    def __init__(self, per_minute: int, clock=time.monotonic):
        self.rate, self.cap, self.clock = per_minute / 60.0, float(per_minute), clock
        self.buckets: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        with self.lock:
            now = self.clock()
            tokens, last = self.buckets.get(key, (self.cap, now))
            tokens = min(self.cap, tokens + (now - last) * self.rate)
            ok = tokens >= 1
            self.buckets[key] = (tokens - 1 if ok else tokens, now)
            return ok


# The same refill-then-take as TokenBucket.allow, run inside Redis. A script
# runs atomically, so two containers can't both spend a user's last token.
# Time comes from Redis (TIME), not from each container's clock, so replicas
# agree on how much has refilled. Idle buckets expire once they'd be full.
BUCKET_LUA = """
local rate, cap = tonumber(ARGV[1]), tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local saved = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(saved[1]) or cap
local last = tonumber(saved[2]) or now
tokens = math.min(cap, tokens + math.max(0, now - last) * rate)
local ok = 0
if tokens >= 1 then
  tokens = tokens - 1
  ok = 1
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', KEYS[1], math.ceil(cap / rate) + 1)
return ok
"""


class RedisTokenBucket:
    """Token buckets kept in Redis (e.g. ElastiCache), shared by all replicas.

    If Redis can't be reached, the request is judged by a local in-memory
    bucket instead: limits stay roughly right (per container) rather than
    every request failing because a protection is down.
    """

    def __init__(self, client, per_minute: int, prefix: str = "ratelimit:",
                 fallback: RateLimiter | None = None):
        self.script = client.register_script(BUCKET_LUA)
        self.args = [per_minute / 60.0, per_minute]
        self.prefix = prefix
        self.fallback = fallback or TokenBucket(per_minute)

    def allow(self, key: str) -> bool:
        try:
            return bool(self.script(keys=[self.prefix + key], args=self.args))
        except Exception:  # noqa: BLE001 - any Redis/network error
            log.warning("Redis rate limit unavailable; using the local bucket",
                        exc_info=True)
            return self.fallback.allow(key)


def make_limiter(cfg: Settings) -> RateLimiter:
    """Shared buckets when REDIS_URL is set, in-memory otherwise.
    Redis needs the extra:  uv sync --extra redis"""
    if not cfg.redis_url:
        return TokenBucket(cfg.rate_limit_per_min)
    import redis
    client = redis.Redis.from_url(cfg.redis_url, socket_timeout=0.5,
                                  socket_connect_timeout=0.5)
    return RedisTokenBucket(client, cfg.rate_limit_per_min)
