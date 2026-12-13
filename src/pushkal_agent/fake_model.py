"""A test double for the model: no key, no cost, predictable.

Real runs use a real provider (see models.py). The fake model lets the app,
the tests and rehearsals run offline. It picks a tool by keywords, then
answers from the tool's result, so the whole agent loop can be demoed.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

# Which tool the fake model picks, by keywords in the user's message.
# The first rule whose tool is bound and whose pattern matches wins.
POLICY = (r"leave|holiday|expense|hotel|policy|security|pricing|handbook|"
          r"our |sick|parental|export|salary|band|travel|per diem|vpn|password|"
          r"refund|escalat|onboard|laptop|bonus")
PEOPLE = r"who is|colleague|contact|team members|which team|in the .* team"
NEWS = r"news|latest|today|web|online|this week|released"
RULES = [
    ("send_email", r"\bemail\b|\bsend\b|\bmail\b"),
    ("forget", r"\bforget\b"),
    ("remember", r"\bremember\b|note that"),
    ("recall", r"what do you (know|remember) about me|\brecall\b"),
    ("calculator", r"\d+\s*[-+*/]\s*\d+|calculate|how much is"),
    ("find_colleague", PEOPLE),
    ("ask_people_agent", PEOPLE),
    ("search_docs", POLICY),
    ("ask_docs_agent", POLICY),
    ("get_current_time", r"what time|time is it|current time"),
    ("fetch", r"https?://"),
    ("tavily_search", NEWS),
    ("ask_web_agent", NEWS),
]


def text_of(m: BaseMessage) -> str:
    c = m.content
    if isinstance(c, str):
        return c
    return " ".join(p.get("text", "") for p in c if isinstance(p, dict))


def call_id() -> str:
    return "call_" + uuid.uuid4().hex[:8]


class FakeModel(BaseChatModel):
    """Calls one bound tool when a rule matches, then answers from the
    tool result ("Here is what I found: …"); otherwise echoes."""

    tool_names: list[str] = []
    disable_streaming: bool = True  # tool calls must not be lost in streams

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools, **kwargs):
        names = [t["name"] if isinstance(t, dict)
                 else getattr(t, "name", "") or getattr(t, "__name__", "")
                 for t in tools]
        return self.model_copy(update={"tool_names": names})

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        last = messages[-1]
        if isinstance(last, ToolMessage):
            msg = AIMessage(content=f"Here is what I found: {text_of(last)[:600]}")
            return ChatResult(generations=[ChatGeneration(message=msg)])
        question = next((text_of(m) for m in reversed(messages)
                         if m.type == "human"), "")
        if "Verdict" in self.tool_names:               # LLM-as-judge
            exp = re.search(r"EXPECTED:\s*(.*)", question)
            ans = re.search(r"ANSWER:\s*([\s\S]*)", question)
            ok = bool(exp and ans and exp.group(1).strip().lower()
                      in ans.group(1).lower())
            return _result(AIMessage(content="", tool_calls=[{
                "name": "Verdict", "id": call_id(),
                "args": {"passed": ok, "reason": "fake judge: substring"}}]))
        if "MemoryUpdate" in self.tool_names:          # memory extraction
            return _result(AIMessage(content="", tool_calls=[{
                "name": "MemoryUpdate", "id": call_id(),
                "args": {"facts": fake_facts(question)}}]))
        known = self._from_memory(messages, question)
        if known:
            return _result(AIMessage(content=known))
        call = self._pick_tool(question)
        msg = (AIMessage(content="", tool_calls=[call]) if call else
               AIMessage(content=f"(fake model) You asked: {question[:200]}"))
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def _from_memory(self, messages, question: str) -> str | None:
        """Answer a question about the user from facts in the prompt."""
        system = " ".join(text_of(m) for m in messages if m.type == "system")
        m = re.search(r"from earlier chats: (.*)", system)
        about_me = re.search(r"\b(am i|my|about me|do you know)\b",
                             question.lower())
        if m and about_me and not re.search(r"\b(remember|forget)\b",
                                             question.lower()):
            return f"From what I remember: {m.group(1)}"
        return None

    def _pick_tool(self, question: str) -> dict[str, Any] | None:
        q = question.lower()
        for name, pattern in RULES:
            if name in self.tool_names and re.search(pattern, q):
                return {"name": name, "args": tool_args(name, question),
                        "id": call_id()}
        return None


def _result(msg: AIMessage) -> ChatResult:
    return ChatResult(generations=[ChatGeneration(message=msg)])


def fake_facts(message: str) -> list[str]:
    """What a real model would extract: first-person statements."""
    text = re.search(r"User's message: (.*)", message, re.S)
    text = (text.group(1) if text else message).strip()
    parts = re.split(r"[.!;]\s+|\s+and\s+(?=i\b)", text, flags=re.I)
    return [p.strip().rstrip(".") for p in parts
            if re.match(r"(?i)(i|i'm|my)\b", p.strip()) and "?" not in p]


def tool_args(name: str, question: str) -> dict[str, Any]:
    if name == "calculator":
        m = re.search(r"[\d.]+\s*[-+*/]\s*[\d.()+\-*/\s]+", question)
        return {"expression": (m.group(0) if m else "1+1").strip()}
    if name in ("search_docs", "tavily_search"):
        return {"query": question[:200]}
    if name == "find_colleague":
        m = re.search(r"who is (\w+)|contact (\w+)|colleague (\w+)", question,
                      re.I)
        return {"name": next((g for g in (m.groups() if m else ()) if g),
                             "Sam")}
    if name == "send_email":
        to = re.search(r"[\w.+-]+@[\w.-]+", question)
        return {"to": to.group(0).rstrip(".") if to else "team@pvlabs.example",
                "subject": "Note from the assistant", "body": question[:300]}
    if name == "remember":
        return {"fact": re.sub(r"(?i).*?(remember( that)?|note that)\s*", "",
                               question, count=1)[:200] or question}
    if name == "recall":
        return {}
    if name == "forget":
        return {"about": re.sub(r"(?i).*?forget( that| about)?\s*", "",
                                question, count=1).strip(" ?.")[:80]}
    if name == "get_current_time":
        return {"timezone": "Asia/Kolkata"}
    if name == "fetch":
        return {"url": re.search(r"https?://\S+", question).group(0)}
    return {"question": question[:300]}
