"""Pushkal AI Assistant: the Streamlit screen.  Run:  uv run streamlit run app.py

Every step is traced (in the app, and in Langfuse if configured).
"""
from __future__ import annotations

import uuid

import streamlit as st
from langgraph.types import Command

from pushkal_agent import rag
from pushkal_agent.agent import build_agent
from pushkal_agent.auth_ui import google_configured, parse_allowed, user_from_claims
from pushkal_agent.config import load_aws_secrets
from pushkal_agent.docs_source import UploadError, load_docs, save_upload
from pushkal_agent.mcp_tools import mcp_status
from pushkal_agent.memory import facts, save_thread, threads
from pushkal_agent.models import describe, get_model
from pushkal_agent.observability import Trace, langfuse_enabled
from pushkal_agent.persistence import open_state
from pushkal_agent.run import stream_run, thread
from pushkal_agent.tools import OUTBOX
from pushkal_agent.ui_theme import CSS, STARTERS, brand, card, hero
from pushkal_agent.user_context import DEMO_USERS

st.set_page_config(page_title="Pushkal AI Assistant", page_icon="🤖",
                   layout="centered", initial_sidebar_state="expanded")
st.markdown(CSS, unsafe_allow_html=True)
S = st.session_state


@st.cache_resource
def system():
    """One agent and one set of databases for the whole server process."""
    load_aws_secrets()               # no-op unless AWS_SECRETS_ID is set
    state, trace = open_state(), Trace()
    agent = build_agent(checkpointer=state.checkpointer, store=state.store,
                        trace=trace)
    return agent, state, trace


agent, state, trace = system()
st.sidebar.markdown(brand(), unsafe_allow_html=True)
if google_configured(st.secrets):
    # Google sign-in (OIDC, handled by Streamlit), then a deny-by-default
    # allow-list maps the verified email to a role.
    if not st.user.get("is_logged_in", False):
        st.markdown(hero("Guest", "not signed in", "sign in to chat",
                         False), unsafe_allow_html=True)
        st.markdown("#### Sign in to use the assistant")
        st.button("🔐 Sign in with Google", on_click=st.login, args=("google",),
                  type="primary")
        st.stop()
    claims = {k: st.user.get(k) for k in ("email", "email_verified", "name", "given_name")}
    user = user_from_claims(claims, parse_allowed())
    if user is None:
        st.error("Your Google account is not on this assistant's allow-list. "
                 "Ask the administrator to add your email.")
        st.button("Sign out", on_click=st.logout)
        st.stop()
    st.sidebar.caption(f"Signed in as **{user.name}** · {user.role}")
    st.sidebar.button("Sign out", on_click=st.logout, use_container_width=True)
else:
    user = DEMO_USERS[st.sidebar.selectbox("Signed in as", list(DEMO_USERS))]
model_name = describe(get_model())

# ---------------------------------------------------------------- chats
mine = threads(state.store, user.user_id)
if st.sidebar.button("➕ New chat", use_container_width=True) or \
        S.get("user") != user.user_id or "thread" not in S:
    S.thread, S.user = uuid.uuid4().hex, user.user_id
ids = [S.thread] + [t["id"] for t in mine if t["id"] != S.thread]
names = {t["id"]: t["title"] for t in mine}
S.thread = st.sidebar.radio("Chats", ids, format_func=lambda i: names.get(
    i, "New chat"), index=0)
cfg = thread(S.thread, user_id=user.user_id, tags=["app"])

with st.sidebar.expander(f"Memory · {len(facts(state.store, user.user_id))} facts"):
    for f in facts(state.store, user.user_id):
        col, rm = st.columns([5, 1])
        col.write(f"• {f['fact']}")
        if rm.button("✕", key=f"forget-{f['key']}"):
            state.store.delete(("memories", user.user_id), f["key"])
            st.rerun()
