"""The supervisor and its specialists (fake model, offline)."""
import pytest

from pushkal_agent.agent import build_agent
from pushkal_agent.run import thread
from pushkal_agent.user_context import DEMO_USERS

PUSHKAL, ALEX = DEMO_USERS["pushkal"], DEMO_USERS["alex"]


def run(text, user=PUSHKAL, agent=None):
    agent = agent or build_agent()
    return agent.invoke({"messages": [("user", text)]}, thread(), context=user)


def tools_used(out):
    return [c["name"] for m in out["messages"] if m.type == "ai"
            for c in m.tool_calls]


@pytest.mark.parametrize("question, specialist, expect", [
    ("What is the hotel limit per night?", "ask_docs_agent", "$220"),
    ("Who is Lee?", "ask_people_agent", "Security"),
])
def test_supervisor_delegates(question, specialist, expect):
    out = run(question)
    assert specialist in tools_used(out) and expect in out["messages"][-1].content


def test_identity_flows_into_the_specialist():
    q = "What are the salary bands?"
    assert "band" in run(q, ALEX)["messages"][-1].content.lower()
    assert "band" not in run(q, PUSHKAL)["messages"][-1].content.lower()


def test_supervisor_can_plan_with_a_todo_list():
    names = {t.name for t in build_agent().get_graph().nodes.values()
             if hasattr(t, "name")} | set(build_agent().get_graph().nodes)
    assert any("TodoList" in n for n in names)


def test_model_routing_records_its_decision(monkeypatch):
    monkeypatch.setenv("SMALL_MODEL", "fake")
    monkeypatch.setenv("LARGE_MODEL", "fake")
    out = run("Compare our leave and expense policies and plan a trip")
    assert out["model_route"].choice == "large"
    assert run("Hi")["model_route"].choice == "small"


def test_web_specialist_keeps_the_ssrf_hook_and_risk_screening():
    from pushkal_agent.agents import small_harness
    names = [getattr(m, "name", type(m).__name__) for m in small_harness()]
    assert "guard_tools" in names and "AutoModeMiddleware" in names
