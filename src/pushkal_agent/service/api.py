"""The Pushkal AI Assistant as an HTTP API.

    POST   /v1/chat                       send a message (SSE stream or JSON)
    POST   /v1/threads/{id}/decision      approve / edit / reject a paused action
    GET    /v1/threads                    your chats
    GET    /v1/threads/{id}/messages      one chat's messages
    GET    /v1/memories                   what the assistant remembers about you
    DELETE /v1/memories/{key}             forget one fact
    GET    /healthz  /readyz              liveness and readiness probes

Every request: a request id, a bearer token → user, a per-user rate limit.
The agent and its databases are built once, at startup (lifespan).
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel

from .. import rag
from ..agent import build_agent
from ..config import load_aws_secrets, settings
from ..docs_source import UploadError, load_docs, save_upload
from ..memory import facts, save_thread, threads
from ..observability import Trace
from ..persistence import State, is_ready, open_state
from ..run import stream_run, thread
from ..user_context import UserContext
from .auth import current_user
from .logs import request_id, setup_logging
from .ratelimit import RateLimiter, make_limiter

log = logging.getLogger("pushkal_agent.api")


@dataclass
class Services:
    agent: object
    state: State
    limiter: RateLimiter
    trace: Trace


def build_services() -> Services:
    if names := load_aws_secrets():     # no-op unless AWS_SECRETS_ID is set
        log.info("Settings loaded from AWS Secrets Manager: %s", ", ".join(names))
    cfg = settings()
    if problems := cfg.problems():
        raise RuntimeError("Unsafe production settings: " + "; ".join(problems))
    state, trace = open_state(cfg), Trace()
    agent = build_agent(checkpointer=state.checkpointer, store=state.store, trace=trace)
    return Services(agent, state, make_limiter(cfg), trace)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(settings().log_json)
    # built in a worker thread: MCP setup runs its own event loop
    app.state.services = await asyncio.to_thread(build_services)
    yield
    app.state.services.state.close()          # release database connections


app = FastAPI(title="Pushkal AI Assistant API", version="0.9.0", lifespan=lifespan)


@app.middleware("http")
async def with_request_id(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request_id.set(rid)
    response = await call_next(request)
    response.headers["x-request-id"] = rid
    return response


def services(request: Request) -> Services:
    return request.app.state.services


Svc = Annotated[Services, Depends(services)]


def limited_user(user: Annotated[UserContext, Depends(current_user)],
                 svc: Svc) -> UserContext:
    if not svc.limiter.allow(user.user_id):
        raise HTTPException(429, "Too many requests: slow down a little")
    return user


User = Annotated[UserContext, Depends(limited_user)]


# ---------------------------------------------------------------- models
class ChatIn(BaseModel):
    message: str
    thread_id: str | None = None
    stream: bool = True


class DecisionIn(BaseModel):
    type: str                           # approve | edit | reject
    message: str = ""
    edited_args: dict | None = None


# ---------------------------------------------------------------- chat
def _run(svc: Services, user: UserContext, payload, thread_id: str, stream: bool):
    cfg = thread(thread_id, user_id=user.user_id, tags=["api"])
    events = stream_run(svc.agent, payload, context=user, config=cfg)
    if stream:
        def sse():
            for ev in events:
                yield f"event: {ev.kind}\ndata: {json.dumps(ev.data if ev.kind == 'interrupt' else ev.text, default=str)}\n\n"
            yield f"event: done\ndata: {json.dumps({'thread_id': thread_id})}\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream")
    steps, pending = [], None
    for ev in events:
        if ev.kind == "step":
            steps.append(ev.text)
        elif ev.kind == "interrupt":
            pending = ev.data
    answer = svc.agent.get_state(cfg).values["messages"][-1].content
    return JSONResponse({"thread_id": thread_id, "answer": None if pending else answer,
                         "steps": steps, "pending": pending})


@app.post("/v1/chat")
def chat(body: ChatIn, user: User,
         svc: Svc):
    thread_id = body.thread_id or uuid.uuid4().hex
    if not body.thread_id:
        save_thread(svc.state.store, user.user_id, thread_id, body.message)
    log.info("chat user=%s thread=%s", user.user_id, thread_id)
    return _run(svc, user, {"messages": [("user", body.message)]}, thread_id, body.stream)


@app.post("/v1/threads/{thread_id}/decision")
def decide(thread_id: str, body: DecisionIn, user: User,
           svc: Svc):
    if body.type not in ("approve", "edit", "reject"):
        raise HTTPException(422, "type must be approve, edit or reject")
    decision: dict = {"type": body.type}
    if body.type == "reject":
        decision["message"] = body.message or "The user said no."
    if body.type == "edit":
        snapshot = svc.agent.get_state(thread(thread_id))
        pending = snapshot.interrupts[0].value["action_requests"][0] if snapshot.interrupts else None
        if pending is None:
            raise HTTPException(409, "Nothing is waiting for a decision")
        decision["edited_action"] = {"name": pending["name"],
                                     "args": {**pending["args"], **(body.edited_args or {})}}
    return _run(svc, user, Command(resume={"decisions": [decision]}), thread_id, False)


# ---------------------------------------------------------------- reads
@app.get("/v1/threads")
def my_threads(user: User, svc: Svc):
    return threads(svc.state.store, user.user_id)


@app.get("/v1/threads/{thread_id}/messages")
def messages(thread_id: str, user: User,
             svc: Svc):
    if thread_id not in {t["id"] for t in threads(svc.state.store, user.user_id)}:
        raise HTTPException(404, "No such chat")          # never someone else's
    msgs = svc.agent.get_state(thread(thread_id)).values.get("messages", [])
    return [{"role": m.type, "content": m.text} for m in msgs
            if m.type == "human" or (m.type == "ai" and m.content)]


@app.get("/v1/memories")
def memories(user: User, svc: Svc):
    return facts(svc.state.store, user.user_id)


@app.delete("/v1/memories/{key}", status_code=204)
def forget(key: str, user: User,
           svc: Svc):
    svc.state.store.delete(("memories", user.user_id), key)


# ---------------------------------------------------------------- knowledge base
@app.get("/v1/documents")
def documents(user: User):
    """The documents this user can search, plus index stats."""
    index = rag.get_index()
    index.sync(load_docs())
    visible = sorted({c.doc for c in index.chunks.values()
                      if c.access == "all" or user.role == "hr"})
    return {"documents": visible, "index": index.stats()}


@app.post("/v1/documents", status_code=201)
def upload_document(user: User, file: Annotated[UploadFile, File()],
                    hr_only: Annotated[bool, Form()] = False):
    """Add a PDF, DOCX, Markdown or text file to the knowledge base."""
    if hr_only and user.role != "hr":
        raise HTTPException(403, "Only HR can add HR-only documents")
    limit = settings().max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)             # never read more than the limit
    try:
        name = save_upload(file.filename or "document", data, hr_only)
    except UploadError as e:
        raise HTTPException(422, str(e)) from e
    log.info("upload user=%s name=%s hr_only=%s", user.user_id, name, hr_only)
    return {"name": name, "hr_only": hr_only}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz(svc: Svc):
    if not is_ready(svc.state):
        raise HTTPException(503, "State store unreachable")
    return {"ok": True, "env": settings().app_env}
