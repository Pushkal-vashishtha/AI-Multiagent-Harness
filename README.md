# Pushkal AI Assistant

A secure, multi-agent AI assistant for a company's people. It answers questions from internal docs (HR policy, IT helpdesk runbooks, customer support playbooks), looks up colleagues, searches the web, does exact maths, remembers each user across chats, and sends emails only after a human approves.

Built with **LangChain**, **LangGraph** and **MCP**, with production concerns built in: guardrails, permission-aware retrieval, rate limits, tracing, evals, an HTTP API and containers.

The bundled demo is **PV Labs**, a made-up company. Swap the files in `data/docs/` and the users in `user_context.py` for your own.

## Features

| Area | What it does |
|---|---|
| Multi-agent | A supervisor delegates to docs, web and people specialists, plans with a to-do list, and routes simple questions to a cheaper model |
| Tools | Company doc search, calculator, email (with approval), people directory, web search and fetch via MCP servers |
| RAG | Hybrid search (keywords + vector embeddings, fused with RRF) over PDF, DOCX, Markdown and text; upload documents from the UI or API; vectors in pgvector; free embedding model |
| Access control | HR-only docs and uploads are filtered out *before* ranking for non-HR users |
| Memory | Chats saved per thread; long-term facts per user that survive restarts, with a panel to view and delete them |
| Guardrails | Input and output checks (prompt injection, PII, off-limits data), risky-tool screening, human-in-the-loop approval |
| Harness | Call limits, retries, fallback model, PII redaction, summarisation of long chats |
| Observability | Langfuse tracing, in-app trace panel, structured JSON logs with request IDs |
| Quality | Golden-set evals (pass^k) and 80+ offline tests run in CI |
| Service | FastAPI with bearer auth, rate limits, streaming, `/healthz` and `/readyz`; Streamlit UI |
| Storage | SQLite locally, Postgres + pgvector in production; documents in S3-compatible SeaweedFS with nightly backups |

## Architecture

```mermaid
flowchart LR
    U[Employee] -->|Google sign-in| UI[Streamlit UI]
    C[Other apps] -->|bearer token| API[FastAPI service]
    UI --> H[Harness: guardrails, limits, memory, approval]
    API --> H
    H --> S[Supervisor agent]
    S --> D[Docs agent] --> RAG[Hybrid RAG: pgvector + keywords]
    RAG --> S3[(SeaweedFS: PDFs, DOCX, uploads)]
    S --> W[Web agent] --> MCP1[Tavily / fetch MCP]
    S --> P[People agent] --> MCP2[Directory MCP]
    H --> DB[(Postgres: chats, memories, vectors)]
    H --> LLM[Groq / OpenRouter]
```

Design docs: [High-level design](docs/HLD.md) · [Low-level design](docs/LLD.md) · [Flow diagrams](docs/FLOWS.md) · [Deploying](docs/DEPLOY.md).

## Quickstart

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/Pushkal-vashishtha/AI-Multiagent-Harness.git
cd AI-Multiagent-Harness
uv sync
cp .env.example .env          # MODEL=fake runs fully offline, no key
uv run python scripts/check_setup.py
uv run streamlit run app.py   # UI on http://localhost:8501
```

The API:

```bash
uv run uvicorn pushkal_agent.service.api:app --reload   # http://localhost:8000/docs
```

Everything with Docker (API, UI and Postgres):

```bash
docker compose up --build
```

### Choosing a model

| Option | `.env` | Cost |
|---|---|---|
| Offline stand-in | `MODEL=fake` | Free |
| OpenRouter free models | `MODEL=openrouter:<provider>/<model>:free` + `OPENROUTER_API_KEY` | Free (rate-limited); pick any `:free` model on openrouter.ai/models |
| Groq | `MODEL=groq:<model id>` + `GROQ_API_KEY` | Free tier with a generous daily quota (console.groq.com) |
| Anthropic | `MODEL=anthropic:<model id>` + `ANTHROPIC_API_KEY` | Paid |
| OpenAI | `MODEL=openai:<model id>` + `OPENAI_API_KEY` | Paid |

## Deploying

Free-tier AWS deployment (one EC2 server, HTTPS, OIDC deploys from GitHub Actions, no stored keys): see [docs/DEPLOY.md](docs/DEPLOY.md).

## Development

```bash
MODEL=fake uv run pytest -q                    # tests, offline
uv run ruff check .                            # lint
MODEL=fake uv run python -m pushkal_agent.evals  # golden-set evals
```

## Project layout

```
app.py                     Streamlit UI
src/pushkal_agent/         agents, tools, harness, memory, guardrails, evals
src/pushkal_agent/service/ FastAPI service: auth, rate limits, logging
servers/                   the directory MCP server
data/docs/                 the knowledge base the docs agent searches
tests/                     offline test suite
```

## License

MIT. See [LICENSE](LICENSE). Based on [multi-agent-harness](https://github.com/mayank953/multi-agent-harness) by Mayank Aggarwal.
