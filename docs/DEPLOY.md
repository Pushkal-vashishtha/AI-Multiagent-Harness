# Deploying to AWS (free tier)

One `t3.micro` EC2 server runs everything with docker compose: the API, the Streamlit UI, Postgres and Caddy (automatic HTTPS). GitHub Actions deploys every change merged into `main`.

```mermaid
flowchart LR
    DEV[Merge PR to main] --> GHA[GitHub Actions]
    GHA -->|build + Trivy| GHCR[(GitHub Container Registry)]
    GHA -->|OIDC, no keys| AWS[AWS: SSM Run Command]
    AWS --> EC2
    subgraph EC2[EC2 t3.micro]
        CADDY[Caddy :443] --> WEB[Streamlit UI]
        CADDY --> API[FastAPI]
        API --> PG[(Postgres)]
        WEB --> PG
    end
    SSM[(SSM Parameter Store: keys)] --> EC2
    GHA -->|ZAP scan| CADDY
    U[Users] -->|HTTPS| CADDY
```

## What it costs

| Piece | Why it's free |
|---|---|
| EC2 `t3.micro`, 30 GB disk, public IP | Free tier (750 hours a month = one server all month) |
| Container images | GitHub Container Registry, free for public images |
| Secrets | SSM Parameter Store standard parameters, free |
| HTTPS certificate and domain | Let's Encrypt via Caddy, with a free `<ip>.sslip.io` hostname |
| Deploys and scans | GitHub Actions, free for public repos |
| Model | An OpenRouter `:free` model |
| Budget alarm | AWS Budgets, free (emails you on the first cent) |

## Security built in

- **No SSH.** Port 22 is closed. The server is managed through SSM Session Manager.
- **No AWS keys in GitHub.** Deploys use OIDC; only this repo's `production` environment can assume the role, and the role can only run commands on this one server.
- **Instance metadata:** IMDSv2 only, and containers can't reach the instance's credentials (hop limit 1).
- **Disk:** the root disk is encrypted.
- **Secrets:** stored as SecureString in SSM, written to owner-only files at deploy time, never baked into the image.
- **Containers** run read-only, as non-root, with all Linux capabilities dropped and `no-new-privileges` set.
- **Access:** the UI sits behind a password. The API uses bearer tokens and rate limits.
- **HTTPS** with HSTS and security headers; the ZAP scan fails the deploy if a header goes missing.
- **Updates:** Ubuntu installs security updates automatically.

## One-time setup

You need the AWS CLI, Terraform and the GitHub CLI (`gh`). Run the commands in PowerShell, from the repo folder.

### 1. Sign in to AWS

```powershell
aws login            # or: aws configure / aws sso login
aws sts get-caller-identity   # should print your account id
```

Use an IAM user or SSO role with admin rights, not the root account.

### 2. Store the app's secrets in SSM Parameter Store

Pick a free model id from https://openrouter.ai/models (filter for "free"; the id ends in `:free`).

```powershell
$P = "/pushkal-ai"
aws ssm put-parameter --name "$P/MODEL" --type String --value "openrouter:<provider>/<model>:free"
aws ssm put-parameter --name "$P/OPENROUTER_API_KEY" --type SecureString --value "<your OpenRouter key>"
aws ssm put-parameter --name "$P/UI_PASSWORD" --type SecureString --value "<a long password for the website>"

# API tokens: one per demo user (pushkal, alex). Keep them; you'll need them to call the API.
$t1 = -join ((48..57)+(97..122) | Get-Random -Count 32 | % {[char]$_})
$t2 = -join ((48..57)+(97..122) | Get-Random -Count 32 | % {[char]$_})
aws ssm put-parameter --name "$P/API_TOKENS" --type SecureString --value "${t1}:pushkal,${t2}:alex"
"pushkal token: $t1"; "alex token: $t2"
```

Optional: `UI_USER` (default `admin`), `TAVILY_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `MCP_SERVERS`. To change a value later, add `--overwrite`, then re-run the Deploy workflow.

### 3. Create the server with Terraform

```powershell
cd infra/terraform
copy terraform.tfvars.example terraform.tfvars   # then set alert_email
terraform init
terraform plan       # read it: about 12 resources
terraform apply
terraform output
```

If `apply` says the GitHub OIDC provider already exists, set `create_github_oidc_provider = false` in `terraform.tfvars` and apply again.

Wait about 3 minutes after `apply` for the first boot to install Docker.

### 4. Tell GitHub where to deploy

```powershell
gh variable set AWS_REGION          --body (terraform output -raw region)
gh variable set AWS_DEPLOY_ROLE_ARN --body (terraform output -raw github_deploy_role_arn)
gh variable set EC2_INSTANCE_ID     --body (terraform output -raw instance_id)
gh variable set APP_URL             --body (terraform output -raw app_url)
```

These are not secrets: the role can only be assumed by this repo's workflow.

### 5. Deploy

Merge a PR into `main`, or run **Actions → Deploy → Run workflow**. The run builds the image, scans it with Trivy, pushes it to GHCR, deploys through SSM, smoke-tests `/healthz` over HTTPS, then runs a ZAP scan.

**First deploy only:** the image package starts out private, so the server can't pull it and the deploy step fails. To fix it, go to GitHub → your profile → **Packages → ai-multiagent-harness → Package settings → Change visibility → Public**. Then click **Re-run failed jobs**.

Open `APP_URL`, sign in with `admin` and your `UI_PASSWORD`. The API is at `APP_URL/api` (docs at `APP_URL/api/docs`):

```powershell
curl.exe -H "Authorization: Bearer <pushkal token>" -H "Content-Type: application/json" `
  -d '{\"message\": \"How many days of annual leave do I get?\", \"stream\": false}' "$APP_URL/api/v1/chat"
# without "stream": false the answer comes back as a Server-Sent Events stream
```

