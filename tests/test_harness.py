"""The harness: each layer, and what it does to a run (fake model)."""
from pushkal_agent.agent import build_agent
from pushkal_agent.config import Settings
from pushkal_agent.middleware import harness, is_private_url
from pushkal_agent.models import get_model
from pushkal_agent.run import thread
from pushkal_agent.user_context import DEMO_USERS

PUSHKAL = DEMO_USERS["pushkal"]


def ask(text):
    return build_agent().invoke({"messages": [("user", text)]}, thread(),
                               context=PUSHKAL)


def test_harness_has_every_layer_in_order():
    names = [type(m).__name__ for m in harness(get_model(), "p", Settings())]
    assert names[2:] == [
        "PIIMiddleware", "ModelCallLimitMiddleware", "ToolCallLimitMiddleware",
        "ModelRetryMiddleware", "ToolErrorMiddleware", "ToolRetryMiddleware",
        names[8], "ContextEditingMiddleware", "SummarizationMiddleware"]


def test_optional_layers_only_when_configured():
    layers = harness(get_model(), "p", Settings(backup_model="fake"))
    assert type(layers[-1]).__name__ == "ModelFallbackMiddleware"


def test_card_numbers_are_redacted_before_the_model_sees_them():
    out = ask("calculate 2 + 2, card 4111 1111 1111 1111")
    assert "[REDACTED_CREDIT_CARD]" in out["messages"][0].content


def test_tool_errors_become_messages_not_crashes():
    out = ask("calculate 2 * (3 + 4")
    assert "calculator failed" in out["messages"][-2].content


def test_internal_addresses_are_never_fetched():
    assert is_private_url("http://localhost:8080/admin")
    assert is_private_url("http://169.254.169.254/latest/meta-data")


def test_a_flaky_tool_is_retried_before_it_becomes_an_error():
    from langchain.agents import create_agent
    from langchain.tools import tool
    calls = []

    @tool
    def calculator(expression: str) -> str:
        """Fails once, then works."""
        calls.append(expression)
        if len(calls) == 1:
            raise ConnectionError("blip")
        return "4"

    agent = create_agent(get_model(), tools=[calculator],
                         middleware=harness(get_model(), "p", Settings()))
    out = agent.invoke({"messages": [("user", "calculate 2 + 2")]},
                       context=PUSHKAL)
    assert len(calls) == 2 and "4" in out["messages"][-1].content


def test_ipv6_loopback_is_private():
    assert is_private_url("http://[::1]:8080/")
