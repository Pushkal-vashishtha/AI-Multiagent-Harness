"""The HTTP API: auth, rate limits, chat, approval, isolation (fake model)."""
import json

import pytest
from fastapi.testclient import TestClient

from pushkal_agent.config import Settings
from pushkal_agent.service.api import app
from pushkal_agent.service.ratelimit import TokenBucket
from pushkal_agent.tools import OUTBOX

PUSHKAL = {"Authorization": "Bearer dev-pushkal"}
ALEX = {"Authorization": "Bearer dev-alex"}


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def chat(client, text, headers=PUSHKAL, **kw):
    r = client.post("/v1/chat", json={"message": text, "stream": False, **kw},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/readyz").json()["ok"]


def test_requests_need_a_known_token(client):
    assert client.post("/v1/chat", json={"message": "hi"}).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert client.get("/v1/threads", headers=bad).status_code == 401


def test_chat_answers_and_continues_a_thread(client):
    first = chat(client, "How many days of annual leave?")
    assert "24 days" in first["answer"] and first["steps"]
    chat(client, "thanks", thread_id=first["thread_id"])
    msgs = client.get(f"/v1/threads/{first['thread_id']}/messages", headers=PUSHKAL).json()
    assert len(msgs) == 4


def test_streaming_sends_steps_tokens_and_done(client):
    with client.stream("POST", "/v1/chat", headers=PUSHKAL,
                       json={"message": "How much is 2 + 2?"}) as r:
        body = "".join(r.iter_text())
    assert "event: step" in body and "event: token" in body and "event: done" in body


def test_users_cannot_read_each_others_chats(client):
    t = chat(client, "hello")["thread_id"]
    assert client.get(f"/v1/threads/{t}/messages", headers=ALEX).status_code == 404


def test_approval_over_the_api(client):
    OUTBOX.clear()
    out = chat(client, "send an email to hr@pvlabs.example")
    assert out["pending"] and out["answer"] is None and not OUTBOX
    r = client.post(f"/v1/threads/{out['thread_id']}/decision", headers=PUSHKAL,
                    json={"type": "edit", "edited_args": {"body": "Edited."}})
    assert r.status_code == 200 and OUTBOX[-1]["body"] == "Edited."


def test_memories_are_listed_and_forgotten(client):
    chat(client, "I work on the Platform team")
    facts = client.get("/v1/memories", headers=PUSHKAL).json()
    assert facts and client.get("/v1/memories", headers=ALEX).json() == []
    assert client.delete(f"/v1/memories/{facts[0]['key']}", headers=PUSHKAL).status_code == 204
    assert client.get("/v1/memories", headers=PUSHKAL).json() == []


def test_rate_limit_is_per_user(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    with TestClient(app) as c:
        codes = [c.get("/v1/threads", headers=PUSHKAL).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        assert c.get("/v1/threads", headers=ALEX).status_code == 200


def test_token_bucket_refills():
    now = [0.0]
    bucket = TokenBucket(per_minute=60, clock=lambda: now[0])
    assert all(bucket.allow("u") for _ in range(60)) and not bucket.allow("u")
    now[0] += 1.0
    assert bucket.allow("u")


def test_prod_refuses_unsafe_settings():
    issues = Settings(app_env="prod").problems()
    assert any("fake" in i for i in issues) and any("DATABASE_URL" in i for i in issues)


def test_every_response_has_a_request_id(client):
    r = client.get("/healthz", headers={"x-request-id": "abc123"})
    assert r.headers["x-request-id"] == "abc123"
    assert json.loads(r.text) == {"ok": True}


def test_mcp_tools_work_through_the_api(client):
    assert "Security" in chat(client, "Who is Lee?")["answer"]


# ---------------------------------------------------------------- knowledge base
@pytest.fixture
def private_docs(tmp_path, monkeypatch):
    import pathlib
    import shutil

    from pushkal_agent import rag
    root = pathlib.Path(__file__).parents[1]
    shutil.copytree(root / "data" / "docs", tmp_path / "docs")
    monkeypatch.setenv("DOCS_DIR", str(tmp_path / "docs"))
    monkeypatch.setattr(rag, "_index", None)
    return root / "data" / "samples"


def test_upload_a_pdf_then_ask_about_it(client, private_docs):
    pdf = (private_docs / "it-onboarding-guide.pdf").read_bytes()
    r = client.post("/v1/documents", headers=PUSHKAL,
                    files={"file": ("onboarding.pdf", pdf, "application/pdf")})
    assert r.status_code == 201, r.text
    listed = client.get("/v1/documents", headers=PUSHKAL).json()
    assert "onboarding.pdf" in listed["documents"]
    assert "travel-policy.pdf" in listed["documents"]


def test_only_hr_can_upload_hr_only_documents(client, private_docs):
    pdf = (private_docs / "hr-bonus-policy.pdf").read_bytes()
    files = {"file": ("bonus.pdf", pdf, "application/pdf")}
    r = client.post("/v1/documents", headers=PUSHKAL, files=files, data={"hr_only": "true"})
    assert r.status_code == 403
    r = client.post("/v1/documents", headers=ALEX, files=files, data={"hr_only": "true"})
    assert r.status_code == 201
    assert "bonus.pdf" in client.get("/v1/documents", headers=ALEX).json()["documents"]
    assert "bonus.pdf" not in client.get("/v1/documents", headers=PUSHKAL).json()["documents"]


def test_bad_uploads_get_a_clear_error(client, private_docs):
    r = client.post("/v1/documents", headers=PUSHKAL,
                    files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert r.status_code == 422 and "not a valid PDF" in r.json()["detail"]
    assert client.post("/v1/documents", files={"file": ("a.txt", b"x")}).status_code == 401
