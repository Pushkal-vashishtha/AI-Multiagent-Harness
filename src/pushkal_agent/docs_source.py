"""Where the knowledge-base documents come from, and how uploads get in.

    DOCS_S3_URI empty            data/docs/** on disk (the default, offline)
    DOCS_S3_URI=s3://bucket/p/   every document under that prefix, in AWS S3 or
                                 any S3-compatible store (SeaweedFS, MinIO,
                                 Garage) when S3_ENDPOINT_URL is set

Supported formats: .md, .txt, .pdf, .docx. Every file becomes markdown-ish
text ("# title" / "## section"), so chunking, the HR access marker and the
role filter in rag.py work the same for all of them. A document is HR-only if
it contains "<!-- access: hr -->" or sits in an "hr/" folder (uploads by HR
users land in uploads/hr/).

Extracted text is cached per file version (mtime or ETag): a PDF is parsed
once, not on every search. S3 listings are reused for DOCS_CACHE_SECONDS.
"""
from __future__ import annotations

import io
import logging
import pathlib
import re
import time

from .config import Settings, settings

log = logging.getLogger("pushkal_agent.docs")

Docs = list[tuple[str, str]]
SUPPORTED = (".md", ".txt", ".pdf", ".docx")
HR_MARKER = "<!-- access: hr -->"
MAX_PDF_PAGES = 200            # a 10 MB file can still be a decompression bomb

_cache: dict[str, tuple[float, Docs]] = {}        # uri -> (fresh until, docs)
_text_cache: dict[tuple[str, str], str] = {}     # (path, version) -> text


# ---------------------------------------------------------------- loading
def load_docs(cfg: Settings | None = None, client=None,
              clock=time.monotonic) -> Docs:
    """(name, text) for every document, from the folder or from S3."""
    cfg = cfg or settings()
    if not cfg.docs_s3_uri:
        return _from_folder(cfg.docs_dir)
    uri, now = cfg.docs_s3_uri, clock()
    cached = _cache.get(uri)
    if cached and now < cached[0]:
        return cached[1]
    try:
        docs = _from_s3(uri, client or _s3_client(cfg))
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
    paths = sorted((p for p in folder.rglob("*") if p.suffix.lower() in SUPPORTED
                    and p.is_file()), key=lambda p: p.relative_to(folder).as_posix())
    docs = []
    for p in paths:
        rel = p.relative_to(folder).as_posix()
        version = str(p.stat().st_mtime_ns)
        text = _cached_text(rel, version, lambda p=p: p.read_bytes())
        if text:
            docs.append((p.name, _with_access(rel, text)))
    return docs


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
    objects = sorted((obj["Key"], obj.get("ETag", "")) for page in pages
                      for obj in page.get("Contents", [])
                      if obj["Key"].lower().endswith(SUPPORTED))
    docs = []
    for key, etag in objects:
        text = _cached_text(f"s3://{bucket}/{key}", etag or "",
                            lambda key=key: client.get_object(
                                Bucket=bucket, Key=key)["Body"].read(),
                            cache=bool(etag))
        if text:
            docs.append((key.rsplit("/", 1)[-1], _with_access(key[len(prefix):], text)))
    return docs


def _cached_text(path: str, version: str, read, cache: bool = True) -> str:
    key = (path, version)
    if cache and key in _text_cache:
        return _text_cache[key]
    try:
        text = extract_text(path.rsplit("/", 1)[-1], read())
    except Exception:
        log.warning("could not read %s; skipping it", path, exc_info=True)
        text = ""
    if cache:
        _text_cache[key] = text
    return text


def _with_access(rel_path: str, text: str) -> str:
    """Documents under an hr/ folder are HR-only, like the in-file marker."""
    if "/hr/" in f"/{rel_path}" and HR_MARKER not in text:
        return f"{HR_MARKER}\n{text}"
    return text


