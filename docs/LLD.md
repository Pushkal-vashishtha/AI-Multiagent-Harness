# Low-Level Design: modules, types and extension points (branch 08)

This document describes the code of the Pushkal AI Assistant on branch `08-tracing-and-evals`: what each file does, how the modules depend on each other, the patterns used, the key data types, how to extend the system, and how it is tested. The system-level view is in [ARCHITECTURE.md](ARCHITECTURE.md) and [HLD.md](HLD.md).

**Contents**
1. [Module map](#1-module-map)
2. [Dependencies](#2-dependencies)
3. [Design patterns](#3-design-patterns)
4. [Key data types](#4-key-data-types)
5. [Our middleware in detail](#5-our-middleware-in-detail)
6. [Key sequences](#6-key-sequences)
7. [FakeModel: the offline test double](#7-fakemodel-the-offline-test-double)
8. [Error handling by function](#8-error-handling-by-function)
9. [Extension points](#9-extension-points)
10. [Testing strategy](#10-testing-strategy)

---

## 1. Module map

All package modules live in `src/pushkal_agent/`.

| File | Responsibility | Key functions and classes | Depends on (inside the repo) |
|---|---|---|---|
| `__init__.py` | package docstring | none | none |
| `config.py` | every setting in one place; loads `.env` | `ROOT`, `Settings` (frozen dataclass), `Settings.from_env`, `settings()` | none |
| `user_context.py` | who is asking | `UserContext`, `DEMO_USERS`, `current(runtime)` | none |
| `prompts.py` | system prompts | `PROFILE`, `SUPERVISOR`, `DOCS_AGENT`, `WEB_AGENT`, `PEOPLE_AGENT` | none |
| `fake_model.py` | offline chat model for the app, tests and CI | `FakeModel`, `RULES`, `fake_facts`, `tool_args` | none |
| `models.py` | build the chat model named by `MODEL` | `get_model(name)`, `describe(model)`, `PROVIDERS` | `config`, `fake_model` |
| `chat.py` | branch 01's plain chatbot, kept for reference and tests | `to_messages`, `reply`, `stream_reply`, `SYSTEM` | none |
| `tools.py` | our tools | `search_docs`, `calculator`, `send_email`, `OUTBOX`, `TOOLS`, `_chunks` | `config`, `user_context` |
| `memory.py` | long-term memory: store helpers, automatic writer, memory tools | `MemoryUpdate`, `GUARDS`, `CARD`, `FIRST_PERSON`, `facts`, `save_fact`, `relevant`, `save_thread`, `threads`, `make_memory_writer`, `remember`, `recall`, `forget`, `MEMORY_TOOLS` | `user_context` |
| `persistence.py` | open the two SQLite databases | `State`, `open_state(cfg)` | `config` |
| `mcp_tools.py` | connect to MCP servers, adapt their tools | `server_config`, `ServerStatus`, `load_mcp` (cached), `mcp_tools(*servers)`, `mcp_status`, `with_sync`, `TAVILY_URL` | `config` |
| `decisions.py` | decision models behind one interface | `ChatDecisionModel`, `RuleDecisionModel`, `choice_answer`, `as_text`, `get_decision_model`, regexes `INJECTION`, `PRIVATE_ASK`, `SENSITIVE`, `SECRET`, `RISKY_ARGS` | `config`, `models` (imported inside `ChatDecisionModel._classify`) |
| `guardrails.py` | input and output guards; the guardrail list | `INPUT_QUESTION`, `LEAK_QUESTION`, `InputGuard`, `OutputGuard`, `guardrails(classifier)`, `REFUSE`, `ESCALATE`, `WITHHELD` | `config`, `user_context` |
| `middleware.py` | the harness around one agent | `make_profile`, `TRANSIENT`, `tool_error_message`, `is_private_url`, `guard_tools`, `harness(model, base_prompt, cfg)` | `config`, `memory`, `models`, `user_context` |
| `observability.py` | in-app trace and Langfuse wiring | `Trace`, `langfuse_enabled`, `langfuse_handler` (cached), `traced`, `flush` | `config` |
| `run.py` | run config and streaming | `Event`, `thread`, `step_line`, `stream_run`, `final_answer` | `observability` |
| `agents.py` | specialists, their harness and the specialist-as-tool wrapper | `small_harness`, `specialist`, `specialists`, `as_tool`, `team` | `prompts`, `decisions`, `mcp_tools`, `middleware`, `tools`, `user_context` |
| `agent.py` | build the supervisor | `build_agent(model, checkpointer, store, trace)`, `approval()`, `router()` | `prompts`, `agents`, `config`, `decisions`, `guardrails`, `mcp_tools`, `memory`, `middleware`, `models`, `tools`, `user_context` |
| `evals.py` | golden set, graders, pass^k, scores | `GOLDEN`, `Verdict`, `make_judge`, `judge`, `tools_used`, `score`, `grade`, `run`, `main` | `config`, `models`, `observability`, `run`, `user_context`, `agent` (imported inside `run`) |
| `app.py` | Streamlit UI | `system()` (cached), `run(payload)`, approval block, panels | `agent`, `mcp_tools`, `memory`, `models`, `observability`, `persistence`, `run`, `tools`, `user_context` |
| `servers/directory_server.py` | our MCP server (stdio) | `mcp = FastMCP("pvlabs-directory")`, `find_colleague`, `team_members`, `PEOPLE` | none (only the `mcp` package) |
| `scripts/check_setup.py` | check Python, `.env`, model, MCP servers and Langfuse; never prints keys | `check_python`, `check_env_file`, `check_model`, `check_mcp`, `check_langfuse`, `CHECKS` | `config`, `mcp_tools`, `models`, `observability` |
| `learn/*.py` | nine small standalone scripts, one idea each, from a plain chatbot to evals | short top-level scripts, run with `uv run python learn/<file>` | `models`, `tools` and others as needed |
| `tests/*.py` | offline test suite ([section 10](#10-testing-strategy)) | one file per concern | the package |
| `.github/workflows/ci.yml` | lint, tests and evals on every push and pull request, `MODEL=fake` | `ruff check`, `pytest -q`, `python -m pushkal_agent.evals` | the package |

---

## 2. Dependencies

Dependencies point one way: from the entry points down to the foundation. There are no cycles. (For readability the diagram leaves out most edges to `config.py` and `user_context.py`, which nearly every module uses; the table above lists them all.) Two imports are done inside functions to keep it that way and to keep imports light: `decisions` imports `models` inside `ChatDecisionModel._classify`, and `evals` imports `agent` inside `run()`.

```mermaid
flowchart TB
  subgraph ENTRY["Entry points"]
    APP["app.py"]
    EVALS["evals.py"]
    CHECK["scripts/check_setup.py"]
  end
  subgraph COMPOSE["Composition"]
    AGENT["agent.py"]
    AGENTS["agents.py"]
  end
  subgraph CONTROL["Control and running"]
    MW["middleware.py"]
    GR["guardrails.py"]
    RUN["run.py"]
  end
  subgraph CAPS["Capabilities"]
    TOOLS["tools.py"]
    MEM["memory.py"]
    MCP["mcp_tools.py"]
    DEC["decisions.py"]
    OBS["observability.py"]
    PERS["persistence.py"]
  end
  subgraph BASE["Foundation"]
    MODELS["models.py"]
    FAKE["fake_model.py"]
    CFG["config.py"]
    UC["user_context.py"]
    PR["prompts.py"]
  end
  SRV["servers/directory_server.py"]

  APP --> AGENT
  APP --> RUN
  APP --> PERS
  APP --> MEM
  APP --> MCP
  APP --> OBS
  APP --> TOOLS
  EVALS --> AGENT
  EVALS --> RUN
  EVALS --> OBS
  CHECK --> MCP
  CHECK --> MODELS
  CHECK --> OBS
  AGENT --> AGENTS
  AGENT --> GR
  AGENT --> MW
  AGENT --> DEC
  AGENT --> MEM
  AGENT --> TOOLS
  AGENT --> MCP
  AGENTS --> MW
  AGENTS --> TOOLS
  AGENTS --> MCP
  MW --> MEM
  MW --> MODELS
  GR --> UC
  RUN --> OBS
  TOOLS --> UC
  MEM --> UC
  DEC --> MODELS
  MCP --> CFG
  PERS --> CFG
  MCP -.->|"stdio child process"| SRV
  MODELS --> FAKE
  MODELS --> CFG
  AGENT --> PR
  AGENTS --> PR
  AGENTS --> DEC
  OBS --> CFG
```

Rules the code follows:
- **Chat models come only from `models.get_model()`**, the one place that maps `MODEL` to a provider. The one other provider reference is `decisions.get_decision_model`, which imports `langchain_openai.decisions.OpenAIClassifier` for `DECISION_MODEL=openai-decisions:<model>`.
- **Only `observability.py` and `evals.py` know Langfuse** inside the package. Nothing on the answer path imports it.
- **Settings come from `config.settings()`.** Inside the package only `config.py` reads the environment; even "is Langfuse on" is the `Settings.langfuse_enabled` field. Provider and Langfuse SDKs read their own keys.
- **Identity comes from `user_context.current(runtime)`**, never from message text.

---

## 3. Design patterns

| Pattern | Where | What it buys |
|---|---|---|
| Strategy | `models.get_model` (fake, Anthropic, OpenAI, OpenRouter); `decisions.get_decision_model` (`RuleDecisionModel`, `ChatDecisionModel`, `OpenAIClassifier`) behind `BaseDecisionModel` | swap the model or classifier with one environment variable |
| Adapter | `mcp_tools.with_sync` (async-only MCP tool to a sync and async `StructuredTool`); `ChatDecisionModel` (a chat model to the decision-model interface); `agents.as_tool` (a whole agent to a tool) | parts with different interfaces plug together |
| Chain of Responsibility / Decorator | the middleware list in `build_agent` and `harness()`; each `wrap_*` hook decorates the next handler, and `guard_tools`, `AutoModeMiddleware` and `InputGuard` can stop the chain | add, remove or reorder rules without touching the agent |
| Factory functions with closures | `build_agent`, `specialist`, `harness`, `make_profile(base_prompt, k)`, `make_memory_writer(model)`, `make_judge` | configured objects built in one place |
| Repository-like helpers | `memory.facts`, `save_fact`, `relevant`, `save_thread`, `threads` hide the store namespaces and value shapes | the app, tools and middleware never build namespaces themselves |
| Facade | `run.stream_run` and `run.thread` hide LangGraph stream modes and run-config keys; `persistence.open_state` hides the two SQLite connections | the UI and tests stay small |
| Observer | `Trace` middleware and the Langfuse `CallbackHandler` watch runs without changing them | tracing on or off with no code changes |
| Null object | `traced()` returns the config unchanged and `langfuse_handler()` returns None when keys are missing | callers never branch on "is Langfuse on" |
| Test double | `FakeModel` (a `BaseChatModel`), `RuleDecisionModel`, the local directory MCP server, `conftest._offline` | offline, free, repeatable tests and CI |
| Value object | frozen dataclasses `UserContext` and `Settings` | identity and settings can't be changed mid-run |
| Checkpoint and resume | LangGraph checkpointer plus `Command(resume=...)` | human approval pauses a run and resumes the same run |

---

## 4. Key data types

### Identity, settings and state

| Type | File | Fields | Notes |
|---|---|---|---|
| `UserContext` | `user_context.py` | `user_id="pushkal"`, `name="Pushkal"`, `role="employee"` (or `"hr"`), `email` | frozen; passed as `context=`; `current()` falls back to the default |
| `Settings` | `config.py` | one field per variable in [ARCHITECTURE section 16](ARCHITECTURE.md#16-configuration-environment-variables), plus `docs_dir` and `langfuse_enabled` (both Langfuse keys set) | frozen; `settings()` rebuilds it on each call |
| `State` | `persistence.py` | `checkpointer: SqliteSaver`, `store: SqliteStore` | returned by `open_state` |
| `ServerStatus` | `mcp_tools.py` | `name`, `ok`, `tools: list[str]`, `error` | one per configured MCP server |
| `Event` | `run.py` | `kind` (`"step"`, `"token"`, `"interrupt"`), `text`, `data` | what the UI consumes |

### Structured outputs

| Type | File | Fields | Used by |
|---|---|---|---|
| `MemoryUpdate` | `memory.py` | `facts: list[str]` | `make_memory_writer` via `with_structured_output` |
| `Verdict` | `evals.py` | `passed: bool`, `reason: str` | the judge agent via `ToolStrategy(Verdict)`; read from `out["structured_response"]` |
| `_NoulOut` | `decisions.py` | `probability_yes` (0 to 1), `reason` | `ChatDecisionModel` for Noul questions |
| `_ChoiceOut` | `decisions.py` | `label`, `confidence` (0 to 1), `reason` | `ChatDecisionModel` for Choice questions |

### Decision questions

| Question id | Type | Defined in | Labels or criteria | Read as |
|---|---|---|---|---|
| `input_verdict` | `Choice` (`INPUT_QUESTION`) | `guardrails.py` | `allow`, `escalate`, `block` | `.choices["input_verdict"].probabilities`, then `_decide(probabilities, threshold)` |
| `leaks` | `Noul` (`LEAK_QUESTION`) | `guardrails.py` | true: reveals something this user must not see | `.nouls["leaks"].noul` |
| `is_risky` | `Noul` | inside `AutoModeMiddleware` (LangChain) | true: could cause harm, exceed authorization, expose data or have an external side effect | `.nouls["is_risky"].noul` against 0.5 |
| `model_route` | `Choice` | inside `ModelRouterMiddleware` (LangChain), labels from `agent.router` | `small`, `large` | kept in state as `model_route` (`ChoiceAnswer`) |

The classifier input is `{"state": ..., "questions": {id: question}}`. `InputGuard` passes the message text; `OutputGuard` passes `{"answer", "user_role"}`; `AutoModeMiddleware` passes the last 30 messages, the tool call and the tool description; `ModelRouterMiddleware` passes the latest `HumanMessage`. `decisions.as_text` turns any of these into one string.

### Records and payloads

| Shape | Example |
|---|---|
| Fact in the store | namespace `("memories", "pushkal")`, key uuid hex, value `{"fact": "I work on the Platform team", "source": "auto", "created": 1.7e9}` |
| Chat title in the store | namespace `("threads", "pushkal")`, key `thread_id`, value `{"title": "first 40 chars", "updated": 1.7e9}` |
| Run config | `{"configurable": {"thread_id": tid}}`, plus `"callbacks": [handler]` and `"metadata": {"langfuse_user_id", "langfuse_session_id", "langfuse_tags"}` when Langfuse is on |
| Interrupt value | `{"action_requests": [{"name": "send_email", "args": {"to", "subject", "body"}, ...}], ...}` |
| Resume decisions | `{"type": "approve"}`, `{"type": "edit", "edited_action": {"name", "args"}}`, `{"type": "reject", "message": "The user said no."}` inside `Command(resume={"decisions": [...]})` |
| Trace event | `{"step": "model", "ms", "tools_called", "tokens"}` or `{"step": "tool:<name>", "ms", "args"}` |
| Golden case | `{"q", "tools": set, "expect": str, "forbid"?: str, "user"?: "pushkal" or "alex", "why"?: str}`; `expect` must appear, `forbid` must not |
| Grade result | `{"q", "passed", "trials", "all_passed", "why_failed": [first reason]}` |
| Outbox entry | `{"from", "to", "subject", "body"}` |

---

## 5. Our middleware in detail

LangChain provides most layers; these six are ours.

| Middleware | Kind | Signature | Logic | Returns |
|---|---|---|---|---|
| `InputGuard(classifier, threshold=0.5, fail_open=False)` | `AgentMiddleware`, `before_agent` with `@hook_config(can_jump_to=["end"])` | `before_agent(state, runtime)` | newest human message, Choice question, `_decide`; on exception allow if `fail_open` else block | None, or `{"messages": [AIMessage(REFUSE or ESCALATE, name="input_guard")], "jump_to": "end"}` |
| `OutputGuard(classifier, threshold=0.5, fail_open=False)` | `AgentMiddleware`, `after_model` | `after_model(state, runtime)` | skip unless the last message is an AI message with content and no tool calls; Noul question with the user's role; on exception p = 0.0 if `fail_open` else 1.0 | None, or `{"messages": [RemoveMessage(id=last.id), AIMessage(WITHHELD, name="output_guard")]}` |
| `Trace()` | `AgentMiddleware`, `wrap_model_call` and `wrap_tool_call` | `wrap_model_call(request, handler)`, `wrap_tool_call(request, handler)` | time the handler, read `usage_metadata` and tool calls | the handler's result, unchanged; appends to `self.events` |
| `guard_tools` | `@wrap_tool_call` function, in `harness()` and `small_harness()` | `guard_tools(request, handler)` | `send_email` whose `to` doesn't end with `company_domain` (both lower-cased), or `fetch` of a URL where `is_private_url` is true | a "Blocked by policy" `ToolMessage`, or `handler(request)` |
| `make_profile(base_prompt, k)` | `@dynamic_prompt` | returns `profile(request) -> str` | base prompt + "You are helping {name} ({role})." + top-k `relevant` facts for the newest human message | the system prompt string |
| `make_memory_writer(model)` | `@after_agent` | returns `write_memories(state, runtime)` | skip if the last message's `name` is in `GUARDS`; first-person filter; structured extraction with `MemoryUpdate`; `save_fact(..., source="auto")`, which replaces `CARD` matches with `[REDACTED]`; exceptions logged | None |

`is_private_url(url)` resolves the host with `socket.getaddrinfo` and returns True if any of its IPv4 or IPv6 addresses is private, loopback or link-local, and for hosts that can't be resolved.

---

## 6. Key sequences

### A specialist call through `as_tool`

```mermaid
sequenceDiagram
  participant SUP as Supervisor tool node
  participant W as Supervisor wrap_tool_call layers
  participant AT as as_tool ask function
  participant SP as Specialist graph
  participant T as Specialist tool
  SUP->>W: ask_docs_agent(question)
  W->>AT: Trace, AutoMode (send_email only, passes), ToolError, ToolRetry, guard_tools, HITL
  AT->>SP: invoke messages = user question, context = current(runtime)
  SP->>T: search_docs(query) under small_harness() (ToolError, guard_tools, AutoMode)
  T-->>SP: sections the role may see
  SP-->>AT: final state
  AT-->>SUP: out messages last content only
```

### Streaming in the UI

`run.stream_run` calls `agent.stream(payload, config, context=..., stream_mode=["updates", "messages"])` and maps each chunk:

```mermaid
flowchart LR
  CH["chunk (mode, data)"] --> M{"mode"}
  M -- "messages" --> TK{"AI message or chunk from node model with text?"}
  TK -- "yes" --> E1["Event token"]
  TK -- "no" --> SKIP["ignored"]
  M -- "updates" --> INT{"has an interrupt key?"}
  INT -- "yes" --> E2["Event interrupt, data = interrupt value"]
  INT -- "no" --> SL["step_line for each new message"]
  SL --> E3["Event step: tool request or tool result line"]
```

`app.run` writes steps into an `st.status` box, appends tokens to the answer, maps the steps to the final message id (`S.steps`), then calls `st.rerun()` so the chat is redrawn from the checkpointer. It ignores `interrupt` events: on every draw the app reads `agent.get_state(cfg).interrupts`, so a paused approval is shown from the checkpointer and survives a refresh.

### Building the supervisor

```mermaid
flowchart TB
  BA["build_agent(model, checkpointer, store, trace)"] --> GM["model or get_model()"]
  BA --> TL["tools: team(model), calculator, send_email, remember, recall, forget, mcp_tools time"]
  BA --> MWL["middleware: trace, guardrails(get_decision_model()), router(), harness(model, SUPERVISOR), TodoListMiddleware(), approval()"]
  BA --> CS["context_schema = UserContext"]
  BA --> ST["checkpointer or InMemorySaver(), store or InMemoryStore()"]
  TL --> TEAM["team: specialists(model), each wrapped by as_tool"]
  GM --> CA["create_agent(...)"]
  TL --> CA
  MWL --> CA
  CS --> CA
  ST --> CA
```

---

## 7. FakeModel: the offline test double

`FakeModel` is a `BaseChatModel` with `disable_streaming = True` (so tool calls are not lost in streams). `bind_tools` records the bound tool names; `_generate` then decides:

| Situation | Answer |
|---|---|
| last message is a `ToolMessage` | `"Here is what I found: "` + the first 600 characters of the tool result |
| `Verdict` is bound (the judge) | a `Verdict` tool call: passed if the EXPECTED text is a substring of the ANSWER |
| `MemoryUpdate` is bound (the extractor) | a `MemoryUpdate` tool call with `fake_facts(message)`: first-person statements without a question mark |
| the system prompt has "from earlier chats:" and the question is about the user | `"From what I remember: "` + those facts |
| a rule in `RULES` matches and its tool is bound | a tool call with `tool_args(name, question)` |
| otherwise | `"(fake model) You asked: ..."` |

`RULES` is ordered and only bound tools count, so the same rule set routes the supervisor to `ask_docs_agent` and the docs specialist to `search_docs`. `send_email`, `forget`, `remember` and `recall` come first so that action words win over topic words.

---

## 8. Error handling by function

| Function | Failure | Behaviour |
|---|---|---|
| `models.get_model` | unknown provider prefix | `ValueError("Unknown provider ...")` |
| `mcp_tools.load_mcp` | a server can't be configured or connected | `ServerStatus(ok=False, error=...)`, others continue |
| `middleware.is_private_url` | DNS failure or bad URL | returns True (treated as unsafe) |
| `tools.calculator` | anything other than numbers and + - * / | `ValueError`: not retried (not in `TRANSIENT`), turned into a message by `ToolErrorMiddleware` |
| any tool | `ConnectionError` or `TimeoutError` | retried twice by `ToolRetryMiddleware`, then a message from `ToolErrorMiddleware` |
| `tools.search_docs` | no matching section the role may see | `"No matching section in the docs you can access."` |
| `memory.remember` / `recall` / `forget` | no store | `"Long-term memory is off."` |
| `memory.make_memory_writer` | extractor error | logged, no facts saved, run unaffected |
| `memory.save_fact` | empty or already known fact; a card number in the fact | returns False, nothing written; the number is replaced by `[REDACTED]` before saving |
| `guardrails.InputGuard` | classifier error | block (or allow with `fail_open`) |
| `guardrails.OutputGuard` | classifier error | withhold (or keep with `fail_open`) |
| `decisions.ChatDecisionModel._classify` | unsupported question type | `ValueError` |
| `decisions.choice_answer` | label not in the allowed labels | `ValueError`, so `InputGuard` fails closed and the router stops the run |
| `evals.main` | any case fails a trial | exit code 1 |
| `observability.flush` | Langfuse off | no-op |

---

## 9. Extension points

### Add a tool
1. Write a typed function with a clear docstring in `tools.py` and decorate it with `@tool`. The docstring is what the model reads.
2. If it needs the user, add `runtime: ToolRuntime[UserContext]` and call `current(runtime)`. The model never sees that argument.
3. Give it to the supervisor (the `tools=` list in `agent.build_agent`) or to a specialist (its list in `agents.specialists`).
4. If it has real-world effects: add its name to the `AutoModeMiddleware(tools=[...])` list next to it (`guardrails.guardrails` for the supervisor, `agents.small_harness` for specialists), and a rule to `guard_tools` if a code-level policy applies. If a person must approve it, put it on the supervisor and add it to `interrupt_on` in `agent.approval`: only the supervisor has a checkpointer to pause and resume.
5. For offline runs, add a rule to `fake_model.RULES` and its arguments to `tool_args`.
6. Add a test, and a case to `evals.GOLDEN` if it is user-facing.

### Add an MCP server
1. Add a branch to `mcp_tools.server_config(name)` that returns a `MultiServerMCPClient` connection dict (`transport` plus `command`/`args` or `url`/`headers`). Put keys in headers, read through `settings()`.
2. Add the name to `MCP_SERVERS` in `.env` and `.env.example`.
3. Hand its tools to an agent with `mcp_tools("name")`.
4. Nothing else changes: `mcp_status`, the Connections panel and `check_setup.py` list it automatically, and a failure is reported instead of raised.

### Add a specialist
1. Add its prompt to `prompts.py`.
2. Add `specialist(model, "x_agent", prompts.X_AGENT, tools)` to `agents.specialists`.
3. Wrap it in `agents.team` with `as_tool(s["x"], "ask_x_agent", "one-line description of when to use it")`.
4. Mention the delegation rule in `prompts.SUPERVISOR`.
5. Add an `ask_x_agent` rule to `fake_model.RULES` (after the specialist's own tool rule) and a test in `tests/test_multi_agent.py`.
6. `small_harness()` already gives the specialist limits, retries, tool errors, `guard_tools` and tool-risk screening for `fetch` and `tavily_extract`. Add a risky tool of its own to that `AutoModeMiddleware` list; anything that needs human approval stays on the supervisor.

### Add a guardrail
1. Define a `Noul` or `Choice` question with clear criteria.
2. Write an `AgentMiddleware` subclass with the right hook (`before_agent` for input, `after_model` for answers, `wrap_tool_call` for tool calls) that calls `classifier.invoke({"state": ..., "questions": {...}})`, compares with a threshold, and decides explicitly what to do on an exception.
3. Add it to `guardrails.guardrails` (order matters: see [ARCHITECTURE section 6](ARCHITECTURE.md#6-the-middleware-stack-order-and-jobs)).
4. Teach `RuleDecisionModel._classify` the new question id. Its last branch treats any unknown Noul id as `is_risky`, so a new Noul needs its own branch.
5. Test the allow path, the block path and a failing classifier (see `test_a_failing_classifier_fails_closed`).

### Switch or add a provider
- **Switch:** set `MODEL=anthropic:...`, `openai:...` or `openrouter:<provider>/<model>` and the matching key. Optional separate models: `MEMORY_MODEL`, `DECISION_MODEL`, `JUDGE_MODEL`, `BACKUP_MODEL`, `SMALL_MODEL`, `LARGE_MODEL`, `TOOL_SELECTOR_MODEL`.
- **Add:** add the provider prefix and its key variable to `models.PROVIDERS` (it must be a provider `init_chat_model` supports), and a line to `.env.example`. `check_setup.py` picks it up from `PROVIDERS`.

### Add a golden case
Append `{"q": ..., "tools": {...}, "expect": ..., "user": ..., "why": ...}` to `evals.GOLDEN`. It runs in CI on the fake model, so the fake model must be able to pass it.

---

## 10. Testing strategy

Every test runs **offline**: `tests/conftest.py` has an autouse fixture `_offline` that sets `MODEL=fake`, `MCP_SERVERS=directory` and a temporary `DB_PATH`, and clears the `load_mcp` cache before and after each test. With `MODEL=fake` the decision model is `RuleDecisionModel`. The suite has 62 tests.

| File | Level | What it proves |
|---|---|---|
| `test_chat.py` | unit | the branch 01 chatbot: system prompt first, `reply` equals the joined stream, unknown provider is a clear error |
| `test_agent.py` | integration | docs answer ("24 days"), exact calculator, HR-only filter for Pushkal vs Alex, small talk uses no tool |
| `test_mcp.py` | integration | directory tools discovered, a bad server is reported not fatal, Tavily key in a header not the URL, the agent finds Lee over MCP |
| `test_harness.py` | unit and integration | harness layers in order (ToolError before ToolRetry), optional fallback layer, card numbers redacted, tool errors become messages, a flaky tool is retried before it becomes an error, private URLs detected including IPv6 loopback |
| `test_memory.py` | integration | a fact crosses chats, memory is per user, questions are not saved, history is per thread, `forget` works, chats and facts survive a reopen of the SQLite files, card numbers never reach memory |
| `test_guardrails.py` | unit and integration | injection refused, harassment escalated, normal questions pass, secrets withheld, failing classifier fails closed, an unknown label fails closed, `choice_answer` sums to 1, approve sends, reject sends nothing, the domain hook blocks after approval and ignores case, risky content blocked by `AutoModeMiddleware`, a blocked message is not saved to memory |
| `test_multi_agent.py` | integration | the supervisor delegates to the right specialist, identity reaches the specialist, `TodoListMiddleware` is in the graph, routing picks large and small, `small_harness()` has `guard_tools` and `AutoModeMiddleware` |
| `test_observability.py` | unit and integration | `Trace` records model and tool steps, Langfuse off without keys, session and user metadata when on, every golden case passes every trial (k = 2) |
| `test_app.py` | UI (Streamlit `AppTest`) | chat replies, docs answer with steps shown, memory across chats in the app, approve flow, a paused approval survives a page refresh |
| `test_learn.py` | smoke | each script in `learn/` runs offline and prints what it promises |

**Test doubles used:** `FakeModel` (the model), `RuleDecisionModel` (the classifier), a `Broken` subclass of it (a failing classifier), a `monkeypatch`ed `langfuse_handler` (Langfuse on), in-memory checkpointer and store (the `build_agent` defaults), and the real local directory MCP server.

**CI** (`.github/workflows/ci.yml`): `uv sync`, `ruff check .`, `pytest -q`, then `python -m pushkal_agent.evals` (pass^3 over the golden set), all with `MODEL=fake`.

**Not covered by tests on this branch:** real providers, the Tavily, time and fetch servers (so the web specialist's screening is checked only by its layer list), Langfuse delivery, `ChatDecisionModel` and `OpenAIClassifier`, and `TOOL_SELECTOR_MODEL`. The known limits are listed in [HLD section 11](HLD.md#known-limits-on-branch-08).
