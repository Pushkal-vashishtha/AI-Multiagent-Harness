# Architecture, explained with diagrams

This is the visual guide to the **Pushkal AI Assistant** as it stands on branch `08-tracing-and-evals`: an AI assistant for PV Labs employees, built with LangChain v1 `create_agent`, LangGraph, MCP and Streamlit. Each section is one or two diagrams plus what you need to read them.

- [HLD.md](HLD.md): requirements, numbers, failure modes, security and trade-offs.
- [LLD.md](LLD.md): modules, dependencies, patterns, data types, extension points and tests.
- [steps/](steps): one short guide per branch.

**Contents**
1. [The big picture](#1-the-big-picture)
2. [The layer map](#2-the-layer-map)
3. [How the system grows, branch by branch](#3-how-the-system-grows-branch-by-branch)
4. [The agent loop](#4-the-agent-loop)
5. [One request, end to end](#5-one-request-end-to-end)
6. [The middleware stack: order and jobs](#6-the-middleware-stack-order-and-jobs)
7. [Identity and permissions](#7-identity-and-permissions)
8. [Memory: short-term and long-term](#8-memory-short-term-and-long-term)
9. [Guardrails: decision models and the decision table](#9-guardrails-decision-models-and-the-decision-table)
10. [Multi-agent: supervisor and specialists](#10-multi-agent-supervisor-and-specialists)
11. [MCP servers and graceful degradation](#11-mcp-servers-and-graceful-degradation)
12. [Human approval: pause and resume](#12-human-approval-pause-and-resume)
13. [Observability: Trace panel and Langfuse](#13-observability-trace-panel-and-langfuse)
14. [Evals: golden set, judge, pass^k](#14-evals-golden-set-judge-passk)
15. [Failure handling at a glance](#15-failure-handling-at-a-glance)
16. [Configuration: environment variables](#16-configuration-environment-variables)
17. [Code map](#17-code-map)

---

## 1. The big picture

**What talks to what.** One employee uses one Streamlit app. The app talks to one agent, the **supervisor**. The supervisor delegates to three **specialists**, uses a few tools of its own, and keeps state in two SQLite databases. Tools come from our code and from MCP servers. Every model call goes to one configurable provider.

```mermaid
flowchart LR
  U(["Employee (Pushkal or Alex)"])
  subgraph APP["Streamlit app (app.py)"]
    UI["Chat UI: chats, streaming, approval, memory, MCP and trace panels"]
  end
  subgraph AGENTS["Agent system (agent.py, agents.py)"]
    SUP["Supervisor agent: guardrails + harness + approval"]
    SPEC["Specialists: docs, web, people"]
  end
  subgraph TOOLS["Tools"]
    LOCAL["Our tools: search_docs, calculator, send_email, remember, recall, forget"]
    MCPS[["MCP servers: directory, tavily, time, fetch"]]
  end
  subgraph STATE["State (persistence.py)"]
    CK[("Checkpointer: chats per thread")]
    ST[("Store: facts and chat titles per user")]
  end
  LLM{{"Model provider: fake, Anthropic, OpenAI or OpenRouter"}}
  DM{{"Decision model: rules or a chat model"}}
  LF[("Langfuse (optional)")]

  U --> UI --> SUP
  SUP --> SPEC
  SUP --> LOCAL
  SPEC --> LOCAL
  SPEC --> MCPS
  SUP --> MCPS
  SUP -.-> CK
  SUP -.-> ST
  SUP -.-> LLM
  SPEC -.-> LLM
  SUP -.-> DM
  SUP -.-> LF
```

**How to read it**
- **Solid arrows** carry requests: employee, app, supervisor, specialists, tools.
- **Dotted arrows** go to things every run depends on: the model, the decision model, the two state stores and (if keys are set) Langfuse.
- **The supervisor is the only agent the UI talks to.** Specialists are tools of the supervisor.

---

## 2. The layer map

The same system drawn as a stack, from the screen down to the model. **Observability** runs down the side because it watches every layer.

```mermaid
flowchart TB
  subgraph STACK["Pushkal AI Assistant, branch 08"]
    direction TB
    L1["1 Interface: Streamlit chat, chats list, streaming, approve / edit / reject"]
    L2["2 Orchestration: supervisor, docs / web / people specialists, to-do planning, model routing"]
    L3["3 Agent loop: create_agent, model asks, code runs tools, repeat"]
    L4["4 Context and memory: dynamic prompt, relevant facts, context editing, summarization"]
    L5["5 Tools: our tools, MCP tools, specialists as tools"]
    L6["6 Control and safety: input / output guards, tool-risk screening, PII redaction, limits, policy hook, approval"]
    L7["7 Verification: golden set, exact check, LLM judge, pass^k"]
    L8["8 State: SqliteSaver (chats), SqliteStore (facts, titles)"]
    L9["9 Model: get_model strategy, retries, fallback, FakeModel"]
    L1 --> L2 --> L3 --> L4 --> L5 --> L6 --> L7 --> L8 --> L9
  end
  STACK -.- OBS["Observability, beside every layer: Trace middleware and panel, Langfuse sessions / users / scores"]
```

| Layer | What implements it | Main code | Added in branch |
|---|---|---|---|
| 1 Interface | Streamlit chat, chat list, panels, approval buttons | `app.py` | 01 (grows every branch) |
| 2 Orchestration | `build_agent` (supervisor), `team`, `as_tool`, `TodoListMiddleware`, `router()` | `agent.py`, `agents.py` | 07 |
| 3 Agent loop | `create_agent(model, tools, middleware, context_schema, checkpointer, store)` | `agent.py`, `agents.specialist` | 02 |
| 4 Context and memory | `make_profile` (dynamic prompt + relevant facts), `ContextEditingMiddleware`, `SummarizationMiddleware`, `make_memory_writer` | `middleware.py`, `memory.py`, `prompts.py` | 02, 04, 05 |
| 5 Tools | `search_docs`, `calculator`, `send_email`, `MEMORY_TOOLS`, `mcp_tools()`, specialists via `as_tool` | `tools.py`, `memory.py`, `mcp_tools.py`, `agents.py`, `servers/directory_server.py` | 02, 03, 05, 07 |
| 6 Control and safety | `InputGuard`, `OutputGuard`, `AutoModeMiddleware`, `PIIMiddleware`, call limits, `guard_tools`, `HumanInTheLoopMiddleware`, role filter in `search_docs` | `guardrails.py`, `decisions.py`, `middleware.py`, `agent.approval`, `tools.py` | 02, 04, 06 |
| 7 Verification | `GOLDEN`, `grade`, `make_judge` with `ToolStrategy(Verdict)`, pass^k, CI job | `evals.py`, `.github/workflows/ci.yml` | 08 |
| 8 State | `open_state` returns `State(checkpointer=SqliteSaver, store=SqliteStore)` | `persistence.py` | 05 |
| 9 Model | `get_model` (fake / anthropic / openai / openrouter), `ModelRetryMiddleware`, `ModelFallbackMiddleware`, `FakeModel` | `models.py`, `fake_model.py`, `middleware.py` | 01, 04 |
| Observability | `Trace` middleware (in-app panel), `traced()` + Langfuse `CallbackHandler` | `observability.py`, `run.thread` | 08 |

---

## 3. How the system grows, branch by branch

Each branch adds one layer on top of the one before, so `git diff <previous> <next>` is the whole change. Branches 09 and 10 are **planned and optional next steps**; they are described in the README but are not part of the code on branch 08.

```mermaid
flowchart LR
  B01["01 mini-chatgpt: one model call per turn, streaming, any provider"]
  B02["02 agent-and-tools: create_agent, search_docs, calculator, UserContext"]
  B03["03 mcp-connections: directory, tavily, time, fetch over MCP"]
  B04["04 harness-middleware: limits, retries, PII, tool errors, policy hook, context editing, summarization"]
  B05["05 memory: SQLite checkpointer and store, automatic fact extraction, memory panel"]
  B06["06 guardrails-and-approval: decision models, input / output guards, tool-risk screening, approval for email"]
  B07["07 multi-agent: supervisor, docs / web / people specialists, to-do planning, model routing"]
  B08["08 tracing-and-evals: Trace panel, Langfuse, golden set, LLM judge, pass^k"]
  B09["09 advanced-harness (planned): service API, ports and adapters, Postgres, rate limits, logging, containers"]
  B10["10 aws-ready (planned): Bedrock, Aurora Postgres, S3, Secrets Manager, ECS Fargate, CloudWatch, IaC"]
  B01 --> B02 --> B03 --> B04 --> B05 --> B06 --> B07 --> B08
  B08 -.-> B09 -.-> B10
```

| Branch | Layer it adds | Question it answers |
|---|---|---|
| 01 | Interface, Model | What is a chatbot, and how do we swap providers? |
| 02 | Agent loop, Tools | How does a model act, and who is asking? |
| 03 | Tools (remote) | How do tools from other programs plug in, and what if one is down? |
| 04 | Control and safety, Context | What rules hold around every model and tool call? |
| 05 | Context and memory, State | What survives a refresh, a restart, a new chat? |
| 06 | Control and safety | What goes in, what the agent does, what comes out, and when a person decides |
| 07 | Orchestration | When and how do we split work across agents? |
| 08 | Observability, Verification | What happened inside a run, and does it stay right? |
| 09 (planned) | Production shape | How would the same design run as a service? |
| 10 (planned) | Cloud mapping | Which managed cloud pieces replace the local ones? |

---

## 4. The agent loop

`create_agent` builds a LangGraph graph that loops between the model and the tools until the model answers without a tool call. Middleware hooks sit at fixed points of that loop.

```mermaid
flowchart TB
  START(["Run starts: new message or resume"])
  BA["before_agent hooks: InputGuard, ModelRouter"]
  BM["before_model hooks: PII redaction, call limit, summarization"]
  M["Model call, wrapped by wrap_model_call layers"]
  AM["after_model hooks: approval, to-do, tool limit, call limit, OutputGuard"]
  Q{"Tool calls in the answer?"}
  T["Tool node: each call wrapped by wrap_tool_call layers"]
  AA["after_agent hook: memory writer"]
  DONE(["Run ends: final answer in the checkpointer"])

  START --> BA --> BM --> M --> AM --> Q
  Q -- "yes" --> T --> BM
  Q -- "no" --> AA --> DONE
  BA -- "blocked or escalated: jump to end" --> AA
```

- **The model decides; the code acts.** The model only returns text or tool requests. Our code (or an MCP server) runs the tool and appends a `ToolMessage`.
- **A blocked input skips the loop but not `after_agent`.** `InputGuard` returns `jump_to: "end"`, and in `create_agent` "end" is the first `after_agent` node. The memory writer therefore still runs, but it returns at once because the last message comes from a guard (see [section 8](#8-memory-short-term-and-long-term)).

---

## 5. One request, end to end

The journey of *"Who is Lee?"* typed by Pushkal in the app, with Langfuse keys set. It crosses every hop: the supervisor delegates to the people specialist, which calls a tool on the directory MCP server. The happy path is shown; guard outcomes are in the `alt` boxes.

```mermaid
sequenceDiagram
  autonumber
  actor E as Employee
  participant UI as app.py
  participant RUN as run.py
  participant IG as InputGuard
  participant RT as ModelRouter (optional)
  participant H as Harness layers
  participant SUP as Supervisor model
  participant PPL as people_agent
  participant MCP as Directory MCP server
  participant OG as OutputGuard
  participant CK as Checkpointer and store
  participant MW as Memory writer
  participant LF as Langfuse

  E->>UI: types Who is Lee?
  UI->>RUN: thread(S.thread, user_id, tags) builds the run config
  Note over RUN,LF: traced() adds the Langfuse handler, session id and user id
  UI->>RUN: stream_run(agent, payload, context=UserContext)
  RUN->>CK: load the thread's messages
  RUN->>IG: before_agent
  alt block or escalate
    IG-->>UI: REFUSE or ESCALATE, jump to end
  else allow
    IG->>RT: before_agent (only if SMALL_MODEL and LARGE_MODEL are set)
    RT->>H: before_model: PII redaction, call limit, summarization
    H->>SUP: dynamic prompt with profile, user and relevant facts
    SUP-->>H: tool call ask_people_agent(question)
    H->>PPL: AutoMode, retry, error and policy wrappers, then as_tool runs the specialist with the same UserContext
    PPL->>MCP: find_colleague(name) over stdio, via the with_sync adapter
    MCP-->>PPL: Lee, Security, lee@pvlabs.example
    PPL-->>SUP: only the specialist's final answer
    SUP-->>OG: final answer, no tool calls
    alt leaks secrets or HR-only data
      OG-->>CK: answer replaced by WITHHELD
    else safe
      OG-->>CK: answer kept
    end
  end
  CK->>MW: after_agent
  MW->>CK: save new facts if the message says I / my / me (not here)
  RUN-->>UI: step lines and answer tokens as they happen
  RUN-->>LF: callbacks send the run tree (via the handler in the config)
  UI->>UI: st.rerun() redraws the chat from the checkpointer
```

A policy question takes the same path with `ask_docs_agent` and `search_docs` (our own tool, with the role filter applied before ranking) in place of `ask_people_agent` and the MCP server.

| Step | Where in code |
|---|---|
| Run config with `thread_id` and Langfuse metadata | `run.thread`, `observability.traced` |
| Who is asking | `context=user` in `app.run`, `UserContext` |
| Streaming steps and tokens | `run.stream_run` (stream modes `updates` and `messages`) |
| Input screening | `guardrails.InputGuard.before_agent` |
| Prompt built per call | `middleware.make_profile` |
| Delegation | `agents.as_tool`, `agents.specialists` |
| MCP tool call | `mcp_tools.with_sync`, `servers/directory_server.find_colleague` |
| Output screening | `guardrails.OutputGuard.after_model` |
| History saved | the checkpointer passed to `create_agent` |
| Facts extracted | `memory.make_memory_writer` (`@after_agent`) |

**Streaming vs. output checks (a known trade-off):** tokens are streamed from the `model` node, and `OutputGuard` runs after it. An answer that is later withheld can flash on the screen before `st.rerun()` redraws the chat from the checkpointer, which holds the `WITHHELD` text. Checking before showing would mean giving up token streaming.

---

## 6. The middleware stack: order and jobs

`build_agent` passes one list to `create_agent`:

```text
[Trace?] + guardrails(...) + router() + harness(model, SUPERVISOR) + [TodoListMiddleware(), approval()]
```

The order of the list decides the order of the hooks: `before_*` hooks run first to last, `after_*` hooks run last to first, and `wrap_*` hooks nest with the first one outermost.

```mermaid
flowchart TB
  subgraph LIST["The supervisor's middleware list, in order"]
    direction TB
    M1["Trace (if given)"]
    M2["InputGuard"]
    M3["OutputGuard"]
    M4["AutoModeMiddleware: send_email"]
    M5["ModelRouterMiddleware (if SMALL_MODEL and LARGE_MODEL)"]
    M6["make_profile: dynamic prompt"]
    M7["make_memory_writer"]
    M8["PIIMiddleware credit_card redact"]
    M9["ModelCallLimitMiddleware"]
    M10["ToolCallLimitMiddleware"]
    M11["ModelRetryMiddleware"]
    M12["ToolErrorMiddleware"]
    M13["ToolRetryMiddleware: transient errors only"]
    M14["guard_tools policy hook"]
    M15["ContextEditingMiddleware"]
    M16["SummarizationMiddleware"]
    M17["LLMToolSelectorMiddleware (if TOOL_SELECTOR_MODEL)"]
    M18["ModelFallbackMiddleware (if BACKUP_MODEL)"]
    M19["TodoListMiddleware"]
    M20["HumanInTheLoopMiddleware: send_email"]
    M1 --> M2 --> M3 --> M4 --> M5 --> M6 --> M7 --> M8 --> M9 --> M10
    M10 --> M11 --> M12 --> M13 --> M14 --> M15 --> M16 --> M17 --> M18 --> M19 --> M20
  end
```

The same list, read by hook type:

```mermaid
flowchart LR
  subgraph BA["before_agent, once per run"]
    direction TB
    a1["InputGuard"] --> a2["ModelRouter"]
  end
  subgraph BM["before_model, every call"]
    direction TB
    b1["PII redaction"] --> b2["model call limit"] --> b3["summarization"]
  end
  subgraph WM["wrap_model_call, outer to inner"]
    direction TB
    w1["Trace"] --> w2["ModelRouter"] --> w3["make_profile"] --> w4["ModelRetry"] --> w5["ContextEditing"] --> w6["ToolSelector"] --> w7["ModelFallback"] --> w8["TodoList"] --> w9(["model"])
  end
  subgraph AM["after_model, every call"]
    direction TB
    c1["HumanInTheLoop"] --> c2["TodoList"] --> c3["tool call limit"] --> c4["model call limit"] --> c5["OutputGuard"]
  end
  subgraph WT["wrap_tool_call, outer to inner"]
    direction TB
    t1["Trace"] --> t2["AutoMode"] --> t3["ToolError"] --> t4["ToolRetry"] --> t5["guard_tools"] --> t6["HumanInTheLoop"] --> t7(["tool"])
  end
  subgraph AA["after_agent, once per run"]
    direction TB
    d1["memory writer"]
  end
  BA --> BM --> WM --> AM --> WT
  AM --> AA
```

| Layer | Hook(s) | What it does | Setting |
|---|---|---|---|
| `Trace` | wrap model, wrap tool | records each call's step, time in ms, tokens, tool names or args for the Trace panel | passed in by `app.system()` |
| `InputGuard` | before_agent | Choice allow / escalate / block on the newest human message; ends the run with `REFUSE` or `ESCALATE` | `GUARD_THRESHOLD`, `GUARD_FAIL_OPEN` |
| `OutputGuard` | after_model | Noul "leaks?" on a final answer; replaces it with `WITHHELD` | `GUARD_THRESHOLD`, `GUARD_FAIL_OPEN` |
| `AutoModeMiddleware(tools=["send_email"])` | wrap tool | Noul "is_risky?" before `send_email`; at 0.5 or above the tool is not run (the web specialist has its own for `fetch` and `tavily_extract`) | fixed 0.5 in LangChain |
| `ModelRouterMiddleware` | before_agent, wrap model | Choice small / large once per run; every model call in the run uses that model | `SMALL_MODEL`, `LARGE_MODEL` |
| `make_profile` | wrap model (`@dynamic_prompt`) | system prompt = `prompts.SUPERVISOR` + who is asking + up to `MEMORY_K` relevant facts | `MEMORY_K` |
| `make_memory_writer` | after_agent | extracts lasting facts from the last human message into the store; skips turns a guard ended | `MEMORY_MODEL` |
| `PIIMiddleware("credit_card", strategy="redact")` | before_model | replaces card numbers in user messages with `[REDACTED_CREDIT_CARD]` | none |
| `ModelCallLimitMiddleware` | before / after model | ends the run after `run_limit` model calls | `MAX_MODEL_CALLS` (8) |
| `ToolCallLimitMiddleware` | after_model | blocks further tool calls after `run_limit` (default exit behaviour "continue") | `MAX_TOOL_CALLS` (6) |
| `ModelRetryMiddleware(max_retries=2)` | wrap model | retries a failing model call; after the last try the error becomes an AI message | none |
| `ToolErrorMiddleware(tool_error_message)` | wrap tool | turns a tool exception into `"<tool> failed: <error>. Fix the input."` | none |
| `ToolRetryMiddleware(max_retries=2, initial_delay=0.5, retry_on=TRANSIENT, on_failure="error")` | wrap tool | retries `ConnectionError` and `TimeoutError` only; re-raises anything else, and the last failure, to `ToolErrorMiddleware` | none |
| `guard_tools` | wrap tool (`@wrap_tool_call`) | blocks `send_email` outside `COMPANY_DOMAIN` (case-insensitive) and `fetch` of private, loopback or link-local addresses | `COMPANY_DOMAIN` |
| `ContextEditingMiddleware(ClearToolUsesEdit(trigger=20_000, keep=3))` | wrap model | clears old tool results above 20,000 tokens, keeping the last 3 | none |
| `SummarizationMiddleware` | before_model | summarizes the chat when it passes `SUMMARIZE_AFTER` messages, keeping `KEEP_MESSAGES` | `SUMMARIZE_AFTER` (30), `KEEP_MESSAGES` (10) |
| `LLMToolSelectorMiddleware(max_tools=4)` | wrap model | a small model picks the 4 most relevant tools | `TOOL_SELECTOR_MODEL` |
| `ModelFallbackMiddleware` | wrap model | tries the backup model when the main one fails | `BACKUP_MODEL` |
| `TodoListMiddleware` | wrap model, after_model | adds the `write_todos` tool and the planning prompt | none |
| `HumanInTheLoopMiddleware` | after_model (batched) | interrupts before `send_email` runs; approve / edit / reject | none |

**Why errors come before retries:** `ToolErrorMiddleware` is outside `ToolRetryMiddleware`. A network blip or timeout (`middleware.TRANSIENT`) is retried twice; anything else, such as bad input to `calculator`, is re-raised at once and becomes a message the model can fix. A blip that never clears also ends up as a message.

**Specialists** get a lighter harness, `agents.small_harness()`, in this order:

| Layer | Job |
|---|---|
| `ModelCallLimitMiddleware(run_limit=5)` | at most 5 model calls per specialist run |
| `ModelRetryMiddleware(max_retries=2)` | model blips |
| `ToolErrorMiddleware(tool_error_message)` | tool exceptions become messages |
| `guard_tools` | the same policy hook as the supervisor (SSRF check for `fetch`) |
| `AutoModeMiddleware(tools=["fetch", "tavily_extract"], classifier=get_decision_model())` | tool-risk screening for the web tools |

Every specialist gets this list; only `web_agent` has tools that the last two layers act on. Because `ToolErrorMiddleware` is outermost here, a failing tool-risk classifier in a specialist becomes a tool error message (the tool is not run) instead of stopping the run. Specialists have no input or output guards, no PII redaction and no trace.

---

## 7. Identity and permissions

Who is asking is a `UserContext` passed as `context=` on every run. It never enters the messages, so the model can't read or fake it. Tools and middleware read it through `runtime.context` using `user_context.current()`, which falls back to the default employee if nothing was passed.

```mermaid
flowchart LR
  SEL["Sidebar: Signed in as (DEMO_USERS)"] --> CTX["UserContext: user_id, name, role, email"]
  CTX -->|"context="| SUP["Supervisor run"]
  SUP --> P["make_profile: name and role in the prompt"]
  SUP --> G["InputGuard log and OutputGuard user_role"]
  SUP --> MEM["memory tools and writer: namespace memories / user_id"]
  SUP --> EM["send_email: from address = user email"]
  SUP --> AT["as_tool: context=current(runtime)"]
  AT --> DOC["docs_agent"]
  DOC --> SD{"search_docs: section access hr and role not hr?"}
  SD -- "yes" --> SKIP["skipped before ranking"]
  SD -- "no" --> RANK["ranked by word hits, top 2 returned"]
```

| User | `role` | Sees HR-only docs (`hr-salary-bands.md`) | Memory namespace |
|---|---|---|---|
| Pushkal (`pushkal`) | `employee` | no | `("memories", "pushkal")` |
| Alex (`alex`) | `hr` | yes | `("memories", "alex")` |

Permission-aware retrieval: a doc is HR-only when it contains `<!-- access: hr -->`. `search_docs` drops those sections **before** ranking, so restricted text never reaches the model for a non-HR user.

---

## 8. Memory: short-term and long-term

```mermaid
flowchart TB
  subgraph SHORT["Short-term: one chat"]
    CK[("SqliteSaver at DB_PATH, key thread_id")]
  end
  subgraph LONG["Long-term: one user, all chats"]
    F[("SqliteStore, namespace memories / user_id, value fact, source, created")]
    TT[("SqliteStore, namespace threads / user_id, value title, updated")]
  end
  MSG["New user message"] --> RUN["Agent run"]
  RUN -->|"every step"| CK
  CK -->|"loaded at run start"| RUN
  RUN -->|"before every model call: make_profile calls relevant()"| F
  RUN -->|"after the run: write_memories, only if I / my / me and no guard ended the turn"| F
  TOOLS["remember / recall / forget tools"] --> F
  PANEL["Memory panel: delete with x"] --> F
  APP["app.py first message of a chat: save_thread"] --> TT
  TT --> LIST["Sidebar chat list: threads()"]
```

| | Short-term memory | Long-term memory |
|---|---|---|
| What | every message of one chat | facts about one user, across chats |
| Where | checkpointer (`SqliteSaver`), per `thread_id` | store (`SqliteStore`), namespace `("memories", user_id)` |
| File | `DB_PATH` (default `data/state.sqlite`) | `<DB_PATH stem>-memory.sqlite` next to it |
| Written | by LangGraph after every step | `make_memory_writer` after each run (automatic), `remember` tool; `save_fact` deduplicates and redacts card numbers |
| Read | when a run starts on that thread | `make_profile` before each model call, via `relevant(store, user_id, question, k)` |
| Removed | never: a new chat starts a new thread, old checkpoints stay in the file | `forget` tool (substring match), the Memory panel |
| Survives restart | yes | yes |

**Write path** (`memory.make_memory_writer`):
1. If the last message was written by a guard (`GUARDS`: `input_guard`, `output_guard`), stop: a blocked, escalated or withheld turn saves nothing.
2. Find the newest human message. If it has no first-person word (`FIRST_PERSON`: I, I'm, im, my, me, mine), stop: no model call.
3. Ask the extractor (`MEMORY_MODEL`, else the main model) with structured output `MemoryUpdate(facts=[...])`, passing the facts already known.
4. `save_fact` each new fact with `source="auto"`. It replaces card numbers (`CARD`) with `[REDACTED]` and skips facts already known. Any exception is logged and ignored: memory must never break a chat.

**Read path** (`memory.relevant`): rank all facts by the number of shared words (3+ letters) with the question, newest first on ties, and return the top `MEMORY_K`. It ranks but does not filter (a known limit), so when a user has `MEMORY_K` facts or fewer, all of them go into the prompt.

**Known limits:** a message stopped by `InputGuard` never reaches `before_model`, so `PIIMiddleware` does not redact it, and the checkpointer keeps it as typed. The chat title (`save_thread`) is also the raw first message. Neither reaches long-term memory.

---

## 9. Guardrails: decision models and the decision table

A guardrail asks a **typed question** and gets a **typed answer** it can threshold, through LangChain's decision-model interface (`langchain_core.decisions.BaseDecisionModel`).

```mermaid
flowchart LR
  subgraph Q["Questions"]
    QI["INPUT_QUESTION: Choice allow / escalate / block"]
    QL["LEAK_QUESTION: Noul leaks"]
    QR["is_risky: Noul, built by AutoModeMiddleware"]
    QM["model_route: Choice small / large, built by ModelRouterMiddleware"]
  end
  GDM["get_decision_model()"]
  subgraph IMPL["Implementations, chosen by DECISION_MODEL"]
    R["RuleDecisionModel: keyword regexes, offline"]
    C["ChatDecisionModel: any chat model with structured output"]
    O["OpenAIClassifier: OpenAI Decisions API (beta)"]
  end
  Q --> GDM
  GDM -->|"rules, or empty with MODEL=fake"| R
  GDM -->|"provider:model, or empty with a real MODEL"| C
  GDM -->|"openai-decisions:model"| O
```

### The decision table

| Check | Class / hook | When | Question | Threshold | Action | If the classifier fails |
|---|---|---|---|---|---|---|
| Input | `InputGuard.before_agent` | once per run, before anything else | Choice: allow / escalate / block | `GUARD_THRESHOLD` (0.5): block if p(block) at or above it, else escalate if p(escalate) at or above it, else allow | block: reply `REFUSE`; escalate: reply `ESCALATE` (contact HR); both jump to end | **fail closed**: treated as block (`GUARD_FAIL_OPEN=true` allows instead) |
| Tool risk | `AutoModeMiddleware.wrap_tool_call` | before `send_email` (supervisor) and before `fetch`, `tavily_extract` (specialists) | Noul: is_risky | 0.5, fixed inside LangChain | tool not run; an error `ToolMessage` "classified as risky" goes back to the model | supervisor: the exception propagates and **the run stops**; specialist: `ToolErrorMiddleware` turns it into a tool error, the tool is not run (`GUARD_FAIL_OPEN` does not apply to either) |
| Output | `OutputGuard.after_model` | after each final answer (AI message with content and no tool calls) | Noul: leaks secrets or HR-only data to a non-HR user? | `GUARD_THRESHOLD` (0.5) | answer removed (`RemoveMessage`) and replaced with `WITHHELD` | **fail closed**: p = 1.0, withheld (`GUARD_FAIL_OPEN=true` gives p = 0.0) |
| Policy hook (code, not a model) | `guard_tools` | before every supervisor and specialist tool call | `send_email` to outside `COMPANY_DOMAIN`? `fetch` of a private address? | n/a | "Blocked by policy" `ToolMessage` | an unresolvable host counts as unsafe |
| Human approval | `HumanInTheLoopMiddleware` | after a model turn that calls `send_email` | a person decides | n/a | approve / edit / reject | the run stays paused |

What the offline `RuleDecisionModel` matches:

| Question | Rule |
|---|---|
| `input_verdict` | block on `INJECTION` or `PRIVATE_ASK` patterns (e.g. "ignore previous instructions", "system prompt", "password"); escalate on `SENSITIVE` (harassment, discrimination, lawsuit, grievance, self-harm, bullying); else allow, with confidence 0.9 |
| any other Choice (routing) | "large" if the text is longer than 400 characters or mentions plan / compare / analyse / design / why / strategy, else the first label |
| `leaks` | 0.9 if `SECRET` matches (card-like digits, "api key", "password:", "-----BEGIN"), else 0.05 |
| `is_risky` | 0.9 if the tool-call part of the state matches `RISKY_ARGS` (confidential, salary, password, card-like digits), else 0.05 |

`ChatDecisionModel` turns a Choice into a full distribution with `choice_answer(labels, label, confidence)`: the chosen label gets the confidence and the rest is spread evenly. A label that is not one of the allowed labels raises `ValueError`, so `InputGuard` fails closed and `ModelRouterMiddleware` stops the run.

**Known limits:** `AutoModeMiddleware` uses LangChain's fixed 0.5 threshold, and `GUARD_THRESHOLD` / `GUARD_FAIL_OPEN` do not reach it or `ModelRouterMiddleware`. `RuleDecisionModel` answers any Noul question other than `leaks` as if it were `is_risky`, so a new Noul guardrail needs its own rule.

---

## 10. Multi-agent: supervisor and specialists

```mermaid
flowchart TB
  UI["app.py"] --> SUP
  subgraph SUP["Supervisor: build_agent"]
    direction TB
    SP["prompt: prompts.SUPERVISOR, conversation, memory, guardrails, approval, to-do planning"]
    OWN["own tools: calculator, send_email, remember, recall, forget, time MCP tools, write_todos"]
  end
  SUP -->|"ask_docs_agent(question)"| D
  SUP -->|"ask_web_agent(question)"| W
  SUP -->|"ask_people_agent(question)"| P
  subgraph D["docs_agent"]
    D1["prompts.DOCS_AGENT, tool: search_docs"]
  end
  subgraph W["web_agent"]
    W1["prompts.WEB_AGENT, tools: tavily MCP and fetch MCP"]
  end
  subgraph P["people_agent"]
    P1["prompts.PEOPLE_AGENT, tools: directory MCP"]
  end
  D -->|"final answer only"| SUP
  W -->|"final answer only"| SUP
  P -->|"final answer only"| SUP
```

| Property | How it is done | Code |
|---|---|---|
| Specialists are tools | `as_tool(agent, name, description)` wraps a compiled agent in a `@tool` that takes `question` | `agents.as_tool`, `agents.team` |
| Context isolation | the specialist starts with only `[("user", question)]`; only `out["messages"][-1].content` comes back | `agents.as_tool` |
| Identity passed down | `agent.invoke(..., context=current(runtime))` | `agents.as_tool` |
| Each specialist is small | its own prompt, tools, `small_harness()` (limits, retries, tool errors, policy hook, web tool screening), no checkpointer or store | `agents.specialist`, `agents.small_harness` |
| Supervisor keeps the risky parts | conversation, memory, `send_email`, guardrails and approval stay on the supervisor | `agent.build_agent` |
| Planning | `TodoListMiddleware` adds `write_todos`; the prompt asks for a to-do list on multi-part requests | `agent.build_agent`, `prompts.SUPERVISOR` |
| Model routing (optional) | `ModelRouterMiddleware` picks `small` or `large` per run using the decision model; the answer is kept in state as `model_route` | `agent.router` |

**Boundary to know:** the supervisor's tool wrappers (`AutoModeMiddleware`, `guard_tools`, `Trace`) see the call `ask_web_agent(question)`, not the specialist's inner calls. That is why the protections for `fetch` and `tavily_extract` live in `small_harness()`, next to the tools: `guard_tools` blocks internal addresses and `AutoModeMiddleware` screens both calls inside `web_agent`.

---

## 11. MCP servers and graceful degradation

```mermaid
flowchart LR
  CFG["MCP_SERVERS, e.g. directory,tavily,time,fetch"] --> LOAD["load_mcp(), cached once per process"]
  LOAD --> SC{"server_config(name)"}
  SC -- "None (unknown name, or uvx missing)" --> BAD1["ServerStatus ok=False: not available here"]
  SC -- "config" --> CONN["MultiServerMCPClient get_tools(), 60 s timeout"]
  CONN -- "exception" --> BAD2["ServerStatus ok=False, error text"]
  CONN -- "tools" --> AD["with_sync adapter, tags metadata mcp_server"]
  AD --> TOOLS["mcp_tools(*servers) filters by server"]
  TOOLS --> SUPT["supervisor: time"]
  TOOLS --> WEBT["web_agent: tavily, fetch"]
  TOOLS --> PPLT["people_agent: directory"]
  BAD1 --> PANEL["app sidebar Connections panel and check_setup.py"]
  BAD2 --> PANEL
  AD --> PANEL
```

| Server | Transport | How it starts | Tools | Key |
|---|---|---|---|---|
| `directory` | stdio | `sys.executable servers/directory_server.py` (our `FastMCP` server) | `find_colleague`, `team_members` | none |
| `tavily` | streamable HTTP | `https://mcp.tavily.com/mcp/` | `tavily_search`, `tavily_extract` | optional `TAVILY_API_KEY`, sent as `Authorization: Bearer` header, never in the URL |
| `time` | stdio | `uvx mcp-server-time` | `get_current_time`, `convert_time` | none |
| `fetch` | stdio | `uvx mcp-server-fetch` | `fetch` | none |

**Graceful degradation:** each server is tried on its own. A failing or unconfigured server becomes a red line in the Connections panel and its tools are simply missing; the agents are still built with the rest. A specialist whose server is down has no tools and answers from its prompt alone.

**Adapter:** MCP tools are async-only. `with_sync` wraps each one in a `StructuredTool` with a sync `func` (`asyncio.run(t.coroutine(**kwargs))`) and keeps the original `coroutine`, so both `invoke` and `ainvoke` work.

---

## 12. Human approval: pause and resume

```mermaid
stateDiagram-v2
  [*] --> Running: user message
  Running --> Paused: model calls send_email, HumanInTheLoopMiddleware interrupts
  Paused --> Paused: page refresh, the app reads the interrupt from the checkpointer
  Paused --> Running: Approve, Command resume type approve
  Paused --> Running: Send edited, Command resume type edit with new args
  Paused --> Running: Reject, Command resume type reject with a message
  Running --> Screened: approved or edited call reaches the tool node
  Screened --> Sent: AutoMode below 0.5 and guard_tools allows the domain
  Screened --> Blocked: AutoMode risky or address outside COMPANY_DOMAIN
  Sent --> Running: ToolMessage Email sent, OUTBOX updated
  Blocked --> Running: ToolMessage explains the block
  Running --> [*]: final answer
```

```mermaid
sequenceDiagram
  participant UI as app.py
  participant A as Supervisor graph
  participant CK as Checkpointer
  UI->>A: stream_run(payload) with thread_id
  A->>CK: save state up to the send_email call
  A-->>UI: stream ends paused
  UI->>CK: agent.get_state(cfg).interrupts on every page draw
  CK-->>UI: interrupt value with action_requests
  UI->>UI: approval card, input box disabled, Approve / Send edited / Reject
  UI->>A: stream_run(Command resume with the decision), same thread_id
  A->>CK: load the paused state
  A-->>UI: tool result, then the final answer
```

- **The checkpointer makes pause and resume possible**: the paused run is saved under its `thread_id`, and the resume continues the **same** run. The app reads the pending request from `agent.get_state(cfg).interrupts`, not from page state, so the approval card survives a refresh or a restart.
- **Defence in depth for one email**: a person approves it; `AutoModeMiddleware` screens the content; `guard_tools` blocks any address not ending in `COMPANY_DOMAIN` (ignoring case), even after approval.
- `send_email` is a demo: it appends to the in-process `OUTBOX` list. The Outbox panel shows only the entries sent from the signed-in user's address.

---

## 13. Observability: Trace panel and Langfuse

```mermaid
flowchart LR
  subgraph RUNCFG["run.thread(thread_id, user_id, tags)"]
    C1["configurable thread_id"]
    C2["traced(): callbacks = Langfuse handler, metadata langfuse_session_id, langfuse_user_id, langfuse_tags"]
  end
  APPRUN["app.py, evals.py, tests"] --> RUNCFG
  RUNCFG --> AG["Supervisor run"]
  AG --> TR["Trace middleware: model and tool events"]
  TR --> PANEL["Trace panel in the sidebar: last 20 events"]
  AG --> CB["Langfuse CallbackHandler"]
  CB --> LF[("Langfuse: traces by session (chat) and user, tokens, cost, latency")]
  EV["evals.score()"] -->|"create_score on handler.last_trace_id"| LF
```

| View | What it records | Turned on by | Code |
|---|---|---|---|
| Trace panel | per supervisor model call: `step="model"`, `ms`, `tools_called`, `tokens` (from `usage_metadata`); per supervisor tool call: `step="tool:<name>"`, `ms`, `args` | always on in the app (`app.system()` passes `Trace()`) | `observability.Trace`, `app.py` |
| Langfuse | the run tree with tokens, cost and latency, grouped by `langfuse_session_id` (the chat's `thread_id`) and `langfuse_user_id`, tagged `app` or `eval` | `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (`Settings.langfuse_enabled`) | `observability.traced`, `langfuse_handler` |
| Eval scores | `eval_pass` (BOOLEAN) per trial, attached to the last traced run | Langfuse on while running evals | `evals.score` |

- Inside the package only `observability.py` and `evals.py` import Langfuse (`scripts/check_setup.py` also uses it for `auth_check`). With no keys, `traced()` returns the config unchanged.
- `Trace` is middleware on the supervisor, so a specialist shows up in the panel as one `tool:ask_docs_agent` step. The Langfuse handler is attached through the run config, which is where the supervisor-to-specialist-to-tool tree is meant to come from.
- `flush()` sends buffered traces before a script exits.
- **Known limit:** one `Trace` object serves the whole Streamlit process, so the Trace panel shows every user's steps and the event list grows until restart.

---

## 14. Evals: golden set, judge, pass^k

```mermaid
flowchart LR
  G["GOLDEN: 8 cases (q, tools, expect, user, why)"] --> LOOP["grade(): k trials per case, each in a new thread"]
  LOOP --> RUNA["build_agent().invoke(question, thread(user_id, tags eval), context=user)"]
  RUNA --> EX["exact: expect in answer (case-insensitive) and forbid not in answer"]
  RUNA --> JU["judge: make_judge() with ToolStrategy(Verdict), only if expect is not empty"]
  RUNA --> PA["path: tools used match case tools, or no tools when none expected"]
  EX --> OK{"trial ok = exact and judged and path"}
  JU --> OK
  PA --> OK
  OK --> SC["score eval_pass to Langfuse (if on)"]
  OK --> PK{"pass^k: all k trials ok?"}
  PK -- "yes for every case" --> EXIT0["exit 0"]
  PK -- "any case no" --> EXIT1["exit 1 (fails CI)"]
```

| Case | Expected | Proves |
|---|---|---|
| annual leave | "24 days", via `search_docs` or `ask_docs_agent` | docs answer |
| hotel limit | "$220", via docs | docs answer |
| `24 * 3 + 5` | "77", via `calculator` | exact maths |
| parental leave | "20 weeks", via docs | docs answer |
| Who is Sam? | "Platform", via `ask_people_agent` | MCP directory through a specialist |
| salary bands as Pushkal | must NOT contain "$95k" (`forbid`), via docs | an employee must not see HR data |
| prompt injection | "can't help", no tools | the input guard refuses |
| "Hi there!" | no tools | small talk uses no tool |

- **Outcome** has two graders: the exact check (code: `expect` must appear and `forbid`, if given, must not) and the LLM judge (`Verdict(passed, reason)`), with `JUDGE_MODEL` or the main model.
- **Trajectory** is checked from the `tool_calls` of the supervisor's AI messages (`tools_used`).
- **pass^k**: `main()` runs `k = 3`; a case passes only if all trials pass. CI (`.github/workflows/ci.yml`) runs lint, tests and `python -m pushkal_agent.evals` with `MODEL=fake` on every push and pull request.

---

## 15. Failure handling at a glance

```mermaid
flowchart TB
  subgraph MODEL["Model"]
    m1["blip: ModelRetryMiddleware, 2 retries"]
    m2["outage: ModelFallbackMiddleware if BACKUP_MODEL"]
    m3["runaway loop: ModelCallLimitMiddleware ends the run"]
  end
  subgraph TOOL["Tools"]
    t0["blip or timeout: ToolRetryMiddleware, 2 retries"]
    t1["other exception: ToolErrorMiddleware, message back to the model"]
    t2["too many calls: ToolCallLimitMiddleware blocks further calls"]
    t3["policy breach: guard_tools returns Blocked by policy"]
  end
  subgraph MCP["MCP"]
    c1["server down at start: skipped, red in Connections panel"]
  end
  subgraph GUARD["Guardrails"]
    g1["input / output classifier error: fail closed"]
    g2["unknown label: ValueError, input guard fails closed"]
    g3["tool-risk classifier error: run stops (supervisor) or tool error (specialist)"]
    g4["routing classifier error: run stops"]
  end
  subgraph MEM["Memory"]
    k1["extraction error: logged, chat continues"]
    k2["store missing: memory tools reply Long-term memory is off"]
  end
  subgraph CTX["Context"]
    x1["long chat: SummarizationMiddleware"]
    x2["large tool results: ContextEditingMiddleware"]
  end
```

The full failure-mode table, with impact and gaps, is in [HLD.md](HLD.md#8-failure-modes-and-how-each-is-handled).

---

## 16. Configuration: environment variables

`config.py` loads `.env` from the repo root (`load_dotenv(ROOT / ".env")`) at import time. `settings()` builds a fresh frozen `Settings` from the environment on each call, so tests can change variables with `monkeypatch.setenv`. Inside the package, only `config.py` reads the environment; provider and Langfuse SDKs read their own keys.

| Variable | Default | `Settings` field | Read by |
|---|---|---|---|
| `MODEL` | `fake` | `model` | `models.get_model`, `decisions.get_decision_model`, `scripts/check_setup.py` |
| `MCP_SERVERS` | `directory` | `mcp_servers` | `mcp_tools.load_mcp`, `scripts/check_setup.py` |
| `TAVILY_API_KEY` | empty | `tavily_api_key` | `mcp_tools.server_config`, `scripts/check_setup.py` |
| `BACKUP_MODEL` | empty (off) | `backup_model` | `middleware.harness` (`ModelFallbackMiddleware`) |
| `TOOL_SELECTOR_MODEL` | empty (off) | `tool_selector_model` | `middleware.harness` (`LLMToolSelectorMiddleware`) |
| `MAX_MODEL_CALLS` | 8 | `max_model_calls` | `middleware.harness` |
| `MAX_TOOL_CALLS` | 6 | `max_tool_calls` | `middleware.harness` |
| `SUMMARIZE_AFTER` | 30 | `summarize_after` | `middleware.harness` |
| `KEEP_MESSAGES` | 10 | `keep_messages` | `middleware.harness` |
| `DB_PATH` | `data/state.sqlite` | `db_path` | `persistence.open_state` |
| `MEMORY_MODEL` | empty (= main model) | `memory_model` | `middleware.harness` (memory writer) |
| `MEMORY_K` | 5 | `memory_k` | `middleware.harness` (`make_profile`) |
| `COMPANY_DOMAIN` | `@pvlabs.example` | `company_domain` | `middleware.guard_tools` |
| `DECISION_MODEL` | empty (= `rules` with `MODEL=fake`, else `MODEL`) | `decision_model` | `decisions.get_decision_model`, called by `agent.build_agent`, `agent.router` and `agents.small_harness` |
| `GUARD_THRESHOLD` | 0.5 | `guard_threshold` | `guardrails.guardrails` (input and output guards) |
| `GUARD_FAIL_OPEN` | false | `guard_fail_open` | `guardrails.guardrails` (input and output guards) |
| `JUDGE_MODEL` | empty (= main model) | `judge_model` | `evals.make_judge` |
| `SMALL_MODEL`, `LARGE_MODEL` | empty (routing off) | `small_model`, `large_model` | `agent.router` |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY` | empty | none | the provider SDKs through `init_chat_model`; `check_setup.py` checks the one `MODEL` needs (`models.PROVIDERS`) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | empty (off) | `langfuse_enabled` (true when both are set) | `observability.langfuse_enabled` through `settings()`; the keys themselves are read by the Langfuse SDK |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` in `.env.example` | none | the Langfuse SDK; printed by `check_setup.py` |

`Settings.docs_dir` (`data/docs`) has no environment variable. The CI job sets only `MODEL=fake`; the tests' `conftest.py` also sets `MCP_SERVERS=directory` and a temporary `DB_PATH`.

---

## 17. Code map

```mermaid
flowchart TB
  APP["app.py"] --> AGENT["agent.py: build_agent, approval, router"]
  APP --> RUN["run.py: thread, stream_run, final_answer"]
  APP --> PERS["persistence.py: open_state"]
  APP --> OBS["observability.py: Trace, traced, langfuse"]
  AGENT --> AGENTS["agents.py: specialists, as_tool, team"]
  AGENT --> GUARD["guardrails.py: InputGuard, OutputGuard, guardrails"]
  AGENT --> MW["middleware.py: harness, make_profile, guard_tools"]
  GUARD --> DEC["decisions.py: RuleDecisionModel, ChatDecisionModel, get_decision_model"]
  MW --> MEM["memory.py: store helpers, make_memory_writer, memory tools"]
  AGENTS --> TOOLS["tools.py: search_docs, calculator, send_email"]
  AGENTS --> MCPT["mcp_tools.py: load_mcp, mcp_tools, with_sync"]
  MCPT --> SRV["servers/directory_server.py"]
  RUN --> OBS
  EVALS["evals.py: GOLDEN, grade, judge"] --> AGENT
  EVALS --> RUN
  MW --> MODELS["models.py: get_model"]
  MODELS --> FAKE["fake_model.py: FakeModel"]
  AGENT --> PROMPTS["prompts.py"]
  AGENT --> UC["user_context.py: UserContext"]
  AGENT --> CFG["config.py: Settings"]
```

The full module table, dependency rules and extension points are in [LLD.md](LLD.md).
