"""Logs a machine can search: one JSON object per line, with a request id.

Every log line written while handling a request carries the same
`request_id`, so one request can be followed across the agent, the tools and
the guardrails (and matched to its Langfuse trace).
"""
from __future__ import annotations

import contextvars
import json
import logging
import time

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({
            "ts": round(time.time(), 3), "level": record.levelname,
            "logger": record.name, "msg": record.getMessage(),
            "request_id": request_id.get()})


def setup_logging(json_lines: bool) -> None:
    handler = logging.StreamHandler()
    if json_lines:
        handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
