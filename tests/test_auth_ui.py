"""Who may use the screen after Google sign-in: deny by default."""
import pytest

from pushkal_agent.auth_ui import google_configured, parse_allowed, user_from_claims

ALLOWED = parse_allowed("Pushkal@Gmail.com:hr, friend@example.com")


def test_allow_list_parses_roles_and_lowercases_emails():
    assert ALLOWED == {"pushkal@gmail.com": "hr", "friend@example.com": "employee"}
    assert parse_allowed("") == {}
    with pytest.raises(ValueError, match="unknown role"):
        parse_allowed("a@b.com:admin")


def test_listed_verified_user_gets_their_role():
    user = user_from_claims({"email": "pushkal@gmail.com", "email_verified": True,
                             "name": "Pushkal V"}, ALLOWED)
    assert user.role == "hr" and user.name == "Pushkal V"
    assert user.user_id == "pushkal-gmail-com" and user.email == "pushkal@gmail.com"


@pytest.mark.parametrize("claims", [
    {"email": "stranger@gmail.com", "email_verified": True},      # not listed
    {"email": "pushkal@gmail.com", "email_verified": False},      # unverified
    {"name": "no email"},                                         # no email
])
def test_everyone_else_is_refused(claims):
    assert user_from_claims(claims, ALLOWED) is None


def test_an_empty_allow_list_refuses_everyone():
    assert user_from_claims({"email": "pushkal@gmail.com"}, {}) is None


def test_google_is_only_on_when_configured():
    assert google_configured({"auth": {"google": {"client_id": "x"}}})
    assert not google_configured({})
    assert not google_configured({"auth": {"redirect_uri": "x"}})

    class NoFile:
        def get(self, key):
            raise FileNotFoundError("no secrets.toml")
    assert not google_configured(NoFile())
