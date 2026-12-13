# High-Level Design: Pushkal AI Assistant

An AI assistant for the employees of **PV Labs** (a demo company). It answers HR, IT and customer-support questions from company documents (including uploaded PDFs and Word files), finds colleagues, searches the web, does exact maths, remembers each user across chats, and sends email only after a person approves it. It runs on AWS for $0 using free tiers.

Related: [LLD.md](LLD.md) (code-level design) · [FLOWS.md](FLOWS.md) (step-by-step flows) · [DEPLOY.md](DEPLOY.md) (setup)

---

## 1. Goals and non-goals

| Goals | Non-goals |
|---|---|
| Correct, sourced answers from company documents | Training or fine-tuning models |
| Role-based access: HR-only content never reaches other users | Multi-tenant SaaS (one company per deployment) |
| Safe by default: guardrails, human approval, fail closed | High availability (one small server is enough for a demo) |
| Works with any LLM provider; runs fully offline in tests | Paid infrastructure |
| Secure delivery: every change scanned, signed-in deploys, no SSH | |

## 2. System context

```mermaid
flowchart LR
    E["Employee<br/>(browser)"] -->|"HTTPS · Google sign-in"| SYS
    APP["Other apps / scripts"] -->|"HTTPS · bearer token"| SYS
    subgraph SYS["Pushkal AI Assistant (AWS EC2)"]
    end
    SYS -->|"chat + safety checks"| GROQ["Groq<br/>(main LLM)"]
    SYS -->|"backup LLM + embeddings"| OR["OpenRouter"]
    SYS -->|"OIDC"| G["Google<br/>(identity)"]
    SYS -->|"web search"| TV["Tavily (optional)"]
    DEV["Developer"] -->|"git push / PR"| GH["GitHub<br/>(CI/CD, GHCR)"]
    GH -->|"OIDC → SSM Run Command"| SYS
```

## 3. Architecture

```mermaid
flowchart TB
    subgraph EDGE["Edge"]
        CADDY["Caddy<br/>HTTPS (Let's Encrypt) · security headers"]
    end
    subgraph APPS["Application (one Docker image)"]
        UI["Streamlit UI<br/>chat · approvals · uploads"]
        API["FastAPI service<br/>/v1/chat · /v1/documents · …"]
        CORE["Agent core (LangChain / LangGraph)"]
    end
    subgraph AGENTS["Agent core"]
        SUP["Supervisor agent"]
        DA["Docs agent"]
        WA["Web agent"]
        PA["People agent"]
        SUP --> DA & WA & PA
    end
    subgraph DATA["Data"]
        PG[("Postgres 17 + pgvector<br/>chats · memories · vectors")]
        S3[("SeaweedFS (S3 API)<br/>documents · uploads · backups")]
    end
    CADDY -->|"/"| UI
    CADDY -->|"/api/*"| API
    UI --> CORE
    API --> CORE
    CORE --- AGENTS
    DA -->|"hybrid search"| PG
    DA -->|"read documents"| S3
    PA -->|"MCP (stdio)"| DIR["Directory MCP server"]
    WA -->|"MCP (HTTP)"| TAV["Tavily / fetch MCP"]
    CORE --> PG
```

### Components

| Component | Responsibility | Technology |
|---|---|---|
| **Caddy** | TLS, routing `/` → UI and `/api` → API, security headers (HSTS, nosniff, frame-deny, …) | Caddy 2 |
| **Streamlit UI** | Chat, streaming steps, email approval, knowledge-base uploads, Google sign-in | Streamlit 1.68 (OIDC via Authlib) |
| **FastAPI service** | The same agent for other programs: bearer tokens, per-user rate limits, request ids | FastAPI, Uvicorn |
| **Supervisor agent** | Owns the conversation; plans, delegates to specialists, uses its own tools | LangChain `create_agent` |
| **Specialists** | Docs (company documents), Web (search + read pages), People (directory) — each with its own prompt, tools and clean context | Agents wrapped as tools |
| **Harness (middleware)** | Guardrails, memory, PII redaction, call limits, retries, context trimming, summarization, human approval, tracing | LangChain middleware |
| **RAG index** | Chunk documents, embed, store vectors, hybrid keyword + vector search with RRF | pgvector, OpenRouter embeddings |
| **Postgres** | Chat checkpoints, long-term memories, document vectors | Postgres 17 + pgvector |
| **SeaweedFS** | S3-compatible store for documents, uploads and nightly DB backups | SeaweedFS 4.57, rclone |

## 4. Key design decisions

