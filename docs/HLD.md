# High-Level Design: Pushkal AI Assistant (branch 08)

The Pushkal AI Assistant is an AI assistant for the employees of PV Labs, a made-up software company. It answers policy questions from company documents, searches the web, finds colleagues, does exact maths, remembers each user across chats, and sends company email after a person approves it. This document covers **what** the system must do and **why** it is shaped this way. The diagrams of **how** are in [ARCHITECTURE.md](ARCHITECTURE.md); the code-level design is in [LLD.md](LLD.md).

**Contents**
1. [Problem and scope](#1-problem-and-scope)
2. [Requirements](#2-requirements)
3. [Numbers and assumptions](#3-numbers-and-assumptions)
4. [Components](#4-components)
5. [Data stores](#5-data-stores)
6. [APIs between components](#6-apis-between-components)
7. [Key flows](#7-key-flows)
8. [Failure modes and how each is handled](#8-failure-modes-and-how-each-is-handled)
9. [Scaling notes](#9-scaling-notes)
10. [Security](#10-security)
11. [Trade-offs and alternatives](#11-trade-offs-and-alternatives)
12. [What the planned branches change](#12-what-the-planned-branches-change)

---

## 1. Problem and scope

A plain chatbot (branch 01) can't read company documents, can't act, forgets everything on refresh, has no limits, and nobody can see what it did. Branches 02 to 08 fix these one at a time. Branch 08 is the complete local system: one Streamlit process, one supervisor agent with three specialists, MCP tools, SQLite state, decision-model guardrails, human approval, tracing and evals.

**Out of scope on branch 08:** real sign-in (users are picked from a list), a real mail server (`send_email` writes to an in-memory outbox), a service API, multi-process deployment, and a cloud setup. Branches 09 and 10 are planned for those ([section 12](#12-what-the-planned-branches-change)).

---

## 2. Requirements

### Functional

| ID | Requirement | Where it is met |
|---|---|---|
| F1 | Chat in a browser with streamed answers and visible tool steps | `app.py`, `run.stream_run` |
| F2 | Answer company-policy questions from `data/docs/` and cite the document | `tools.search_docs`, `docs_agent`, `prompts` |
| F3 | Hide HR-only documents from non-HR users | role filter in `search_docs`, `UserContext.role` |
| F4 | Search the web and read web pages | `web_agent` with Tavily and fetch MCP tools |
| F5 | Find colleagues and teams | `people_agent` with the directory MCP server |
| F6 | Exact arithmetic | `tools.calculator` |
| F7 | Keep each chat across refreshes and restarts; list a user's chats | `SqliteSaver`, `memory.save_thread` / `threads` |
| F8 | Remember facts about a user across chats, automatically and on request; let the user see and delete them | `make_memory_writer`, `remember` / `recall` / `forget`, Memory panel |
| F9 | Send an email only after a person approves, edits or rejects it | `HumanInTheLoopMiddleware`, approval buttons in `app.py` |
| F10 | Refuse manipulation attempts, hand sensitive matters to HR, withhold leaking answers | `InputGuard`, `OutputGuard` |
| F11 | Split multi-part questions across specialists and plan with a to-do list | `agents.team`, `TodoListMiddleware` |
| F12 | Run with any of four model options, including fully offline | `models.get_model`, `FakeModel` |
| F13 | Show every step of a run, and optionally send runs to Langfuse | `observability.Trace`, `traced` |
| F14 | Prove behaviour with a golden set run several times | `evals.py`, CI |

### Non-functional

| Quality | Target | How |
|---|---|---|
| Safety over availability | when a guard's classifier fails, refuse rather than allow | `GUARD_FAIL_OPEN=false` by default |
| Bounded cost per turn | no endless loops or runaway bills | `MAX_MODEL_CALLS` 8, `MAX_TOOL_CALLS` 6, specialist limit 5, optional small / large routing |
| Resilience | a blip or one broken dependency doesn't fail the chat | model and tool retries, fallback model, optional MCP servers, tool errors as messages |
| Durability | chats and memories survive a restart | two SQLite files |
| Privacy | users see only their own memory; card numbers don't reach the model | per-user namespaces, `PIIMiddleware` |
| Portability | change provider without code changes | Strategy in `models.get_model` |
| Testability | everything runs offline, free and repeatably | `FakeModel`, `RuleDecisionModel`, local directory server |
| Observability | every model and tool call visible with time and tokens | `Trace`, Langfuse |
| Verifiability | regressions caught on every push | pytest, evals with pass^k in CI |

---

## 3. Numbers and assumptions

The numbers below are **assumptions for sizing**, except where they name a setting from `config.py`.

| Quantity | Value | Source |
|---|---|---|
| Employees | 5,000 | assumption (the "what breaks if 5,000 employees use this" question in step 01) |
| Daily active share | 30 % | assumption |
| Turns per active user per day | 10 | assumption |
| Turns per day | 5,000 x 0.3 x 10 = 15,000 | derived |
| Peak hour share | 10 % of the day | assumption |
| Peak load | 1,500 turns per hour, about 0.4 turns per second | derived |

**Model calls per turn**, counted from the code with a chat decision model:

| Turn | Main-model calls | Decision-model calls | Memory extraction |
|---|---|---|---|
| Small talk ("Hi") | 1 (supervisor answers) | 2 (input, output) | 0 (no I / my / me) |
| One docs question ("How many days of leave do I get?") | 4 (supervisor asks, docs agent asks, docs agent answers, supervisor answers) | 2 | 1 (the message says "I") |
| Email with approval | 2 or more (call, then answer after resume) | 2 + 1 (`is_risky`) | 0 or 1 |
| With routing on | same | +1 per run (`model_route`) | same |
| Upper bound | 8 supervisor calls + 6 tool calls x 5 specialist calls = 38 | 1 input + 1 per final answer + 1 per screened tool call | 1 |

At about 4 main-model calls and 3 other calls per typical turn, 15,000 turns per day is roughly **60,000 main-model calls and 45,000 small-model calls per day**. This is why the design has separate settings for the memory, decision, judge, small and large models.

**Storage, estimated:**

| Data | Bound in code | Estimate |
|---|---|---|
| Facts per user | `facts()` reads up to 200 | 5,000 users x 50 facts x 100 bytes, about 25 MB |
| Chats per user in the sidebar | `threads()` reads up to 100 | small |
| Checkpoints | one per graph step per thread, kept forever | grows with use; the largest store |
| Docs | `data/docs/*.md`, read on every `search_docs` call | 5 files |

---

## 4. Components

```mermaid
flowchart TB
  subgraph CLIENT["Browser"]
    B["Employee"]
  end
  subgraph PROC["One Python process: streamlit run app.py"]
    UI["Streamlit UI (app.py)"]
    RUNL["Run layer (run.py): run config, streaming events"]
    SUP["Supervisor graph (agent.build_agent)"]
    SPECS["Specialist graphs (agents.py): docs, web, people"]
    HAR["Harness and guardrails (middleware.py, guardrails.py)"]
    MEMC["Memory logic (memory.py)"]
    OBSC["Trace middleware (observability.py)"]
    DOCS["Docs search (tools.py) over data/docs"]
  end
  subgraph SUBP["Child processes, started per MCP session"]
    DIR["Directory MCP server (servers/directory_server.py)"]
    TIME["mcp-server-time (uvx)"]
    FETCH["mcp-server-fetch (uvx)"]
  end
  subgraph DISK["Local disk"]
    CHATS[("state.sqlite: checkpoints")]
    FACTS[("state-memory.sqlite: facts, chat titles")]
  end
  subgraph EXT["External services"]
    LLM["Model provider: Anthropic, OpenAI or OpenRouter"]
    DEC["Decision model: chat model or OpenAI Decisions"]
    TAV["Tavily MCP (HTTPS)"]
    LFS["Langfuse (optional)"]
    WEB["Public web pages"]
  end
  B --> UI --> RUNL --> SUP
  SUP --> HAR
  SUP --> SPECS
  SUP --> MEMC
  SUP --> OBSC
  SPECS --> DOCS
  SPECS --> DIR
  SPECS --> TAV
  SPECS --> FETCH
  SUP --> TIME
  FETCH --> WEB
  SUP --> CHATS
  MEMC --> FACTS
  UI --> FACTS
  SUP --> LLM
  SPECS --> LLM
  HAR --> DEC
  RUNL --> LFS
```

| Component | Responsibility | Runs where |
|---|---|---|
| Streamlit UI | sign-in picker, chat list, chat, approval buttons, Memory / Connections / Trace / Outbox panels | `app.py`, one process; `system()` is cached with `st.cache_resource`, so one agent and one pair of databases per process |
| Run layer | build the run config (thread id, Langfuse), turn graph updates into `Event`s | `run.py` |
| Supervisor | owns the conversation, memory, email, guardrails, approval, planning; delegates | `agent.build_agent` |
| Specialists | answer one question each with their own tools and clean context | `agents.specialists` |
| Harness | limits, retries, fallback, PII redaction, policy hook, context editing, summarization | `middleware.harness`, `agents.small_harness` |
| Guardrails | input, output and tool-risk decisions | `guardrails.py`, `decisions.py` |
| Memory | fact extraction, ranking, store helpers, memory tools | `memory.py` |
| State | chat checkpoints and the long-term store | `persistence.open_state` |
| MCP servers | directory, time and fetch as child processes; Tavily remote | `mcp_tools.py`, `servers/` |
| Observability | in-app trace and Langfuse | `observability.py` |
| Evals | golden set, judge, pass^k, scores | `evals.py`, CI |

---

## 5. Data stores

| Store | Technology | Key | Value | Written by | Read by | Retention |
|---|---|---|---|---|---|---|
| Chat checkpoints | LangGraph `SqliteSaver` on `DB_PATH` | `thread_id` (uuid hex from the app) | full graph state: messages, to-dos, `model_route`, pending interrupts | the supervisor graph after each step | the graph at run start; `app.py` via `agent.get_state` for the history and the approval card | forever (no cleanup) |
| Facts | LangGraph `SqliteStore` on `<stem>-memory.sqlite` | namespace `("memories", user_id)`, key uuid hex | `{"fact", "source": "auto" or "tool", "created"}`, card numbers replaced by `[REDACTED]` | `save_fact` (memory writer, `remember`) | `relevant`, `facts`, `recall`, Memory panel | until `forget` or the panel deletes it |
| Chat titles | same `SqliteStore` | namespace `("threads", user_id)`, key `thread_id` | `{"title": first 40 chars of the first message, "updated"}` | `save_thread` from `app.py` | `threads` for the sidebar | forever |
| Company docs | Markdown files in `data/docs/` | file name, `## ` section | text; `<!-- access: hr -->` marks HR-only files | by hand | `search_docs` | in the repo |
| Directory | Python dict `PEOPLE` in `servers/directory_server.py` | lower-case first name | name, team, email | by hand | `find_colleague`, `team_members` | in the repo |
| Outbox | in-memory list `tools.OUTBOX` | none | `{"from", "to", "subject", "body"}` | `send_email` | Outbox panel (only entries from the signed-in user's address), tests | process lifetime |
| Trace events | in-memory list `Trace.events` | none | model or tool event dicts | `Trace` middleware | Trace panel (last 20) | process lifetime |
| Langfuse | external service | trace id, session id, user id | run trees, scores | `CallbackHandler`, `evals.score` | Langfuse UI | per Langfuse settings |

---

## 6. APIs between components

| From | To | Interface | Shape |
|---|---|---|---|
| UI | run layer | `run.thread(thread_id, user_id, tags)` | returns `{"configurable": {"thread_id": ...}}` plus Langfuse `callbacks` and `metadata` when enabled |
| UI | run layer | `run.stream_run(agent, payload, *, context, config)` | yields `Event(kind, text, data)` where kind is `step`, `token` or `interrupt` (the app uses `step` and `token`; it reads a pause from the checkpointer) |
| UI | supervisor | payload | `{"messages": [("user", text)]}` for a new message, `Command(resume={"decisions": [decision]})` after approval |
| UI | supervisor | `agent.get_state(config).values["messages"]` | history for redrawing the chat |
| UI | supervisor | `agent.get_state(config).interrupts` | a pending approval; the UI reads `interrupts[0].value["action_requests"][0]` = `{"name", "args", ...}` |
| UI | store | `facts`, `threads`, `save_thread`, `store.delete(("memories", user_id), key)` | plain dicts |
| Any agent | model | LangChain `BaseChatModel`: `invoke`, `stream`, `bind_tools`, `with_structured_output` | messages in, `AIMessage` out |
| Guardrails, router | decision model | `classifier.invoke({"state": ..., "questions": {id: Question}})` | `ClassifierResponse` with `.choices[id]` (`ChoiceAnswer`) or `.nouls[id].noul` (float) |
| Supervisor | specialist | tool `ask_docs_agent` / `ask_web_agent` / `ask_people_agent` | `(question: str) -> str`, `UserContext` passed as `context=` |
| Agents | MCP servers | MCP over stdio or streamable HTTP via `MultiServerMCPClient` | tools discovered with `get_tools()`; each call returns `(content, artifact)` |
| Tools, middleware | user identity | `runtime.context` through `user_context.current` | `UserContext(user_id, name, role, email)` |
| Graph | state | LangGraph checkpointer and `BaseStore` (`put`, `search`, `delete`) | keyed by `thread_id` and namespaces |
| Run layer, evals | Langfuse | LangChain callbacks; `create_score(name, value, trace_id, data_type="BOOLEAN")` | metadata `langfuse_session_id`, `langfuse_user_id`, `langfuse_tags` |

---

## 7. Key flows

| Flow | Summary | Diagram |
|---|---|---|
| A people or policy question | UI, input guard, supervisor, `ask_people_agent` and the directory MCP server (or `ask_docs_agent` and `search_docs`), output guard, checkpoint, memory writer | [ARCHITECTURE section 5](ARCHITECTURE.md#5-one-request-end-to-end) |
| Facts across chats | after-run extraction, read before every model call | [ARCHITECTURE section 8](ARCHITECTURE.md#8-memory-short-term-and-long-term) |
| Email with approval | interrupt, buttons, resume, tool-risk check, domain hook | [ARCHITECTURE section 12](ARCHITECTURE.md#12-human-approval-pause-and-resume) |
| Evals | golden set x k trials, three graders, scores | [ARCHITECTURE section 14](ARCHITECTURE.md#14-evals-golden-set-judge-passk) |

```mermaid
sequenceDiagram
  participant U as Employee
  participant S as Supervisor
  participant H as Human approval
  participant G as AutoMode and guard_tools
  participant T as send_email
  U->>S: send an email to hr@pvlabs.example
  S->>H: model proposes send_email(to, subject, body)
  H-->>U: run paused, approve / edit / reject
  U->>H: approve
  H->>G: tool call goes to the tool node
  G->>G: is_risky below 0.5 and address ends with COMPANY_DOMAIN
  G->>T: run the tool
  T-->>S: Email sent to hr@pvlabs.example
  S-->>U: final answer
```

---

## 8. Failure modes and how each is handled

| Failure | Detected by | Handling | What the user sees | Gap on branch 08 |
|---|---|---|---|---|
| Model call fails once | exception in the model call | `ModelRetryMiddleware` retries twice; `init_chat_model(max_retries=2)` also retries in the SDK | nothing | none |
| Model provider down | retries exhausted | `ModelFallbackMiddleware` tries `BACKUP_MODEL` if set; otherwise `ModelRetryMiddleware` returns the error as an AI message | an error sentence as the answer | no fallback unless configured |
| Model loops on tools | count of calls | `ModelCallLimitMiddleware` (8) ends the run; `ToolCallLimitMiddleware` (6) blocks further tool calls | a short limit message | none |
| Tool blip (`ConnectionError`, `TimeoutError`) | exception in the tool node | `ToolRetryMiddleware` retries twice (`retry_on=TRANSIENT`); if it still fails, `ToolErrorMiddleware` makes it a message | nothing, or an explanation | none |
| Tool raises anything else (e.g. bad input) | exception in the tool node | not retried; `ToolErrorMiddleware` returns "`<tool>` failed: ... Fix the input." to the model | the model retries with fixed input or explains | none |
| Specialist fails | exception inside `as_tool` | the supervisor's `ToolErrorMiddleware` turns it into a message; specialists have their own retry, limit and error layers | the supervisor answers without that part | none |
| MCP server down at start | `load_mcp` catches the exception or `server_config` returns None | server skipped, shown red; agents built with the rest | Connections panel, fewer abilities | known limit: `load_mcp` is cached per process, so a server that comes back needs a restart |
| MCP server slow at start | `asyncio.wait_for(..., 60)` | timeout counts as down | slow first load | known limit: servers are tried one after another |
| MCP server fails mid-chat | exception in the tool call | `ToolErrorMiddleware` in the specialist's harness | the specialist explains | none |
| Input classifier fails | exception in `InputGuard` | fail closed: `REFUSE` (or allow with `GUARD_FAIL_OPEN=true`) | a refusal | none |
| Output classifier fails | exception in `OutputGuard` | fail closed: `WITHHELD` (or keep with `GUARD_FAIL_OPEN=true`) | a withheld answer | none |
| Tool-risk classifier fails | exception in `AutoModeMiddleware` | supervisor: not caught, the run stops. Specialist: `ToolErrorMiddleware` (outermost there) makes it a tool error; the tool is not run | a Streamlit error, or an explanation | known limit: `GUARD_FAIL_OPEN` and `GUARD_THRESHOLD` do not apply (fixed 0.5) |
| Routing classifier fails | exception in `ModelRouterMiddleware.before_agent` | not caught: the run stops | a Streamlit error | known limit |
| Decision model returns an unknown label | `choice_answer` raises `ValueError` | the input guard fails closed (refuses); the router stops the run | a refusal | none |
| Leaking answer | `OutputGuard` | answer replaced in state by `WITHHELD`; the memory writer skips the turn | the withheld message after the redraw | trade-off: the tokens were already streamed, so the answer can flash before it is replaced |
| Memory extraction fails | exception in `write_memories` | logged and ignored | nothing | none |
| Long chat | message count | `SummarizationMiddleware` past 30 messages keeps 10; `ContextEditingMiddleware` clears old tool results above 20,000 tokens | nothing | none |
| Approval never answered | interrupt saved in the checkpointer | run stays paused; the app reads `agent.get_state(cfg).interrupts` on every draw, so the card survives a refresh or restart | approval card, input disabled | none |
| Process restart | n/a | chats, facts and paused approvals reload from SQLite | chats and memory intact | `OUTBOX` and trace events are lost (in memory) |
| SQLite error (locked, disk full) | exception | not handled | a Streamlit error | no handling |
| Langfuse unavailable | SDK | the handler is a callback; Langfuse is never on the answer path | nothing | not tested |

---

## 9. Scaling notes

| Limit today | Why | Direction |
|---|---|---|
| One process, one agent | `st.cache_resource` builds one agent and one pair of SQLite connections per Streamlit process | a stateless service in front of shared state (planned branch 09) |
| SQLite | one writer at a time, one machine | Postgres checkpointer and store, same LangGraph interfaces (planned branches 09 and 10) |
| Sync agent calls | `agent.stream` / `invoke` block a Streamlit script thread per user | async (`astream`, `ainvoke`); `with_sync` already keeps the async `coroutine` of every MCP tool |
| MCP session per tool call (known limit) | `MultiServerMCPClient.get_tools()` tools open a new session on each call, so a stdio server starts a new child process per call | long-lived sessions, or HTTP servers |
| MCP discovery at start | `load_mcp` tries servers one by one, each with a 60 s timeout | parallel discovery, health checks, reload without restart |
| Docs search | reads and splits every file in `data/docs/` on every call; ranks by word hits | an index with embeddings, filtered by role before ranking |
| Memory ranking (known limit) | reads up to 200 facts and ranks (never filters) by shared words on every model call | semantic search with an embedding index on the store |
| Cost | about 7 model calls per typical turn | `SMALL_MODEL` / `LARGE_MODEL` routing, cheap `MEMORY_MODEL` and `DECISION_MODEL`, first-person filter before extraction |
| Process-global lists | `OUTBOX` and `Trace.events` live in memory and grow without bound; the Outbox panel filters by user, the Trace panel shows everyone's steps | per-user, bounded, persistent logs |

---

## 10. Security

### Threats and controls

| Threat | Control | Code | Gap on branch 08 |
|---|---|---|---|
| Direct prompt injection | `InputGuard` blocks override attempts; profile re-sent on every call | `guardrails.InputGuard`, `make_profile` | rules-based detection is keyword-only offline |
| Reading another user's or HR data | identity only in `context=`, never in messages; HR sections filtered before ranking; per-user memory namespaces; `OutputGuard` leak check | `user_context`, `search_docs`, `memory` | users are picked from a list: no authentication (demo) |
| Harmful real-world action | email needs a person's approval, then tool-risk screening, then the domain hook | `approval()`, `AutoModeMiddleware`, `guard_tools` | none for `send_email` |
| Data exfiltration by email | `send_email` only to addresses ending in `COMPANY_DOMAIN`, compared ignoring case | `guard_tools` | none |
| SSRF through `fetch` | `is_private_url` checks every IPv4 and IPv6 address from `getaddrinfo` and blocks private, loopback and link-local ones, and unresolvable hosts | `middleware.guard_tools`, in the supervisor harness and in `small_harness()` where `fetch` lives | known limit: the check runs before the fetch server resolves the name again (check-then-fetch race) |
| Indirect injection from web pages | web content stays inside `web_agent`; only its final answer reaches the supervisor; `fetch` and `tavily_extract` calls are screened by `AutoModeMiddleware` inside `web_agent`; email stays on the supervisor | `as_tool`, `agents.small_harness` | keyword rules only when offline |
| Card numbers sent to the model or kept | `PIIMiddleware("credit_card", strategy="redact")` on user input; `save_fact` replaces card numbers before storing; the memory writer skips turns a guard ended | `middleware.harness`, `memory.CARD`, `memory.GUARDS` | known limits: input only (not tool results or answers); a message blocked by `InputGuard` is never redacted, so the checkpointer keeps it as typed, and the chat title is the raw first message |
| Secrets in answers | `OutputGuard` leak question | `guardrails.OutputGuard` | trade-off: already streamed before replacement |
| Code execution | calculator walks an AST with + - * / only; no `eval` | `tools.calculator` | none |
| Key leakage | keys from `.env` (git-ignored); Tavily key in a header, not the URL; `check_setup.py` never prints keys | `config.py`, `mcp_tools.server_config` | none |
| Memory poisoning | facts come only from the user's own messages, per user; the user can view and delete them | `memory.py`, Memory panel | none |
| Cost abuse | call limits, specialist limits, optional routing | `harness`, `small_harness`, `router` | none |
| Cross-user visibility in one process | the Outbox panel shows only the signed-in user's emails | `app.py` | known limit: the Trace panel is per process and shows every user's steps |

### The lethal trifecta

An agent is most dangerous when it has **private data**, **untrusted content** and **a way to send data out** at the same time. On branch 08:

| Leg | Where it is | How it is limited |
|---|---|---|
| Private data | supervisor (memory, HR docs for HR users via `docs_agent`) | role filter, per-user memory, `OutputGuard` |
| Untrusted content | `web_agent` (Tavily, fetch) | isolated in its own context; returns text only |
| Sending data out | supervisor `send_email`; `web_agent` `fetch` of any public URL | email: approval + risk check + domain hook. Fetch: no internal addresses (`guard_tools`) and a risk check (`AutoModeMiddleware`) inside `web_agent` |

---

## 11. Trade-offs and alternatives

| Decision | Chosen | Alternative | Why |
|---|---|---|---|
| Agent topology | supervisor with specialists as tools | one agent; a swarm with hand-offs | clean context per job, permissions in one place, one owner of the conversation; costs extra model calls |
| Guardrail answers | decision models with typed questions and thresholds | parse free text from a chat model | typed, thresholdable, swappable (rules offline, any chat model, OpenAI Decisions) |
| Classifier failure | fail closed for input and output | fail open | a company assistant should prefer a refusal to a leak; `GUARD_FAIL_OPEN` flips it |
| Risky actions | human approval plus code rules plus a classifier | trust the model | defence in depth: each layer catches what another misses |
| Memory writing | automatic extraction after each run, filtered by first-person words | only on "remember" | users rarely say "remember"; the filter avoids an extra call on most turns |
| Memory reading | word-overlap ranking, top `MEMORY_K` | embedding search | no extra service offline; named as the production upgrade |
| State | SQLite checkpointer and store | in-memory; Postgres | survives restarts with no server; same interfaces as Postgres |
| Tools from other programs | MCP, each server optional | in-process tools only | reuse of standard servers; degrade instead of fail |
| Provider choice | `MODEL=provider:model` through `init_chat_model` | provider SDKs in code | one-line switch; offline `fake` for tests |
| Tracing | own `Trace` middleware plus Langfuse via callbacks | Langfuse only | the panel works with no account; Langfuse adds sessions, users, cost and scores |
| Evals | exact check, LLM judge and trajectory, pass^k | single run, single grader | pass^k reflects what users experience across repeated asks |
| Output screening | check the finished answer after streaming | buffer the answer and check before showing | streaming keeps the app feeling fast; the cost is that a withheld answer can flash before it is replaced |

### Known limits on branch 08

| Limit | Where | Why it is acceptable here |
|---|---|---|
| A withheld answer can flash before it is replaced | `run.stream_run`, `OutputGuard` | the trade-off above |
| Tool-risk screening uses a fixed 0.5 threshold, and a classifier failure on the supervisor stops the run; the router behaves the same | LangChain `AutoModeMiddleware`, `ModelRouterMiddleware` | both fail safe (nothing risky runs); the guard settings cover only our own guards |
| Memory ranks by shared words and never filters | `memory.relevant` | small fact lists; embeddings are the upgrade |
| MCP servers are discovered once per process, one after another | `mcp_tools.load_mcp` | a restart picks up a recovered server |
| Each MCP tool call opens a new session (a new child process for stdio) | `langchain_mcp_adapters` client tools | simple and stateless; fine at local scale |
| `RuleDecisionModel` answers any unknown Noul as `is_risky` | `decisions.RuleDecisionModel._classify` | offline rules cover the questions in use |
| A blocked message stays raw in the checkpointer; the chat title is the raw first message | `InputGuard`, `memory.save_thread` | neither reaches the model or long-term memory |
| The fetch address check runs before the fetch | `middleware.is_private_url` | closing it needs the fetch server itself to enforce the rule |
| The Trace panel and `OUTBOX` are per process and in memory | `observability.Trace`, `tools.OUTBOX` | demo views; production uses per-user logs |

---

## 12. What the planned branches change

These branches are listed in the README as next steps. They are **planned and optional**; nothing in branch 08 depends on them.

| Branch | Planned change (from the README) |
|---|---|
| `09-advanced-harness` | the full design: service API, ports and adapters, Postgres, rate limits, structured logging, containers |
| `10-aws-ready` | Bedrock, Aurora Postgres, S3, Secrets Manager, ECS Fargate, CloudWatch, infrastructure as code (not deployed) |
