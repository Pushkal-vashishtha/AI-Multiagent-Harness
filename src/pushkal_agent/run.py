"""Run the agent and stream what happens: each tool step, then the answer.

The app and the tests both use this, so the screen shows exactly what the
agent did.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from langchain.messages import AIMessage, AIMessageChunk, ToolMessage

from .observability import traced


@dataclass
class Event:
    kind: str          # "step" | "token" | "interrupt"
    text: str = ""
    data: object = None


def thread(thread_id: str | None = None, user_id: str = "", tags=()) -> dict:
    """The run config: which chat (thread) this belongs to, and tracing."""
    tid = thread_id or uuid.uuid4().hex
    return traced({"configurable": {"thread_id": tid}}, user_id=user_id,
                  thread_id=tid, tags=tags)


def step_line(m) -> str | None:
    """One readable line per tool request or tool result."""
    if isinstance(m, AIMessage) and m.tool_calls:
        return " · ".join(f"🔧 {c['name']}({c['args']})" for c in m.tool_calls)
    if isinstance(m, ToolMessage):
        return f"↩ {m.name}: {str(m.content)[:160]}"
    return None


def stream_run(agent, payload, *, context, config=None) -> Iterator[Event]:
    """Steps as they happen, answer tokens as they're generated."""
    for mode, chunk in agent.stream(payload, config, context=context,
                                    stream_mode=["updates", "messages"]):
        if mode == "messages":
            token, meta = chunk
            if isinstance(token, AIMessageChunk | AIMessage) and \
                    meta.get("langgraph_node") == "model" and token.text:
                yield Event("token", token.text)
        elif "__interrupt__" in chunk:
            yield Event("interrupt", data=chunk["__interrupt__"][0].value)
        else:
            for update in chunk.values():
                for m in (update or {}).get("messages", []) \
                        if isinstance(update, dict) else []:
                    if line := step_line(m):
                        yield Event("step", line)


def final_answer(agent, payload, *, context, config=None) -> str:
    """Run to the end and return the last message (tests, scripts)."""
    out = agent.invoke(payload, config or thread(), context=context)
    return out["messages"][-1].content
