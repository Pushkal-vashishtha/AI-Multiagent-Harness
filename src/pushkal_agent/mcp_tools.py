"""Tools from MCP servers: other programs that serve tools to any agent.

MCP (Model Context Protocol) is a standard plug. We connect to each server in
MCP_SERVERS, ask it which tools it has, and hand those tools to the agent.

    directory  our own server (servers/directory_server.py), stdio, no key
    tavily     Tavily's hosted server, web search + page extract
               (TAVILY_API_KEY sent in a header; works with limits without one)
    time       the reference time server, run with uvx, no key
    fetch      the reference fetch server (read a web page), run with uvx, no key

Design: each server is optional. One that is down or misconfigured is
reported and skipped; the agent keeps working with the rest.
"""
from __future__ import annotations

import asyncio
import functools
import shutil
import sys
from dataclasses import dataclass

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from .config import ROOT, settings

TAVILY_URL = "https://mcp.tavily.com/mcp/"


def server_config(name: str) -> dict | None:
    """How to reach one server, or None if it can't be configured here."""
    if name == "directory":
        return {"transport": "stdio", "command": sys.executable,
                "args": [str(ROOT / "servers" / "directory_server.py")]}
    if name == "tavily":
        key = settings().tavily_api_key
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return {"transport": "streamable_http", "url": TAVILY_URL,
                "headers": headers}
    if name in ("time", "fetch"):
        uvx = shutil.which("uvx")
        return uvx and {"transport": "stdio", "command": uvx,
                        "args": [f"mcp-server-{name}"]}
    return None


@dataclass
class ServerStatus:
    name: str
    ok: bool
    tools: list[str]
    error: str = ""


@functools.cache
def load_mcp() -> tuple[tuple[StructuredTool, ...], tuple[ServerStatus, ...]]:
    """Connect to every configured server once per process. Each tool is
    tagged with its server in `metadata["mcp_server"]`."""
    tools, report = [], []
    for name in settings().mcp_servers:
        cfg = server_config(name)
        if cfg is None:
            report.append(ServerStatus(name, False, [], "not available here"))
            continue
        try:
            found = asyncio.run(asyncio.wait_for(
                MultiServerMCPClient({name: cfg}).get_tools(), 60))
        except Exception as e:  # noqa: BLE001 - one bad server must not stop us
            error = f"{type(e).__name__}: {e}"[:200]
            report.append(ServerStatus(name, False, [], error))
            continue
        tools += [with_sync(t, name) for t in found]
        report.append(ServerStatus(name, True, [t.name for t in found]))
    return tuple(tools), tuple(report)


def mcp_tools(*servers: str) -> list[StructuredTool]:
    """All MCP tools, or only those from the named servers."""
    return [t for t in load_mcp()[0]
            if not servers or t.metadata["mcp_server"] in servers]


def mcp_status() -> list[ServerStatus]:
    return list(load_mcp()[1])


def with_sync(t: StructuredTool, server: str = "") -> StructuredTool:
    """Adapter: MCP tools are async-only; our agent also calls them sync."""
    def run(**kwargs):
        return asyncio.run(t.coroutine(**kwargs))  # (content, artifact)
    return StructuredTool(name=t.name, description=t.description,
                          args_schema=t.args_schema, func=run,
                          coroutine=t.coroutine,
                          response_format=t.response_format,
                          metadata={**(t.metadata or {}), "mcp_server": server})
