"""Who is asking. Passed to every run as `context=` and read by tools and
middleware through `runtime.context`. It never enters the model's messages,
so the model can't fake it."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UserContext:
    user_id: str = "pushkal"
    name: str = "Pushkal"
    role: str = "employee"           # "employee" or "hr"
    email: str = "pushkal@pvlabs.example"


DEMO_USERS = {
    "pushkal": UserContext(),
    "alex": UserContext("alex", "Alex", "hr", "alex@pvlabs.example"),
}


def current(runtime) -> UserContext:
    """The run's user, or a safe default when none was passed."""
    ctx = getattr(runtime, "context", None)
    return ctx if isinstance(ctx, UserContext) else UserContext()
