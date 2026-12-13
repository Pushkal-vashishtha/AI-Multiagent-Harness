"""The agent's tools: its "hands".

Each tool is a typed Python function with a docstring. The docstring is the
tool's description: the model reads it to decide when to call the tool.
Tools that need to know who is asking take `runtime: ToolRuntime`; the model
never sees that argument.
"""
from __future__ import annotations

import ast
import operator

from langchain.tools import ToolRuntime, tool

from . import rag
from .user_context import UserContext, current


@tool
def search_docs(query: str, runtime: ToolRuntime[UserContext]) -> str:
    """Search PV Labs' internal docs (leave, expenses, security, HR,
    product FAQ, IT helpdesk runbook, customer support playbook). Use for
    any question about company policy, IT problems or customer support."""
    role = current(runtime).role
    # hybrid retrieval (keywords + vectors); HR-only chunks are filtered out
    # BEFORE ranking, so they can't leak through either ranking
    best = rag.search(query, role)
    if not best:
        return "No matching section in the docs you can access."
    return "\n\n".join(f"[{c.doc} · {c.title}]\n{c.text}" for c in best)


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
