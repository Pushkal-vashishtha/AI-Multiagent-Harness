# Low-Level Design: Pushkal AI Assistant

Code-level design: modules, classes, data model, APIs and configuration. The big picture is in [HLD.md](HLD.md); runtime sequences are in [FLOWS.md](FLOWS.md).

---

## 1. Module map

```mermaid
flowchart LR
    subgraph ENTRY["Entry points"]
        APP["app.py<br/>(Streamlit)"]
        SVC["service/api.py<br/>(FastAPI)"]
    end
    subgraph CORE["src/pushkal_agent"]
        AGENT["agent.py<br/>build_agent()"]
        AGENTS["agents.py<br/>specialists, as_tool"]
        MW["middleware.py<br/>harness()"]
        GUARD["guardrails.py<br/>Input/OutputGuard"]
        DEC["decisions.py<br/>decision models"]
        MEM["memory.py<br/>facts, profile, tools"]
        TOOLS["tools.py<br/>search_docs, send_email, calculator"]
        MCP["mcp_tools.py<br/>MCP clients"]
        RAG["rag.py<br/>Index, stores, embedders"]
        DOCS["docs_source.py<br/>loaders, uploads"]
        MOD["models.py<br/>get_model()"]
        PERS["persistence.py<br/>open_state()"]
        CFG["config.py<br/>Settings"]
        AUTH["auth_ui.py<br/>allow-list"]
    end
    APP --> AGENT & AUTH & DOCS & RAG
    SVC --> AGENT & DOCS & RAG
    AGENT --> AGENTS & MW & GUARD & MOD & TOOLS & MEM & MCP
    AGENTS --> TOOLS & MCP
    GUARD --> DEC
    TOOLS --> RAG --> DOCS
    APP & SVC --> PERS
```

| Module | Responsibility |
|---|---|
| `agent.py` | Builds the supervisor: tools, middleware stack, checkpointer, store |
| `agents.py` | Builds the docs / web / people specialists and wraps each as a tool (`as_tool`) that passes the caller's identity down |
| `middleware.py` | `harness()`: the ordered middleware list shared by the supervisor |
| `guardrails.py` | `InputGuard`, `OutputGuard`, risky-tool screening; fail-closed by default |
| `decisions.py` | Decision models: `rules` (offline), `ChatDecisionModel` (any chat LLM, structured output), OpenAI classifier |
| `memory.py` | Per-user facts in the store; profile injection; automatic fact extraction; `remember` / `recall` / `forget` tools |
| `rag.py` | Chunking, embedders, vector stores, `Index.sync()` / `Index.search()` |
| `docs_source.py` | Load PDF / DOCX / MD / TXT from a folder or S3; validate and save uploads |
| `models.py` | `get_model("provider:model")` for Groq, OpenRouter, Bedrock, OpenAI, Anthropic, or `fake` |
| `persistence.py` | `open_state()`: SQLite locally, Postgres in production (checkpointer + store) |
| `service/api.py` | REST API: auth, rate limit, chat (streaming or not), approvals, threads, memories, documents |
| `auth_ui.py` | Google identity → `UserContext` through the `ALLOWED_USERS` allow-list |
| `observability.py` | Trace middleware (every model/tool call with timings); optional Langfuse |
| `evals.py` | Golden set; each case must pass every trial (pass^k) |
| `servers/directory_server.py` | Our own MCP server: `find_colleague`, `team_members` |

## 2. Agent construction

```mermaid
classDiagram
    class Supervisor {
        tools: ask_docs_agent, ask_web_agent, ask_people_agent,
        calculator, send_email, remember, recall, forget, time
        context_schema: UserContext
        checkpointer: chats per thread
        store: facts per user
    }
    class Specialist {
        name: docs_agent | web_agent | people_agent
        system_prompt
        tools
        middleware: call limit 5, retries, tool errors, risky-tool screen
    }
    class UserContext {
        user_id: str
        name: str
        role: "employee" | "hr"
        email: str
    }
    Supervisor "1" --> "3" Specialist : as_tool()
    Supervisor ..> UserContext : runtime.context
    Specialist ..> UserContext : same context passed down
```

`UserContext` travels **outside** the messages (`runtime.context`), so the model cannot see or forge who is asking. Tools read the role from it.

### Middleware order (supervisor)

Order matters: earlier layers wrap later ones.

| # | Middleware | Job |
|---|---|---|
| 1 | `Trace` | Records each model and tool call with timing (UI trace panel) |
| 2 | `InputGuard` | Decision model on the user message: allow / escalate / block |
| 3 | `OutputGuard` | Decision model on the final answer: withhold if it leaks |
| 4 | `AutoModeMiddleware(send_email)` | Screens risky tool calls |
| 5 | `ModelRouterMiddleware` *(optional)* | Small vs large model per request |
| 6 | Profile | Injects the user's name, role and relevant memories into the prompt |
| 7 | Memory writer | After the run, extracts lasting facts (skipped for questions) |
| 8 | `PIIMiddleware` | Redacts credit-card numbers |
| 9 | Model / tool call limits | Stop runaway loops |
| 10 | Model retry, tool error, tool retry | Ride out blips; turn tool errors into messages |
| 11 | `guard_tools` | Policy hook on every tool call |
| 12 | Context editing | Clears old tool results above 20k tokens |
| 13 | Summarization | Summarizes long chats |
| 14 | Model fallback *(if `BACKUP_MODEL`)* | Switches provider when the main model fails |
| 15 | `TodoListMiddleware` | Plan multi-step work |
| 16 | `HumanInTheLoopMiddleware` | Pause before `send_email`: approve / edit / reject |

## 3. RAG design

