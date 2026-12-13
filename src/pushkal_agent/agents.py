"""Branch 07: many agents. A supervisor owns the conversation and delegates
to specialists; each specialist has its own prompt, tools and clean context.

    supervisor ── ask_docs_agent   → search_docs            (our tool)
               ├─ ask_web_agent    → tavily_search, fetch   (MCP)
               └─ ask_people_agent → find_colleague, …      (MCP, our server)

Only a specialist's final answer comes back, so its reading never fills the
supervisor's context (context isolation). The caller's identity is passed
down, so permissions still apply inside a specialist.
"""
from __future__ import annotations

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AutoModeMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolErrorMiddleware,
)
from langchain.tools import ToolRuntime, tool

from . import prompts
from .decisions import get_decision_model
from .mcp_tools import mcp_tools
from .middleware import guard_tools, tool_error_message
from .tools import search_docs
from .user_context import UserContext, current


def small_harness():
    """Specialists get a lighter harness: limits, retries, no crashes, and
    the same hook and risky-tool screening wherever their tools need it."""
    return [ModelCallLimitMiddleware(run_limit=5), ModelRetryMiddleware(max_retries=2),
            ToolErrorMiddleware(tool_error_message), guard_tools,
            AutoModeMiddleware(tools=["fetch", "tavily_extract"],
                               classifier=get_decision_model())]


def specialist(model, name: str, prompt: str, tools: list):
    return create_agent(model, tools=tools, name=name, system_prompt=prompt,
                        middleware=small_harness(), context_schema=UserContext)


def specialists(model) -> dict:
    return {
        "docs": specialist(model, "docs_agent", prompts.DOCS_AGENT,
                           [search_docs]),
        "web": specialist(model, "web_agent", prompts.WEB_AGENT,
                          mcp_tools("tavily", "fetch")),
        "people": specialist(model, "people_agent", prompts.PEOPLE_AGENT,
                             mcp_tools("directory")),
    }


def as_tool(agent, name: str, description: str):
    """Wrap a specialist as a tool the supervisor can call."""
    @tool(name, description=description)
    def ask(question: str, runtime: ToolRuntime[UserContext]) -> str:
        out = agent.invoke({"messages": [("user", question)]},
                           context=current(runtime))   # same user, same rules
        return out["messages"][-1].content             # only the answer
    return ask


def team(model) -> list:
    s = specialists(model)
    return [
        as_tool(s["docs"], "ask_docs_agent", "Company policy, benefits, expenses, product."),
        as_tool(s["web"], "ask_web_agent", "News, recent public facts, reading a web page."),
        as_tool(s["people"], "ask_people_agent", "Colleagues, teams and contacts."),
    ]
