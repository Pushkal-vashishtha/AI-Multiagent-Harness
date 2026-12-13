"""Long-term memory: what the assistant knows about each user, across chats.

Three parts:
1. WRITE: after every run, a small model reads the user's message and saves
   lasting facts ("works on the Platform team"). No "remember" needed.
2. READ: before every model call, the most relevant facts go into the prompt
   (see middleware.make_profile).
3. CONTROL: the user can ask to remember, recall or forget, and see and delete
   facts in the app.

Facts live in the store under ("memories", user_id); chat titles under
("threads", user_id).
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from langchain.agents.middleware import after_agent
from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from .user_context import UserContext, current

log = logging.getLogger(__name__)
FIRST_PERSON = re.compile(r"\b(i|i'm|im|my|me|mine)\b", re.I)
GUARDS = {"input_guard", "output_guard"}            # see guardrails.py
CARD = re.compile(r"\b(?:\d[ -]?){13,16}\b")        # never store card numbers


class MemoryUpdate(BaseModel):
    """Lasting facts about the user, worth remembering in future chats."""

    facts: list[str] = Field(default_factory=list, description=(
        "Short facts the user stated about themselves: role, team, location, "
        "preferences, projects. Empty if there are none."))


EXTRACT = """Read the user's message and list lasting facts about the user.
Only facts they stated about themselves. Skip questions, one-off requests,
and anything already known.
Already known: {known}
User's message: {message}"""


# ---------------------------------------------------------------- store helpers
def facts(store, user_id: str) -> list[dict]:
    items = store.search(("memories", user_id), limit=200)
    return sorted(({"key": i.key, **i.value} for i in items),
                  key=lambda f: f.get("created", 0))


def save_fact(store, user_id: str, fact: str, source: str = "") -> bool:
    """Save one fact unless it's already known. True if saved."""
    fact = CARD.sub("[REDACTED]", fact.strip().rstrip("."))
    known = {f["fact"].lower() for f in facts(store, user_id)}
    if not fact or fact.lower() in known:
        return False
    store.put(("memories", user_id), uuid.uuid4().hex,
              {"fact": fact, "source": source, "created": time.time()})
    return True


def relevant(store, user_id: str, question: str, k: int = 5) -> list[str]:
    """The k facts that share most words with the question, newest first on
    ties. (Production: semantic search with an embedding index.)"""
    words = set(re.findall(r"[a-z]{3,}", question.lower()))
    ranked = sorted(facts(store, user_id), reverse=True, key=lambda f: (
        len(words & set(re.findall(r"[a-z]{3,}", f["fact"].lower()))),
        f.get("created", 0)))
    return [f["fact"] for f in ranked[:k]]


def save_thread(store, user_id: str, thread_id: str, title: str) -> None:
    store.put(("threads", user_id), thread_id,
              {"title": title[:40], "updated": time.time()})


def threads(store, user_id: str) -> list[dict]:
    items = store.search(("threads", user_id), limit=100)
    return sorted(({"id": i.key, **i.value} for i in items),
                  key=lambda t: -t["updated"])


# ---------------------------------------------------------------- write (automatic)
def make_memory_writer(model):
    """After each run: extract lasting facts from the user's message."""
    extractor = model.with_structured_output(MemoryUpdate)

    @after_agent
    def write_memories(state, runtime) -> None:
        store = runtime.store
        if state["messages"][-1].name in GUARDS:
            return None              # a guardrail stopped this turn: save nothing
        human = next((m for m in reversed(state["messages"])
                      if m.type == "human"), None)
        text = str(human.content).strip() if human else ""
        if store is None or human is None or not FIRST_PERSON.search(text) \
                or text.endswith("?"):
            return None              # cheap filter: no "I/my/me", or a question: no call
        user = current(runtime)
        known = [f["fact"] for f in facts(store, user.user_id)]
        try:
            update = extractor.invoke(EXTRACT.format(
                known="; ".join(known) or "nothing", message=human.content))
        except Exception:  # noqa: BLE001 - memory must never break a chat
            log.exception("memory extraction failed")
            return None
        for fact in update.facts:
            save_fact(store, user.user_id, fact, source="auto")
        return None

    return write_memories


# ---------------------------------------------------------------- control (tools)
@tool
def remember(fact: str, runtime: ToolRuntime[UserContext]) -> str:
    """Save a fact or preference about the user when they ask you to
    remember something, e.g. 'prefers short answers'."""
    if runtime.store is None:
        return "Long-term memory is off."
    saved = save_fact(runtime.store, current(runtime).user_id, fact, "tool")
    return f"Saved: {fact}" if saved else f"Already known: {fact}"


@tool
def recall(runtime: ToolRuntime[UserContext]) -> str:
    """List everything you remember about the user."""
    if runtime.store is None:
        return "Long-term memory is off."
    known = facts(runtime.store, current(runtime).user_id)
    return "\n".join(f"- {f['fact']}" for f in known) or "Nothing yet."


@tool
def forget(about: str, runtime: ToolRuntime[UserContext]) -> str:
    """Forget remembered facts that mention `about`, when the user asks."""
    if runtime.store is None:
        return "Long-term memory is off."
    user = current(runtime).user_id
    gone = [f for f in facts(runtime.store, user)
            if about.lower() in f["fact"].lower()]
    for f in gone:
        runtime.store.delete(("memories", user), f["key"])
    return f"Forgot {len(gone)} fact(s) about {about}."


MEMORY_TOOLS = [remember, recall, forget]
