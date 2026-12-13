"""The minimal chat loop (no tools, no harness), kept as a reference.

A chat is a list of messages. Every turn we send the WHOLE list to the
model, because the model itself remembers nothing between calls.
"""
from __future__ import annotations

from collections.abc import Iterator

SYSTEM = "You are a helpful assistant for PV Labs employees. Be concise."


def to_messages(history: list[dict]) -> list[dict]:
    """The system instruction first, then the chat so far."""
    return [{"role": "system", "content": SYSTEM}, *history]


def reply(model, history: list[dict]) -> str:
    """One model call, the full answer at once."""
    return model.invoke(to_messages(history)).content


def stream_reply(model, history: list[dict]) -> Iterator[str]:
    """The same call, streamed: people judge speed by the first word."""
    for chunk in model.stream(to_messages(history)):
        if chunk.content:
            yield chunk.content
