"""Every test runs offline: fake model, only our local MCP server."""
import pytest

from pushkal_agent.mcp_tools import load_mcp


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL", "fake")
    monkeypatch.setenv("MCP_SERVERS", "directory")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "state.sqlite"))
    load_mcp.cache_clear()
    yield
    load_mcp.cache_clear()
