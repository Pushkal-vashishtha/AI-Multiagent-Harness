"""Retrieval-augmented generation: hybrid search over the knowledge base.

    documents (docs_source) ─► chunks ─► embeddings ─► vector store
                                  │                         │
    question ─► role filter ─► keyword rank + vector rank ─► RRF ─► top chunks

- Chunks: one per "## section", long sections split into overlapping windows.
- Access: HR-only chunks are removed BEFORE ranking, so they can't leak
  through either ranking.
- Embeddings: EMBEDDING_MODEL=openrouter:<id> (free models exist) or openai:<id>.
  Empty = deterministic hash vectors: offline, free, used by the tests.
- Store: pgvector in Postgres when DATABASE_URL is set (shared by the API
  and UI processes), else in memory.
- Ranking: reciprocal rank fusion (RRF) of the keyword ranking and the vector
  ranking. If the embedding API fails, search degrades to keyword-only.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass

from .config import Settings, settings
from .docs_source import HR_MARKER, load_docs

log = logging.getLogger("pushkal_agent.rag")

STOPWORDS = {"the", "are", "what", "how", "many", "much", "does", "our",
             "can", "for", "with", "about", "get", "have", "and", "you"}
MAX_CHUNK = 1500          # characters; longer sections are split
OVERLAP = 200
EMBED_BACKOFF_S = 600   # after an embeddings API failure, keyword-only for 10 min
RRF_K = 60                # the usual reciprocal-rank-fusion constant
CANDIDATES = 20           # per ranking, before fusion


@dataclass(frozen=True)
class Chunk:
    id: str
    doc: str
    title: str
    text: str
    access: str           # "all" or "hr"


# ---------------------------------------------------------------- chunking
def chunk_docs(docs: Iterable[tuple[str, str]], embedder_name: str) -> list[Chunk]:
    """Split every doc into sections (one per '## heading'), with access."""
    out = []
    for name, text in docs:
        stem = name.rsplit(".", 1)[0]
        access = "hr" if HR_MARKER in text else "all"
        for part in re.split(r"\n(?=## )", text):
            body = [ln for ln in part.splitlines()
                    if ln.strip() and not ln.startswith(("#", "<!--"))]
            if not body:
                continue  # a title with no text answers nothing
            heads = [ln for ln in part.splitlines() if ln.startswith("#")]
            title = heads[0].lstrip("# ") if heads else stem
            for piece in _windows(part.strip()):
                digest = hashlib.sha256(
                    f"{embedder_name}\0{name}\0{access}\0{piece}".encode()).hexdigest()
                out.append(Chunk(digest[:32], name, title, piece, access))
    return out


def _windows(text: str) -> list[str]:
    if len(text) <= MAX_CHUNK:
        return [text]
    pieces, start = [], 0
    while start < len(text):
        end = min(len(text), start + MAX_CHUNK)
        cut = text.rfind("\n", start + MAX_CHUNK // 2, end)   # prefer a line break
        end = cut if cut > 0 and end < len(text) else end
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
    return pieces


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", text.lower())) - STOPWORDS


# ---------------------------------------------------------------- embeddings
class HashEmbedder:
    """Offline stand-in: a hashed bag of words. Free and deterministic; good
    enough for tests and for MODEL=fake, not a real semantic model."""
    name, dims = "hash-256", 256

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dims
            for w in words(text):
                slot = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=8).digest(), "big")
                vec[slot % self.dims] += 1.0
            out.append(_normalise(vec))
        return out


class ApiEmbedder:
    """Embeddings from an OpenAI-compatible API (OpenRouter or OpenAI)."""

    def __init__(self, spec: str):
        from langchain_openai import OpenAIEmbeddings
        provider, _, model = spec.partition(":")
        if provider == "openrouter":
            client = OpenAIEmbeddings(model=model, base_url="https://openrouter.ai/api/v1",
                                      api_key=os.getenv("OPENROUTER_API_KEY"),
                                      check_embedding_ctx_length=False, chunk_size=32)
        elif provider == "openai":
            client = OpenAIEmbeddings(model=model, check_embedding_ctx_length=False)
        else:
            raise ValueError(f"EMBEDDING_MODEL must be openrouter:<id> or openai:<id>, got {spec!r}")
        self.name, self._client = spec, client

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_normalise(v) for v in self._client.embed_documents(texts)]


def get_embedder(cfg: Settings | None = None):
    cfg = cfg or settings()
    return ApiEmbedder(cfg.embedding_model) if cfg.embedding_model else HashEmbedder()


def _normalise(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


# ---------------------------------------------------------------- stores
class MemoryStore:
    """Vectors in a dict: one process, gone on restart (dev and tests)."""

    def __init__(self):
        self.vectors: dict[str, list[float]] = {}

    def ids(self) -> set[str]:
        return set(self.vectors)

    def upsert(self, rows: list[tuple[Chunk, list[float]]]) -> None:
        self.vectors.update({c.id: v for c, v in rows})

    def delete(self, ids: set[str]) -> None:
        for i in ids:
            self.vectors.pop(i, None)

    def nearest(self, query: list[float], allowed: set[str], k: int) -> list[str]:
        scored = [(sum(a * b for a, b in zip(query, v, strict=False)), i)
                  for i, v in self.vectors.items() if i in allowed]
        return [i for s, i in sorted(scored, reverse=True)[:k] if s > 0]


class PgVectorStore:
    """Vectors in Postgres with pgvector: shared by every process, survives
    restarts. Exact cosine search: fine for thousands of chunks; add an HNSW
    index (and a <=2000-dim model, or halfvec) for millions."""

    def __init__(self, url: str):
        import psycopg
        self._connect = lambda: psycopg.connect(url, autocommit=True)
        with self._connect() as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute("""CREATE TABLE IF NOT EXISTS rag_chunks (
                id text PRIMARY KEY, doc text NOT NULL, title text NOT NULL,
                access text NOT NULL, embedding vector NOT NULL)""")

    def ids(self) -> set[str]:
        with self._connect() as conn:
            return {r[0] for r in conn.execute("SELECT id FROM rag_chunks")}

    def upsert(self, rows: list[tuple[Chunk, list[float]]]) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO rag_chunks (id, doc, title, access, embedding) "
                "VALUES (%s, %s, %s, %s, %s::vector) ON CONFLICT (id) DO NOTHING",
                [(c.id, c.doc, c.title, c.access, _vec(v)) for c, v in rows])

    def delete(self, ids: set[str]) -> None:
        if ids:
            with self._connect() as conn:
                conn.execute("DELETE FROM rag_chunks WHERE id = ANY(%s)", (list(ids),))

    def nearest(self, query: list[float], allowed: set[str], k: int) -> list[str]:
        if not allowed:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM rag_chunks WHERE id = ANY(%s) "
                "AND vector_dims(embedding) = %s "
                "ORDER BY embedding <=> %s::vector LIMIT %s",
                (list(allowed), len(query), _vec(query), k)).fetchall()
        return [r[0] for r in rows]


def _vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


# ---------------------------------------------------------------- the index
class Index:
    """Keeps the store in step with the documents and answers searches."""

    def __init__(self, store, embedder):
        self.store, self.embedder = store, embedder
        self.chunks: dict[str, Chunk] = {}
        self._lock = threading.Lock()
        self._query_vectors: dict[str, list[float]] = {}   # small cache: saves API calls
        self._paused_until = 0.0    # embeddings API failing: don't hammer it

    def _embeddings_paused(self) -> bool:
        return time.monotonic() < self._paused_until

    def _pause_embeddings(self) -> None:
        self._paused_until = time.monotonic() + EMBED_BACKOFF_S

    def sync(self, docs) -> None:
        """Embed new chunks, drop chunks of removed or changed documents.
        Idempotent: every process can call it; unchanged docs cost nothing."""
        with self._lock:
            current = {c.id: c for c in chunk_docs(docs, self.embedder.name)}
            self.chunks = current
            try:
                stored = self.store.ids()
                missing = [c for i, c in current.items() if i not in stored]
                if self._embeddings_paused():
                    missing = []            # retried once the pause is over
                for start in range(0, len(missing), 32):
                    batch = missing[start:start + 32]
                    vectors = self.embedder.embed([f"{c.title}\n{c.text}" for c in batch])
                    self.store.upsert(list(zip(batch, vectors, strict=True)))
                self.store.delete(stored - set(current))
            except Exception:
                # embeddings API down or rate-limited: keyword search still
                # works; the missing vectors are retried after a pause
                self._pause_embeddings()
                log.warning("embedding sync failed; keyword search for %ss",
                            EMBED_BACKOFF_S, exc_info=True)

    def search(self, query: str, role: str, k: int = 2) -> list[Chunk]:
        allowed = {i: c for i, c in self.chunks.items()
                   if c.access == "all" or role == "hr"}   # filter BEFORE ranking
        rankings = [self._keyword_rank(query, allowed)]
        try:
            if not self._embeddings_paused():
                vec = self._query_vector(query)
                rankings.append(self.store.nearest(vec, set(allowed), CANDIDATES))
        except Exception:
            self._pause_embeddings()
            log.warning("query embedding failed; keyword-only search", exc_info=True)
        fused: dict[str, float] = {}
        for ranking in rankings:
            for rank, chunk_id in enumerate(ranking):
                fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
        best = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
        return [allowed[i] for i, _ in best if i in allowed]

    def _query_vector(self, query: str) -> list[float]:
        key = " ".join(query.lower().split())
        if key not in self._query_vectors:
            if len(self._query_vectors) >= 256:
                self._query_vectors.pop(next(iter(self._query_vectors)))  # oldest
            self._query_vectors[key] = self.embedder.embed([query])[0]
        return self._query_vectors[key]

    @staticmethod
    def _keyword_rank(query: str, chunks: dict[str, Chunk]) -> list[str]:
        terms = words(query)
        scored = []
        for i, c in chunks.items():
            low = c.text.lower()
            hits = sum(len(re.findall(rf"\b{re.escape(w)}", low)) for w in terms)
            if hits:
                scored.append((hits, i))
        return [i for _, i in sorted(scored, key=lambda s: (-s[0], s[1]))[:CANDIDATES]]

    def stats(self) -> dict:
        docs = {c.doc for c in self.chunks.values()}
        return {"documents": len(docs), "chunks": len(self.chunks),
                "embeddings": self.embedder.name}


_index: tuple[tuple, Index] | None = None
_index_lock = threading.Lock()


def get_index(cfg: Settings | None = None) -> Index:
    """One index per process (and per store/embedder configuration)."""
    global _index
    cfg = cfg or settings()
    key = (cfg.database_url, cfg.embedding_model)
    with _index_lock:
        if _index is None or _index[0] != key:
            store = PgVectorStore(cfg.database_url) if cfg.database_url else MemoryStore()
            _index = (key, Index(store, get_embedder(cfg)))
        return _index[1]


def search(query: str, role: str, cfg: Settings | None = None, k: int = 2) -> list[Chunk]:
    """Sync with the current documents, then search them."""
    cfg = cfg or settings()
    index = get_index(cfg)
    index.sync(load_docs(cfg))
    return index.search(query, role, k)
