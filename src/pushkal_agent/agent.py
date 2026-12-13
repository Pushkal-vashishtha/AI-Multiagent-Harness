"""Build the agent. Each branch adds to this one function.

Branch 02: a model, a profile and tools, in the loop `create_agent` runs:
the model asks for a tool → our code runs it → the result goes back → repeat
until the model answers.
Branch 03: + tools from MCP servers (web search, people, time, web pages).
Branch 04: + the harness: middleware around every model and tool call.
Branch 05: + memory: a checkpointer per chat, a store of facts per user.
Branch 06: + guardrails (decision models) and human approval for emails.
Branch 07: + a supervisor with specialists, a to-do planner, model routing.
Branch 08: + a trace of every step (and Langfuse, via the run config).
"""
from __future__ import annotations

from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    ModelChoice,
    ModelRouterMiddleware,
    TodoListMiddleware,
)
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from . import prompts
from .agents import team
from .config import settings
from .decisions import get_decision_model
from .guardrails import guardrails
from .mcp_tools import mcp_tools
from .memory import MEMORY_TOOLS
from .middleware import harness
from .models import get_model
from .tools import calculator, send_email
from .user_context import UserContext


def build_agent(model=None, checkpointer=None, store=None, trace=None):
    """The Pushkal AI Assistant. Pass a durable checkpointer and store (see
    persistence.open_state); the in-memory defaults are for tests."""
    model = model or get_model()
    return create_agent(
        model,
        tools=[*team(model), calculator, send_email, *MEMORY_TOOLS,
               *mcp_tools("time")],          # the supervisor's own tools
        middleware=[*([trace] if trace else []),        # see every step
                    *guardrails(get_decision_model()),   # in, tools, out
                    *router(),                          # small or large model
                    *harness(model, prompts.SUPERVISOR),
                    TodoListMiddleware(),               # plan, then act
                    approval()],                        # a human decides
        context_schema=UserContext,      # who is asking travels with each run
        checkpointer=checkpointer or InMemorySaver(),   # chats, per thread
        store=store or InMemoryStore(),                 # facts, per user
    )


def approval():
    """Pause before sending an email; a person approves, edits or rejects."""
    return HumanInTheLoopMiddleware(interrupt_on={"send_email": {
        "allowed_decisions": ["approve", "edit", "reject"]}})


def router():
    """Route each request to a small or a large model, decided by the
    decision model. On only when SMALL_MODEL and LARGE_MODEL are set."""
    cfg = settings()
    if not (cfg.small_model and cfg.large_model):
        return []
    return [ModelRouterMiddleware(
        instructions="Which model should handle this employee's request?",
        choices={
            "small": ModelChoice(get_model(cfg.small_model),
                                 "Simple lookups, one tool, small talk."),
            "large": ModelChoice(get_model(cfg.large_model),
                                 "Several steps, comparisons, planning, writing."),
        },
        classifier=get_decision_model())]