| Decision | Why | Alternative considered |
|---|---|---|
| **Supervisor + specialists** | Each specialist reads only its own material, so long tool output never fills the main context; easy to add a specialist | One agent with every tool (context bloat, worse tool choice) |
| **Decision models as guardrails** (input, output, risky tools) | Catch jailbreaks and data leaks that regexes miss; **fail closed** if the check can't run | Keyword filters only |
| **Hybrid search (keywords + vectors, RRF)** | Keywords find exact terms ("per diem"), vectors find meaning ("money per day on a trip") | Vector-only (misses exact terms), keyword-only (misses paraphrases) |
| **Role filter *before* ranking** | HR-only text can't leak through scores, snippets or the model | Filter after retrieval |
| **Separate safety model** (`DECISION_MODEL`) | Its own rate-limit budget, so safety checks never starve on a busy chat | Same model for everything |
| **SeaweedFS** for S3 | Open-source and maintained; MinIO's community edition stopped shipping images and security fixes in 2025 | MinIO, AWS S3 (costs after the free tier) |
| **Provider-agnostic models** (`provider:model`) | Swap Groq, OpenRouter, Bedrock, OpenAI, Anthropic with one setting; `MODEL=fake` for offline tests | Hard-coding one SDK |
| **EC2 + Docker Compose** | Fits the free tier; one box is enough for a demo | ECS/EKS (cost, complexity) |
| **SSM instead of SSH** | No open port 22, no keys to leak; every command is logged | SSH with a key pair |

## 5. Data

| Data | Where | Kept for |
|---|---|---|
| Chat history (per thread) | Postgres — LangGraph checkpointer | Until deleted |
| Long-term memories (per user) | Postgres — LangGraph store | Until the user says "forget" |
| Document chunks + vectors | Postgres — `rag_chunks` (2048-dim, pgvector) | Rebuilt from documents when they change |
| Company documents | SeaweedFS `pushkal-docs/docs/` (synced from git) | Each deploy |
| Uploaded documents | SeaweedFS `pushkal-docs/uploads/{all,hr}/` | Until deleted |
| Database backups | SeaweedFS `pushkal-backups/db/` (nightly `pg_dump`) | 7 days |
| Secrets | AWS SSM Parameter Store (SecureString, KMS) | — |

## 6. Security

```mermaid
flowchart LR
    subgraph IDENTITY["Who"]
        A1["Google OIDC + allow-list<br/>(deny by default)"]
        A2["API bearer tokens"]
    end
    subgraph AGENT["What the AI may do"]
        B1["Input guard: jailbreaks, abuse"]
        B2["Role filter before search"]
        B3["Output guard: leaks"]
        B4["Human approval for email"]
        B5["Call limits, PII redaction"]
    end
    subgraph PLATFORM["Where it runs"]
        C1["HTTPS + HSTS + security headers"]
        C2["Read-only containers,<br/>no root, no capabilities"]
        C3["No SSH · IMDSv2 · encrypted disk"]
        C4["Secrets in SSM, never in git or env of the UI"]
    end
    subgraph PIPELINE["How it ships"]
        D1["Gitleaks · Bandit · Semgrep · CodeQL"]
        D2["pip-audit · Trivy · SBOM"]
        D3["Checkov · Hadolint · ShellCheck"]
        D4["OIDC deploy (no AWS keys) · ZAP DAST"]
    end
    IDENTITY --> AGENT --> PLATFORM
    PIPELINE -.-> PLATFORM
```

## 7. Failure handling

| Failure | Behaviour |
|---|---|
| Main LLM rate-limited / down | Retries with backoff (5×), then the backup model (OpenRouter) |
| Safety check can't run | **Fail closed**: block the input or withhold the answer |
| Embeddings API fails | Keyword-only search; embeddings paused for 10 min, then retried |
| An MCP server is down | Its tools are left out; the rest of the assistant works, the UI shows the status |
| A tool throws | The error becomes a message the model can react to; the chat never crashes |
| Runaway loop | Model- and tool-call limits per run stop it |
| Bad deploy | Health check fails the workflow; previous image tag can be redeployed |
| Data loss | Restore last night's `pg_dump` (see DEPLOY.md) |

## 8. Capacity and cost

- **Server:** EC2 t3.micro (2 vCPU, 1 GB + 2 GB swap), 20 GB gp3 — free tier / credits.
- **LLM:** Groq free tier — 1,000 requests/day and 8,000 tokens/min **per model**; main and safety models have separate budgets. One chat ≈ 3–8 model calls.
- **Embeddings:** OpenRouter free model; documents are embedded once (vectors are stored), queries are cached.
- **Budget guard:** AWS Budgets alert at $15/month (credits excluded), so any real spend is noticed.

## 9. What would change at scale

- Run API and UI as separate services (ECS Fargate) behind an ALB; Postgres on RDS; documents on S3.
- Rate limits shared across containers through Redis (`REDIS_URL`, already supported).
- An HNSW index for vectors (needs ≤ 2,000 dims, or halfvec), and a reranker.
- Paid LLM tier or Bedrock for higher limits; Langfuse for production tracing (already supported).