## Google sign-in (optional)

Without it, the UI sits behind a shared password (`UI_PASSWORD`). With it, people sign in with Google, and an allow-list decides who gets in and with which role. Anyone not on the list is refused.

1. **Google Cloud console → APIs & Services**:
   - **OAuth consent screen:** choose External, leave the app in Testing mode, and add your users as test users.
   - **Credentials → Create OAuth client ID:** choose Web application, with the redirect URI `https://<your sslip.io host>/oauth2callback`.
2. Store the settings in SSM, then re-run the Deploy workflow:

```powershell
aws ssm put-parameter --name /pushkal-ai/GOOGLE_CLIENT_ID --type String --value "<client id>"
aws ssm put-parameter --name /pushkal-ai/GOOGLE_CLIENT_SECRET --type SecureString --value "<client secret>"
aws ssm put-parameter --name /pushkal-ai/ALLOWED_USERS --type String --value "you@gmail.com:hr,friend@gmail.com"
```

`ALLOWED_USERS` is `email[:role]` separated by commas, and the role is `employee` (the default) or `hr`. `deploy.sh` writes Streamlit's `secrets.toml`, readable only by the app user, with a cookie secret generated on the server. The OAuth client secret never becomes an environment variable. To go back to the password prompt, delete `GOOGLE_CLIENT_ID` from SSM and redeploy.

## Free-tier limits

- **Groq** (`MODEL`): each model gets 1,000 requests a day and 8,000 tokens a minute. The safety checks run on a *different* model (`DECISION_MODEL=groq:openai/gpt-oss-20b`), so they never compete with the assistant for that budget.
- **Retries:** when Groq rate-limits a request, the app waits and retries up to 5 times. If a safety check still can't run, it fails closed: the answer is withheld, never shown unchecked.
- **OpenRouter** (`BACKUP_MODEL` and embeddings): 50 free requests a day across all its models. Documents are embedded only once, because their vectors are stored. After an embeddings error, search uses keywords only for 10 minutes instead of retrying on every question.

## Knowledge base (RAG) and backups

- **Documents** live in SeaweedFS, an S3-compatible store running on the server (bucket `pushkal-docs`):
  - `docs/` is synced from `data/docs/` in git on every deploy
  - `uploads/all/` and `uploads/hr/` hold the files people add with the UI's **Knowledge base** panel or `POST /api/v1/documents`
  - PDF, DOCX, Markdown and text files, up to 10 MB each
- **Search** is hybrid: keyword ranking plus vector similarity, fused with RRF. HR-only chunks are removed before ranking. Vectors are stored in Postgres with pgvector.
- **Embeddings** come from `EMBEDDING_MODEL` (SSM). The free option is `openrouter:nvidia/nemotron-3.5-embed-1b:free`. If the API is down, search falls back to keywords only.
- **Backups:** a nightly `pg_dump` at 02:15 UTC goes to the bucket `pushkal-backups/db/`, and 7 days are kept. It holds chats, memories and vectors. To run one now: `sudo bash /opt/app/deploy/backup.sh`.

Restore a backup (in a Session Manager shell on the server):

```bash
cd /opt/app/deploy
C="docker compose -f docker-compose.prod.yml"
$C run --rm --no-deps --entrypoint rclone storage-init ls s3:pushkal-backups/db   # pick a file
$C run --rm -T --no-deps --entrypoint rclone storage-init cat s3:pushkal-backups/db/<file>.sql.gz \
  | gunzip | $C exec -T db psql -U assistant assistant
```

The backups sit on the same server as the database, so they protect against mistakes (a bad deploy, deleted data), not against losing the server. For that, point a second rclone remote at AWS S3, Backblaze B2 or Google Drive and copy `pushkal-backups` there.

To use MinIO, Garage or real AWS S3 instead of SeaweedFS, change `S3_ENDPOINT_URL` and the keys. The app only uses the plain S3 API.

## Day to day

| Task | How |
|---|---|
| Ship a change | PR → checks pass → merge → deployed automatically |
| See logs | AWS console → Systems Manager → Session Manager → start session, then `cd /opt/app/deploy && sudo docker compose -f docker-compose.prod.yml logs -f` |
| Change a secret | `aws ssm put-parameter --overwrite ...`, then re-run Deploy |
| Stop paying anything | `terraform destroy` in `infra/terraform` (also deletes the database) |

## Limits

- **Memory:** 1 GB RAM plus 2 GB swap is enough for a demo with a few users, not for heavy traffic. The next step up is `t3.small`, which is not free.
- **Backups:** Postgres lives on the server's disk with no automatic backups. Snapshot the EBS volume if the data matters.
- **Free tier length:** legacy accounts get 12 months; accounts created after July 2025 get credits instead. The budget alarm emails you before any real charge.
