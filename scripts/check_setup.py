"""Check your setup before you start:  uv run python scripts/check_setup.py

Prints what is configured and tries each connection. Never prints keys.
"""
from __future__ import annotations

import os
import sys

from pushkal_agent.config import ROOT, settings
from pushkal_agent.mcp_tools import mcp_status
from pushkal_agent.models import PROVIDERS, describe, get_model

OK, WARN, FAIL = "✅", "⚠️ ", "❌"


def line(mark: str, what: str, detail: str = "") -> None:
    print(f"{mark} {what}" + (f"  ·  {detail}" if detail else ""))


def check_python() -> None:
    v = sys.version_info
    line(OK if v >= (3, 11) else FAIL, "Python", f"{v.major}.{v.minor}")


def check_env_file() -> None:
    found = (ROOT / ".env").exists()
    line(OK if found else WARN, ".env file",
         "found" if found else "missing: cp .env.example .env")


def check_model() -> None:
    cfg = settings()
    provider = cfg.model.split(":", 1)[0]
    key = PROVIDERS.get(provider)
    if key and not os.getenv(key):
        line(FAIL, f"Model {cfg.model}", f"{key} is empty in .env")
        return
    if provider in PROVIDERS and key is None:
        line(OK, f"{provider} key", "none needed: uses AWS credentials "
             "(IAM role, or your AWS profile / AWS_REGION locally)")
    try:
        model = get_model()
        answer = model.invoke("Reply with the single word: ready").content
        line(OK, f"Model {describe(model)}", str(answer)[:60])
    except Exception as e:  # noqa: BLE001 - report any provider error
        line(FAIL, f"Model {cfg.model}", f"{type(e).__name__}: {str(e)[:120]}")


def check_mcp() -> None:
    if "tavily" in settings().mcp_servers and not settings().tavily_api_key:
        line(WARN, "Tavily key", "empty: search works with limits; get a free key at tavily.com")
    for srv in mcp_status():
        line(OK if srv.ok else FAIL, f"MCP {srv.name}",
             ", ".join(srv.tools) if srv.ok else srv.error)


def check_langfuse() -> None:
    from pushkal_agent.observability import langfuse_enabled
    if not langfuse_enabled():
        line(WARN, "Langfuse", "off: add LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY to trace runs")
        return
    try:
        from langfuse import get_client
        ok = get_client().auth_check()
        line(OK if ok else FAIL, "Langfuse", os.getenv("LANGFUSE_BASE_URL", "cloud"))
    except Exception as e:  # noqa: BLE001
        line(FAIL, "Langfuse", f"{type(e).__name__}: {str(e)[:120]}")


CHECKS = [check_python, check_env_file, check_model, check_mcp, check_langfuse]

if __name__ == "__main__":
    for check in CHECKS:
        check()
