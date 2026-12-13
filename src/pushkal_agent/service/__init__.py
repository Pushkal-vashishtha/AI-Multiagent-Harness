"""Branch 09: the assistant as a service.

    api.py        HTTP API (FastAPI): chat (streaming), approvals, threads,
                  memories, health and readiness
    auth.py       bearer tokens → UserContext (who is asking)
    ratelimit.py  per-user token bucket (in memory; Redis in a fleet)
    logs.py       JSON logs with a request id on every line

Run:  uv run uvicorn pushkal_agent.service.api:app --port 8000
"""
