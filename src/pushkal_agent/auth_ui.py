"""Google sign-in for the Streamlit screen: who may enter, and as whom.

The OAuth/OIDC flow itself is Streamlit's (st.login / st.user, configured in
.streamlit/secrets.toml, which deploy.sh writes on the server). This module
only decides, from the verified identity Google returns:

    ALLOWED_USERS="you@gmail.com:hr,friend@gmail.com"   email[:role], role
                                                        defaults to employee
An email that isn't listed is refused, and so is an unverified one: the
list is deny-by-default. Without Google configured (dev, tests) the screen
keeps its "Signed in as" demo picker.
"""
from __future__ import annotations

import os
import re

from .user_context import UserContext

ROLES = {"employee", "hr"}


def parse_allowed(spec: str | None = None) -> dict[str, str]:
    """'a@x.com:hr, b@y.com' -> {'a@x.com': 'hr', 'b@y.com': 'employee'}."""
    spec = os.getenv("ALLOWED_USERS", "") if spec is None else spec
    allowed = {}
    for item in filter(None, (p.strip() for p in spec.split(","))):
        email, _, role = item.partition(":")
        role = role.strip().lower() or "employee"
        if role not in ROLES:
            raise ValueError(f"ALLOWED_USERS: unknown role {role!r} for {email!r}")
        allowed[email.strip().lower()] = role
    return allowed


def user_from_claims(claims: dict, allowed: dict[str, str]) -> UserContext | None:
    """The signed-in user, or None if they may not use the assistant."""
    email = str(claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") is False:
        return None
    role = allowed.get(email)
    if role is None:
        return None
    name = str(claims.get("name") or claims.get("given_name") or email.split("@")[0])
    user_id = re.sub(r"[^a-z0-9]+", "-", email).strip("-")   # stable, path-safe
    return UserContext(user_id=user_id, name=name, role=role, email=email)


def google_configured(secrets) -> bool:
    """True when secrets.toml has an [auth] section with Google in it."""
    try:
        auth = secrets.get("auth") or {}
        return bool(auth.get("google", {}).get("client_id"))
    except Exception:   # no secrets file at all (dev, tests)
        return False
