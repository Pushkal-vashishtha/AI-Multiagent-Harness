"""Where the handbook docs come from: a folder on disk or an S3 prefix.

    DOCS_S3_URI empty            data/docs/*.md (the default, offline)
    DOCS_S3_URI=s3://bucket/p/   every *.md under that prefix

Either way the result is the same list of (name, text) pairs, so search_docs
(chunking, the HR access marker, the role filter) doesn't know or care which
one is in use. S3 results are kept in memory for DOCS_CACHE_SECONDS: a search
shouldn't list the bucket on every call, and an edit to a doc still shows up
within a minute without a redeploy.

S3 needs the extra:  uv sync --extra aws
"""
from __future__ import annotations

import logging
import pathlib
import time

from .config import Settings, settings

log = logging.getLogger("pushkal_agent.docs")

Docs = list[tuple[str, str]]
_cache: dict[str, tuple[float, Docs]] = {}   # uri -> (fresh until, docs)


def load_docs(cfg: Settings | None = None, client=None,
              clock=time.monotonic) -> Docs:
    """(name, text) for every handbook doc, from the folder or from S3."""
    cfg = cfg or settings()
    if not cfg.docs_s3_uri:
        return _from_folder(cfg.docs_dir)
    uri, now = cfg.docs_s3_uri, clock()
    cached = _cache.get(uri)
    if cached and now < cached[0]:
        return cached[1]
    try:
        docs = _from_s3(uri, client or _s3_client())
    except Exception:
        if not cached:
            raise
        # S3 hiccup: stale docs beat no docs. Retry on the next search.
        log.warning("S3 docs refresh failed; serving the cached copy", exc_info=True)
        return cached[1]
    _cache[uri] = (now + cfg.docs_cache_seconds, docs)
    return docs


def clear_cache() -> None:
    _cache.clear()


def _from_folder(folder: pathlib.Path) -> Docs:
    return [(p.name, p.read_text()) for p in sorted(folder.glob("*.md"))]


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """s3://bucket/some/prefix -> ("bucket", "some/prefix/")."""
    if not uri.startswith("s3://") or not uri[5:].split("/", 1)[0]:
        raise ValueError(f"DOCS_S3_URI must look like s3://bucket/prefix, got {uri!r}")
    bucket, _, prefix = uri[5:].partition("/")
    # "docs" would also match "docs-old/…": treat the prefix as a folder
    return bucket, (prefix.rstrip("/") + "/") if prefix else ""


def _from_s3(uri: str, client) -> Docs:
    bucket, prefix = parse_s3_uri(uri)
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix)
    keys = sorted(obj["Key"] for page in pages for obj in page.get("Contents", [])
                  if obj["Key"].endswith(".md"))
    return [(key.rsplit("/", 1)[-1],
             client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8"))
            for key in keys]


def _s3_client():
    import boto3  # optional extra: only needed when DOCS_S3_URI is set
    return boto3.client("s3")
