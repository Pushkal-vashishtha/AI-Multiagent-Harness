"""The agent's tools: its "hands".

Each tool is a typed Python function with a docstring. The docstring is the
tool's description: the model reads it to decide when to call the tool.
Tools that need to know who is asking take `runtime: ToolRuntime`; the model
never sees that argument.
"""
from __future__ import annotations

import ast
import operator
import re

from langchain.tools import ToolRuntime, tool

from .docs_source import load_docs
from .user_context import UserContext, current

STOPWORDS = {"the", "are", "what", "how", "many", "much", "does", "our",
             "can", "for", "with", "about", "get", "have", "and", "you"}


def _chunks(docs):
    """Split every doc into sections (one per '## heading'), with access.
    `docs` is (name, text) pairs from docs_source: a folder or S3."""
    for name, text in docs:
        stem = name.removesuffix(".md")
        access = "hr" if "<!-- access: hr -->" in text else "all"
        for part in re.split(r"\n(?=## )", text):
            body = [ln for ln in part.splitlines()
                    if ln.strip() and not ln.startswith(("#", "<!--"))]
            if not body:
                continue  # a title with no text answers nothing
            heads = [ln for ln in part.splitlines() if ln.startswith("#")]
            title = heads[0].lstrip("# ") if heads else stem
            yield name, title, part.strip(), access


@tool
def search_docs(query: str, runtime: ToolRuntime[UserContext]) -> str:
    """Search PV Labs' internal docs (leave, expenses, security, HR,
    product FAQ, IT helpdesk runbook, customer support playbook). Use for
    any question about company policy, IT problems or customer support."""
    role = current(runtime).role
    words = set(re.findall(r"[a-z]{3,}", query.lower())) - STOPWORDS
    scored = []
    for name, title, text, access in _chunks(load_docs()):
        if access == "hr" and role != "hr":
            continue  # permission-aware retrieval: filter BEFORE ranking
        hits = sum(len(re.findall(rf"\b{w}", text.lower())) for w in words)
        if hits:
            scored.append((hits, name, title, text))
    if not scored:
        return "No matching section in the docs you can access."
    best = sorted(scored, reverse=True)[:2]
    return "\n\n".join(f"[{n} · {t}]\n{body}" for _, n, t, body in best)


OUTBOX: list[dict] = []  # demo: "sent" emails land here, not in a mailbox


@tool
def send_email(to: str, subject: str, body: str,
               runtime: ToolRuntime[UserContext]) -> str:
    """Send an email from the current user. A real-world action:
    it can't be undone."""
    sender = current(runtime).email
    OUTBOX.append({"from": sender, "to": to, "subject": subject,
                   "body": body})
    return f"Email sent to {to} (from {sender})."


OPS = {ast.Add: operator.add, ast.Sub: operator.sub,
       ast.Mult: operator.mul, ast.Div: operator.truediv}


@tool
def calculator(expression: str) -> str:
    """Do exact arithmetic, e.g. '24 * 0.8 + 5'. Only + - * / and numbers."""
    def ev(node):
        num = isinstance(node, ast.Constant)
        if num and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](ev(node.left), ev(node.right))
        raise ValueError("Only + - * / and numbers are allowed")
    return f"{ev(ast.parse(expression, mode='eval').body):g}"


TOOLS = [search_docs, calculator, send_email]