with st.sidebar.expander("📄 Knowledge base"):
    index = rag.get_index()
    index.sync(load_docs())
    info = index.stats()
    st.caption(f"{info['documents']} documents · {info['chunks']} chunks · "
               f"embeddings: {info['embeddings']}")
    upload = st.file_uploader("Add a PDF, Word, Markdown or text file",
                              type=["pdf", "docx", "md", "txt"], key="upload")
    hr_only = user.role == "hr" and st.checkbox("HR only (hidden from employees)")
    if upload is not None and st.button("Add to knowledge base",
                                        use_container_width=True):
        try:
            name = save_upload(upload.name, upload.getvalue(), hr_only)
            st.success(f"Added {name}. Ask about it in the chat.")
        except UploadError as e:
            st.error(str(e))
with st.sidebar.expander("Connections (MCP)"):
    for srv in mcp_status():
        st.write(("🟢 " if srv.ok else "🔴 ") + srv.name, ", ".join(srv.tools)
                 or srv.error)

st.markdown(hero(user.name, user.role, model_name, langfuse_enabled()),
            unsafe_allow_html=True)

# ---------------------------------------------------------------- history (from the checkpointer)
S.setdefault("steps", {})                     # answer id -> its tool steps
saved = agent.get_state(cfg).values.get("messages", [])
for m in saved:
    if m.type == "human" or (m.type == "ai" and m.content):
        with st.chat_message("user" if m.type == "human" else "assistant"):
            st.markdown(m.text)
            for step in S.steps.get(m.id, []):
                st.caption(step)

# ---------------------------------------------------------------- one run


def run(payload):
    """Stream one run: steps live, answer token by token, pause for approval."""
    steps, answer = [], ""
    with st.chat_message("assistant"):
        status, box = st.status("Working…", expanded=True), st.empty()
        for ev in stream_run(agent, payload, context=user, config=cfg):
            if ev.kind == "step":
                steps.append(ev.text)
                status.write(ev.text)
            elif ev.kind == "token":
                answer += ev.text
                box.markdown(answer + "▌")
        status.update(label=f"Done · {len(steps)} steps", state="complete",
                      expanded=False)
        box.markdown(answer)
    final = agent.get_state(cfg).values["messages"][-1]
    S.steps[final.id] = steps
    st.rerun()


# ---------------------------------------------------------------- approval
snapshot = agent.get_state(cfg)              # a paused run lives in the checkpointer,
pending = snapshot.interrupts[0].value if snapshot.interrupts else None  # not the page
if pending:
    with st.chat_message("assistant"):
        st.warning("Approval needed before this action runs:")
        action = pending["action_requests"][0]
        st.code(f"{action['name']}({action['args']})")
        body = st.text_area("Edit the email body (optional)",
                            action["args"].get("body", ""))
        a, e, r = st.columns(3)
        decision = None
        if a.button("✅ Approve"):
            decision = {"type": "approve"}
        if e.button("✏️ Send edited"):
            decision = {"type": "edit", "edited_action": {
                "name": action["name"], "args": {**action["args"], "body": body}}}
        if r.button("❌ Reject"):
            decision = {"type": "reject", "message": "The user said no."}
        if decision:
            run(Command(resume={"decisions": [decision]}))

# ---------------------------------------------------------------- welcome
if not saved and not pending:
    st.markdown("#### What can I help you with today?")
    for col, (area, icon, about, examples) in zip(
            st.columns(len(STARTERS)), STARTERS, strict=True):
        with col.container(border=True):
            st.markdown(card(area, icon, about), unsafe_allow_html=True)
            for q in examples:
                if st.button(q, key=f"starter-{q}", use_container_width=True):
                    S.queued = q

# ---------------------------------------------------------------- input
typed = st.chat_input("Ask about HR policy, IT issues, customers, colleagues…",
                      disabled=bool(pending))
if prompt := typed or S.pop("queued", None):
    st.chat_message("user").markdown(prompt)
    if not saved:
        save_thread(state.store, user.user_id, S.thread, prompt)
    run({"messages": [("user", prompt)]})   # the checkpointer has the rest

with st.sidebar.expander(f"Trace · {len(trace.events)} steps"):
    st.caption("Langfuse: on" if langfuse_enabled() else
               "Langfuse: off (set LANGFUSE_* keys in .env)")
    st.dataframe(trace.events[-20:], hide_index=True)

sent = [e for e in OUTBOX if e["from"] == user.email]   # only your own emails
if sent:
    with st.sidebar.expander(f"Outbox · {len(sent)} sent"):
        st.json(sent)
