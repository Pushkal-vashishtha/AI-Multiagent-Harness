"""Who is asking, from a bearer token. The agent never sees the token.

API_TOKENS="tok-1:pushkal,tok-2:alex". In dev, with API_TOKENS empty, the
demo tokens "dev-pushkal" and "dev-alex" work. In prod they never do.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Header, HTTPException

from ..config import settings
from ..user_context import DEMO_USERS, UserContext


def token_table() -> dict[str, str]:
    cfg = settings()
    if cfg.api_tokens:
        pairs = (p.split(":", 1) for p in cfg.api_tokens.split(",") if ":" in p)
        return {t.strip(): u.strip() for t, u in pairs}
    if cfg.app_env == "prod":
        return {}
    return {f"dev-{u}": u for u in DEMO_USERS}


def current_user(authorization: Annotated[str, Header()] = "") -> UserContext:
    """FastAPI dependency: 401 unless the token maps to a known user."""
    token = authorization.removeprefix("Bearer ").strip()
    user_id = token_table().get(token)
    if user_id not in DEMO_USERS:
        raise HTTPException(401, "Missing or unknown bearer token")
    return DEMO_USERS[user_id]
