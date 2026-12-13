"""Tracing and evals (fake model; Langfuse off unless keys are set)."""
from pushkal_agent import observability
from pushkal_agent.agent import build_agent
from pushkal_agent.evals import run as run_evals
from pushkal_agent.observability import Trace, traced
from pushkal_agent.run import thread
from pushkal_agent.user_context import DEMO_USERS


def test_trace_records_every_model_and_tool_call():
    trace = Trace()
    agent = build_agent(trace=trace)
    agent.invoke({"messages": [("user", "How much is 24 * 3 + 5?")]}, thread(),
                 context=DEMO_USERS["pushkal"])
    steps = [e["step"] for e in trace.events]
    assert steps.count("model") >= 2 and "tool:calculator" in steps


def test_langfuse_is_off_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    observability.langfuse_handler.cache_clear()
    cfg = {"configurable": {"thread_id": "t"}}
    assert traced(cfg, user_id="u", thread_id="t") == cfg


def test_langfuse_groups_runs_by_chat_and_user(monkeypatch):
    monkeypatch.setattr(observability, "langfuse_handler", lambda: "handler")
    cfg = traced({"configurable": {"thread_id": "t1"}}, user_id="pushkal",
                 thread_id="t1", tags=["app"])
    assert cfg["callbacks"] == ["handler"]
    assert cfg["metadata"]["langfuse_session_id"] == "t1"
    assert cfg["metadata"]["langfuse_user_id"] == "pushkal"


def test_every_golden_case_passes_every_trial():
    results = run_evals(trials=2)
    assert all(r["all_passed"] for r in results), results
