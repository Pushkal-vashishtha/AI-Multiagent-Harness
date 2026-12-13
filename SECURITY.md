# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's
[private vulnerability reporting](../../security/advisories/new) instead. You
should get a reply within 7 days.

## How this project is secured

| Layer | Control |
|---|---|
| Before commit | pre-commit hooks: Gitleaks (secrets), Ruff (lint), Bandit (insecure Python), private-key detection |
| Every push / PR | Gitleaks over full history, Bandit + Semgrep (SAST), CodeQL, pip-audit (dependency CVEs), Hadolint (Dockerfile), Trivy (image CVEs), Syft SBOM |
| Weekly | The same scans re-run to catch newly published CVEs; Dependabot PRs for Python, Docker and Actions updates |
| Runtime (app) | Bearer-token auth, per-user rate limits, input/output guardrails, permission-aware retrieval, human approval for emails, PII redaction, non-root container |
| Secrets | Never committed: `.env` is git-ignored; in the cloud they come from a secrets store, not the image |

## Supported versions

Only the latest commit on `main` is supported.
