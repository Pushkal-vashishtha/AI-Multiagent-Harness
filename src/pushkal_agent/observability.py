"""Observability: see every step of every run, its time, tokens and cost.

Two views of the same runs:
- `Trace`: our own middleware. Every model and tool call, with timing and
  tokens, shown in the app's Trace panel. No account needed.
- Langfuse (cloud or self-hosted): the full tree of each run, grouped by
  chat (session) and user, with cost, latency and eval scores over time.
  On when LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set.
"""
from __future__ import annotations

import functools
import time

from langchain.agents.middleware import AgentMiddleware

from .config import settings


class Trace(AgentMiddleware):
    """Every model call and tool call, with timing and tokens."""

    def __init__(self):
        super().__init__()
        self.events: list[dict] = []

    def wrap_model_call(self, request, handler):
        start = time.perf_counter()
        response = handler(request)
        msg = response.result[-1]
        usage = getattr(msg, "usage_metadata", None) or {}
        self.events.append({
            "step": "model", "ms": _ms(start),
            "tools_called": [c["name"] for c in msg.tool_calls],
            "tokens": usage.get("total_tokens", 0)})
        return response

    def wrap_tool_call(self, request, handler):
        start = time.perf_counter()
        result = handler(request)
        self.events.append({"step": "tool:" + request.tool_call["name"],
                            "ms": _ms(start),
                            "args": request.tool_call["args"]})
        return result


def _ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


def langfuse_enabled() -> bool:
    return settings().langfuse_enabled


@functools.cache
def langfuse_handler():
    """One LangChain callback handler that sends runs to Langfuse."""
    if not langfuse_enabled():
        return None
    from langfuse.langchain import CallbackHandler
    return CallbackHandler()


def traced(config: dict, *, user_id: str, thread_id: str, tags=()) -> dict:
    """Add Langfuse to a run config: runs grouped by chat and by user."""
    handler = langfuse_handler()
    if handler is None:
        return config
    return {**config, "callbacks": [handler], "metadata": {
        **config.get("metadata", {}), "langfuse_user_id": user_id,
        "langfuse_session_id": thread_id, "langfuse_tags": list(tags)}}


def flush() -> None:
    """Send buffered traces now (scripts exit before the background flush)."""
    if langfuse_enabled():
        from langfuse import get_client
        get_client().flush()
