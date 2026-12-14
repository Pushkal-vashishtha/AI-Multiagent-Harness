# Flows: Pushkal AI Assistant

Step-by-step diagrams of what happens at runtime. Components are described in [HLD.md](HLD.md); code in [LLD.md](LLD.md).

1. [A chat question, end to end](#1-a-chat-question-end-to-end)
2. [Document search (hybrid RAG)](#2-document-search-hybrid-rag)
3. [Uploading a document](#3-uploading-a-document)
4. [Sending an email with human approval](#4-sending-an-email-with-human-approval)
5. [Google sign-in](#5-google-sign-in)
6. [Code to production (CI/CD)](#6-code-to-production-cicd)
7. [Nightly backup](#7-nightly-backup)

---

## 1. A chat question, end to end

"What is the travel per diem?"

```mermaid
sequenceDiagram
    autonumber
    actor U as Employee
    participant UI as Streamlit UI
    participant IG as Input guard
    participant S as Supervisor
    participant D as Docs agent
    participant R as RAG index
    participant OG as Output guard
    participant DB as Postgres

    U->>UI: What is the travel per diem?
    UI->>DB: Load chat and user memories
    DB-->>UI: Chat history and memories
    UI->>IG: Check message (decision model)

    alt Jailbreak or abuse
        IG-->>UI: Refuse and stop
        UI-->>U: Refusal message
    else Allowed
        IG-->>UI: Allowed
        UI->>S: Process question
        S->>S: Plan and pick a specialist
        S->>D: Ask docs agent about travel per diem policy
        D->>R: Search documents (query, role)
        R-->>D: Top 2 role-filtered chunks
        D-->>S: Answer and source (travel-policy.pdf)
        S->>OG: Check final answer

        alt Output contains restricted data
            OG-->>UI: Answer withheld
            UI-->>U: Cannot provide this information
        else Output is allowed
            OG-->>UI: Approved answer
            UI->>DB: Save chat and extract lasting facts
            UI-->>U: Stream steps and answer
        end
    end
```

**Decision flow inside one run:**

```mermaid
flowchart TD
    A([Message]) --> B{Input guard}
    B -- block --> X([Refusal])
    B -- escalate --> Y([Hand-off message])
    B -- allow --> C[Model call]
    C --> D{Tool call?}
    D -- no --> G{Output guard}
    D -- yes --> E{Risky tool?<br/>send_email}
    E -- yes --> H([Pause for human approval])
    E -- no --> F[Run tool / specialist]
    F --> L{Call limits reached?}
    L -- yes --> Z([Stop with a message])
    L -- no --> C
    G -- leak --> W([Answer withheld])
    G -- ok --> OK([Answer shown])
```

## 2. Document search (hybrid RAG)

```mermaid
flowchart LR
    Q["Query + user role"] --> F["1 · Remove chunks<br/>the role may not see"]
    F --> K["2a · Keyword ranking"]
    F --> V["2b · Embed query (cached)<br/>→ pgvector cosine search"]
    K --> RRF["3 · Reciprocal Rank Fusion<br/>score = Σ 1/(60 + rank)"]
    V --> RRF
    RRF --> T["4 · Top 2 chunks<br/>[doc · section] text"]
    V -. "embeddings API down" .-> P["keyword-only<br/>for 10 min"]
    P -.-> RRF
```

Before each search, `Index.sync()` makes the vectors match the documents: chunks of new or changed files are embedded (batches of 32), and chunks of deleted files are removed.

## 3. Uploading a document

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant UI as UI / API
    participant V as Validator
    participant S3 as SeaweedFS (S3)
    participant R as RAG index
    participant E as Embeddings API
    participant PG as pgvector

    U->>UI: upload policy.pdf (HR-only?)
    UI->>UI: HR-only needs role = hr, else 403
    UI->>V: validate
    Note over V: type · size ≤ 10 MB · magic bytes ·<br/>safe name · readable text · ≤ 200 pages
    alt invalid
        V-->>U: 422 with the reason
    end
    V->>S3: put uploads/{all|hr}/policy.pdf
    UI-->>U: 201 Created
    Note over R: next search
    R->>S3: list + read changed files
    R->>R: extract text → chunk
    R->>E: embed new chunks
    E-->>R: vectors
    R->>PG: upsert rag_chunks
```

## 4. Sending an email with human approval

```mermaid
sequenceDiagram
    autonumber
    actor U as Employee
    participant UI as UI
    participant S as Supervisor
    participant H as Human-in-the-loop
    participant DB as Checkpointer

    U->>UI: "Email Alex that I'm on leave Friday"
    UI->>S: run
    S->>H: send_email(to, subject, body)
    H->>DB: save state, pause run
    H-->>UI: approval card (to, subject, body)
    alt approve / edit
        U->>UI: Approve (or edit, then approve)
        UI->>S: resume with the decision
        S->>S: send_email runs
        S-->>U: "Sent"
    else reject
        U->>UI: Reject
        UI->>S: resume: rejected
        S-->>U: "Not sent"
    end
```

The paused run lives in the checkpointer, so approval works across page reloads and API calls (`POST /v1/threads/{id}/decision`).

## 5. Google sign-in

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant B as Browser
    participant APP as Streamlit
    participant G as Google (OIDC)
    participant AL as Allow-list

    B->>APP: open site
    APP-->>B: "Sign in with Google"
    B->>G: login (client id, redirect /oauth2callback)
    U->>G: choose account, consent
    G-->>B: redirect with code
    B->>APP: /oauth2callback?code=…
    APP->>G: exchange code → ID token (verified)
    APP->>AL: email + email_verified
    alt listed and verified
        AL-->>APP: UserContext(role = hr | employee)
        APP-->>B: assistant, signed in
    else not listed
        AL-->>APP: none
        APP-->>B: "Not on the allow-list"
    end
```

The session is a signed cookie (secret generated on the server). The OAuth client secret lives only in a file readable by the app user, never in environment variables.

## 6. Code to production (CI/CD)

```mermaid
flowchart LR
    DEV([git commit]) --> PC["Pre-commit<br/>gitleaks · ruff · bandit"]
    PC --> PR["Pull request"]
    subgraph CI["Checks on every PR (required)"]
        direction TB
        C1["Lint · 117 tests · evals pass^3"]
        C2["SAST: Bandit · Semgrep · CodeQL"]
        C3["Secrets: Gitleaks (full history)"]
        C4["Deps: pip-audit"]
        C5["Container: Hadolint · Trivy · SBOM"]
        C6["IaC: Terraform validate · Checkov ·<br/>compose · Caddyfile · ShellCheck"]
    end
    PR --> CI --> M["Merge to main"]
    subgraph CD["Deploy workflow"]
        direction TB
        B["Build image → Trivy gate<br/>→ push to GHCR (tag = commit)"]
        O["AWS login via OIDC<br/>(no stored keys)"]
        R["SSM Run Command → deploy.sh<br/>secrets from SSM · compose up"]
        H["Smoke test /healthz over HTTPS"]
        Z["OWASP ZAP baseline (DAST)"]
        B --> O --> R --> H --> Z
    end
    M --> CD
```

**What `deploy.sh` does on the server:**

```mermaid
flowchart TD
    A[Read /pushkal-ai/* from SSM] --> B{Google client set?}
    B -- yes --> C[Write Streamlit secrets.toml<br/>uid 1000, mode 0400; no password prompt]
    B -- no --> D[Caddy basic auth<br/>bcrypt hash of UI_PASSWORD]
    C --> E[Create DB password and S3 keys once<br/>write .env, s3.json, backup cron]
    D --> E
    E --> F[docker compose pull + up -d<br/>storage-init runs first: buckets, sync docs]
    F --> H{Caddy config changed?}
    H -- yes --> I[Recreate Caddy]
    H -- no --> J
    I --> J[Wait until the API is healthy]
```

## 7. Nightly backup

```mermaid
sequenceDiagram
    autonumber
    participant C as cron (02:15 UTC)
    participant B as backup.sh
    participant PG as Postgres
    participant RC as rclone
    participant S3 as SeaweedFS

    C->>B: run
    B->>PG: pg_dump (chats, memories, vectors)
    PG-->>B: SQL stream
    B->>RC: gzip → rcat
    RC->>S3: pushkal-backups/db/assistant-<time>.sql.gz
    B->>RC: delete files older than 7 days
```

Restore: `rclone cat` the file, `gunzip`, pipe into `psql` (see [DEPLOY.md](DEPLOY.md)).