```mermaid
classDiagram
    class Chunk {
        id: sha256(embedder, doc, access, text)[:32]
        doc: str
        title: str
        text: str
        access: "all" | "hr"
    }
    class Embedder {
        <<interface>>
        name: str
        embed(texts) list~vector~
    }
    class HashEmbedder { offline, 256 dims, tests }
    class ApiEmbedder { openrouter / openai, 2048 dims }
    class VectorStore {
        <<interface>>
        ids() set
        upsert(chunks, vectors)
        delete(ids)
        nearest(vector, allowed_ids, k)
    }
    class MemoryStore
    class PgVectorStore { table rag_chunks, cosine distance }
    class Index {
        sync(docs)
        search(query, role, k) list~Chunk~
        stats()
        -query vector cache (256)
        -embeddings pause (10 min)
    }
    Embedder <|.. HashEmbedder
    Embedder <|.. ApiEmbedder
    VectorStore <|.. MemoryStore
    VectorStore <|.. PgVectorStore
    Index --> Embedder
    Index --> VectorStore
    Index --> "*" Chunk
```

- **Loading:** PDF → `# title` + `## Page N`; DOCX headings → `##`; Markdown and text as-is. Files under an `hr/` folder are HR-only.
- **Chunking:** split on `##` sections, then 1,500-character windows with 200 overlap. The id hashes the embedder name too, so changing models re-embeds everything.
- **Sync:** embed only chunks whose id isn't stored (batches of 32); delete ids that no longer exist. Idempotent, so every process can call it.
- **Search:** (1) drop chunks the role may not see, (2) keyword ranking, (3) vector ranking (cosine, pgvector `<=>`), (4) Reciprocal Rank Fusion, `score = Σ 1/(60 + rank)`, (5) top 2.

### Data model

```mermaid
erDiagram
    rag_chunks {
        text id PK "content hash"
        text doc "file name"
        text title "section title"
        text access "all | hr"
        vector embedding "2048 dims"
    }
    checkpoints {
        text thread_id PK
        text checkpoint_id PK
        jsonb checkpoint "LangGraph state"
    }
    store {
        text prefix PK "(memories, user_id) or (threads, user_id)"
        text key PK
        jsonb value "fact or thread title"
    }
```

`checkpoints` and `store` are created and managed by LangGraph's Postgres checkpointer and store; `rag_chunks` by `PgVectorStore`.

## 4. REST API

Base path `/api` in production. Every request needs `Authorization: Bearer <token>` (token → user via `API_TOKENS`), gets a request id, and is rate-limited per user (token bucket; Redis when `REDIS_URL` is set).

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/chat` | Send a message; `stream: true` returns server-sent events, `false` returns `{answer, steps, interrupt}` |
| `POST` | `/v1/threads/{id}/decision` | Approve / edit / reject a paused email |
| `GET` | `/v1/threads` | The user's chats |
| `GET` | `/v1/threads/{id}/messages` | One chat's messages |
| `GET` | `/v1/memories` | The user's remembered facts |
| `DELETE` | `/v1/memories/{key}` | Forget a fact |
| `GET` | `/v1/documents` | Visible documents + index stats |
| `POST` | `/v1/documents` | Upload (multipart: `file`, `hr_only`); 403 if not HR for HR-only, 422 if invalid |
| `GET` | `/healthz`, `/readyz` | Liveness, readiness (DB reachable) |

**Upload validation:** extension in {pdf, docx, md, txt}, size ≤ `MAX_UPLOAD_MB`, magic bytes match (`%PDF-`, `PK`), safe file name, ≥ 20 characters of extractable text, ≤ 200 PDF pages.

## 5. Configuration

All settings come from environment variables (`.env` locally, SSM Parameter Store in production — `deploy.sh` turns every `/pushkal-ai/*` parameter into one).

| Setting | Example | Purpose |
|---|---|---|
| `MODEL` | `groq:openai/gpt-oss-120b` | Main model (`fake` for offline) |
| `BACKUP_MODEL` | `openrouter:…:free` | Fallback when `MODEL` fails |
| `DECISION_MODEL` | `groq:openai/gpt-oss-20b` | Guardrail classifier (`rules` offline) |
| `EMBEDDING_MODEL` | `openrouter:nvidia/nemotron-3.5-embed-1b:free` | Vectors (empty = offline hash vectors) |
| `DATABASE_URL` | `postgresql://…` | Postgres; empty = SQLite |
| `DOCS_S3_URI`, `S3_ENDPOINT_URL` | `s3://pushkal-docs`, `http://s3:8333` | Document store |
| `API_TOKENS` | `token:user,…` | API auth |
| `ALLOWED_USERS` | `you@gmail.com:hr` | Google sign-in allow-list |
| `GUARD_THRESHOLD`, `GUARD_FAIL_OPEN` | `0.5`, `false` | Guardrail tuning |
| `MAX_MODEL_CALLS`, `MAX_TOOL_CALLS` | | Per-run limits |
| `MAX_UPLOAD_MB` | `10` | Upload size limit |

## 6. Testing

| Layer | How |
|---|---|
| Unit + integration | `pytest` with `MODEL=fake` — a scripted model, so tests are offline, free and deterministic (117 tests) |
| UI | Streamlit `AppTest` (welcome screen, sign-in gate, approvals, knowledge-base panel) |
| API | FastAPI `TestClient` (auth, rate limits, uploads, approvals) |
| Behaviour | Golden-set evals: each case must pass 3 of 3 trials (pass^3) |
| Security | Bandit, Semgrep, CodeQL, Gitleaks, pip-audit, Trivy, Checkov, Hadolint, ShellCheck, OWASP ZAP |
