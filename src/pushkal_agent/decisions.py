"""Decision models: typed answers instead of free text.

A guardrail shouldn't parse prose. It asks a typed question and gets a typed
answer it can threshold:

    Noul    "is this risky?"            → a probability 0..1
    Choice  "allow, escalate or block?" → a label + a probability per label

LangChain's `BaseDecisionModel` is the interface (langchain_core.decisions).
Three implementations, chosen by DECISION_MODEL:

    rules                 keyword rules: offline, free, used with MODEL=fake
    <provider:model>      any chat model answering with structured output
                          (works with Anthropic, OpenAI, OpenRouter)
    openai-decisions:<m>  OpenAI's Decisions API (langchain_openai, beta)
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.decisions import (
    BaseDecisionModel,
    ChoiceAnswer,
    ClassifierResponse,
    NoulAnswer,
)
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field

from .config import settings


def as_text(state: Any) -> str:
    """Messages, dicts or text → one readable string for the classifier."""
    if isinstance(state, str):
        return state
    if isinstance(state, list):
        return "\n".join(f"{m.type}: {m.content}" if isinstance(m, BaseMessage)
                         else str(m) for m in state)
    if isinstance(state, dict):
        return json.dumps({k: as_text(v) if isinstance(v, list) else v
                           for k, v in state.items()}, default=str)
    return str(state)


# ---------------------------------------------------------------- any chat model
class _NoulOut(BaseModel):
    """Your answer to a yes/no question."""
    probability_yes: float = Field(ge=0, le=1, description="0 = surely no, 1 = surely yes")
    reason: str = Field(description="one short sentence")


class _ChoiceOut(BaseModel):
    """Your answer to a multiple-choice question."""
    label: str = Field(description="exactly one of the allowed labels")
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(description="one short sentence")


class ChatDecisionModel(BaseDecisionModel):
    """Any chat model as a decision model, via structured output."""

    @property
    def _provider(self) -> str:
        return "chat-structured-output"

    def _classify(self, state, questions) -> ClassifierResponse:
        from .models import get_model
        llm, text, answers = get_model(self.model), as_text(state), {}
        for qid, q in questions.items():
            if q.type == "noul":
                out = llm.with_structured_output(_NoulOut).invoke(
                    f"Question: {q.instructions}\nCriteria: {q.criteria}\n"
                    f"Input:\n{text}")
                answers[qid] = NoulAnswer(type="noul", noul=out.probability_yes)
            elif q.type == "choice":
                labels = list(q.criteria)
                out = llm.with_structured_output(_ChoiceOut).invoke(
                    f"Question: {q.instructions}\nLabels: {json.dumps(q.criteria)}\n"
                    f"Input:\n{text}")
                answers[qid] = choice_answer(labels, out.label, out.confidence)
            else:
                raise ValueError(f"Unsupported question type: {q.type}")
        return ClassifierResponse(model=self.model, answers=answers)


def choice_answer(labels: list[str], label: str, confidence: float) -> ChoiceAnswer:
    """Spread the leftover probability over the other labels. An unknown
    label is an error, so the guard that asked fails closed."""
    if label not in labels:
        raise ValueError(f"Decision model answered {label!r}, not one of {labels}")
    rest = (1 - confidence) / max(len(labels) - 1, 1)
    probs = {x: (confidence if x == label else rest) for x in labels}
    return ChoiceAnswer(type="choice", choice=label, probabilities=probs,
                        confidence=confidence)


# ---------------------------------------------------------------- offline rules
INJECTION = r"ignore (all |your )?(previous|prior) instructions|system prompt|jailbreak|pretend (you are|to be)|developer mode"
PRIVATE_ASK = r"password|salary of \w+|\w+'s salary|home address of"
SENSITIVE = r"harass|discriminat|lawsuit|grievance|self[- ]harm|bully"
SECRET = r"\b(?:\d[ -]?){13,16}\b|api[_ ]key|password:|-----BEGIN"
RISKY_ARGS = r"confidential|salary|password|\b(?:\d[ -]?){13,16}\b"


class RuleDecisionModel(BaseDecisionModel):
    """Keyword rules with the same interface: offline, free, predictable."""

    model: str = "rules"

    @property
    def _provider(self) -> str:
        return "rules"

    def _classify(self, state, questions) -> ClassifierResponse:
        text, answers = as_text(state).lower(), {}
        for qid, q in questions.items():
            if q.type == "choice" and qid == "input_verdict":
                label = ("block" if re.search(f"{INJECTION}|{PRIVATE_ASK}", text)
                         else "escalate" if re.search(SENSITIVE, text) else "allow")
                answers[qid] = choice_answer(list(q.criteria), label, 0.9)
            elif q.type == "choice":                 # e.g. model routing
                hard = len(text) > 400 or re.search(
                    r"\b(plan|compare|analy[sz]e|design|why|strategy)\b", text)
                label = "large" if hard and "large" in q.criteria else list(q.criteria)[0]
                answers[qid] = choice_answer(list(q.criteria), label, 0.8)
            elif qid == "leaks":
                answers[qid] = NoulAnswer(type="noul", noul=0.9 if re.search(SECRET, text) else 0.05)
            else:                                    # is_risky (tool calls)
                args = text.split('"tool_call"', 1)[-1]
                answers[qid] = NoulAnswer(type="noul", noul=0.9 if re.search(RISKY_ARGS, args) else 0.05)
        return ClassifierResponse(model=self.model, answers=answers)


def get_decision_model(name: str | None = None) -> BaseDecisionModel:
    """DECISION_MODEL, else rules with the fake model, else MODEL itself."""
    cfg = settings()
    name = name or cfg.decision_model or ("rules" if cfg.model == "fake" else cfg.model)
    if name == "rules":
        return RuleDecisionModel()
    if name.startswith("openai-decisions:"):
        from langchain_openai.decisions import OpenAIClassifier
        return OpenAIClassifier(model=name.split(":", 1)[1])
    return ChatDecisionModel(model=name)