# ---------------------------------------------------------------- formats
def extract_text(name: str, data: bytes) -> str:
    """Bytes of a supported file -> markdown-ish text with # / ## headings."""
    suffix = pathlib.PurePath(name).suffix.lower()
    stem = pathlib.PurePath(name).stem.replace("-", " ").replace("_", " ")
    if suffix == ".md":
        return data.decode("utf-8", errors="replace")
    if suffix == ".txt":
        return f"# {stem}\n\n{data.decode('utf-8', errors='replace')}"
    if suffix == ".pdf":
        return _pdf_text(stem, data)
    if suffix == ".docx":
        return _docx_text(stem, data)
    raise ValueError(f"unsupported file type: {suffix or name}")


def _pdf_text(stem: str, data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    title = (reader.metadata.title if reader.metadata else None) or stem
    pages = []
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"## Page {number}\n{text}")
    return f"# {title}\n\n" + "\n\n".join(pages) if pages else ""


def _docx_text(stem: str, data: bytes) -> str:
    from docx import Document
    lines, title = [], stem
    for para in Document(io.BytesIO(data)).paragraphs:
        text, style = para.text.strip(), (para.style.name or "").lower()
        if not text:
            continue
        if style in ("title", "heading 1") and title == stem:
            title = text
        elif style.startswith("heading"):
            lines.append(f"## {text}")
        else:
            lines.append(text)
    return f"# {title}\n\n" + "\n".join(lines) if lines else ""


# ---------------------------------------------------------------- uploads
class UploadError(ValueError):
    """A file the knowledge base won't accept (shown to the user as is)."""


def safe_name(name: str) -> str:
    """A plain file name: no folders, no odd characters, at most 100 long."""
    stem_suffix = pathlib.PurePath(name.replace("\\", "/")).name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", stem_suffix).strip(".-")
    return clean[-100:] or "document"


def validate_upload(name: str, data: bytes, cfg: Settings | None = None) -> str:
    """Check type, size and content; return the extracted text."""
    cfg = cfg or settings()
    suffix = pathlib.PurePath(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise UploadError(f"Only {', '.join(SUPPORTED)} files are supported.")
    if len(data) > cfg.max_upload_mb * 1024 * 1024:
        raise UploadError(f"The file is larger than {cfg.max_upload_mb} MB.")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise UploadError("This file is not a valid PDF.")
    if suffix == ".docx" and not data.startswith(b"PK"):
        raise UploadError("This file is not a valid Word (.docx) document.")
    try:
        text = extract_text(name, data)
    except Exception as e:
        raise UploadError("The file could not be read.") from e
    if len(re.sub(r"\s+|#.*", "", text)) < 20:
        raise UploadError("No text found in this file (is it a scanned image?).")
    return text


def save_upload(name: str, data: bytes, hr_only: bool = False,
                cfg: Settings | None = None, client=None) -> str:
    """Validate and store an uploaded document; it is searchable on the
    next search. Returns the stored file name."""
    cfg = cfg or settings()
    validate_upload(name, data, cfg)
    clean = safe_name(name)
    rel = f"uploads/{'hr' if hr_only else 'all'}/{clean}"
    if cfg.docs_s3_uri:
        bucket, prefix = parse_s3_uri(cfg.docs_s3_uri)
        (client or _s3_client(cfg)).put_object(
            Bucket=bucket, Key=prefix + rel, Body=data,
            ContentType=_content_type(clean))
    else:
        path = cfg.docs_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    clear_cache()                     # the next search lists the new file
    log.info("document uploaded name=%s hr_only=%s bytes=%d", clean, hr_only, len(data))
    return clean


def _content_type(name: str) -> str:
    return {".pdf": "application/pdf", ".md": "text/markdown", ".txt": "text/plain",
            ".docx": "application/vnd.openxmlformats-officedocument."
                     "wordprocessingml.document"}[pathlib.PurePath(name).suffix.lower()]


def _s3_client(cfg: Settings | None = None):
    import boto3  # optional extra: only needed when DOCS_S3_URI is set
    cfg = cfg or settings()
    return boto3.client("s3", endpoint_url=cfg.s3_endpoint_url or None)
