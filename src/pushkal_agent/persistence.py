"""Where state lives. Two kinds, two stores.

    checkpointer  short-term: every message of every chat, per thread_id
    store         long-term: facts about each user, shared by all their chats

Two backends behind the same two interfaces (the Repository idea):

    DATABASE_URL empty          SQLite files next to DB_PATH (one process)
    DATABASE_URL=postgresql://  Postgres (many processes, managed backups)

Nothing else in the code knows which one is in use.
"""
from __future__ import annotations

import pathlib
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore

from .config import Settings, settings


@dataclass
class State:
    checkpointer: object
    store: object
    close: Callable[[], None] = field(default=lambda: None)   # on shutdown


def open_state(cfg: Settings | None = None) -> State:
    """Open (and create if needed) the chat and memory databases."""
    cfg = cfg or settings()
    if cfg.database_url:
        return open_postgres(cfg.database_url)
    chats = pathlib.Path(cfg.db_path)
    chats.parent.mkdir(parents=True, exist_ok=True)
    memory = chats.with_name(chats.stem + "-memory.sqlite")
    saver = SqliteSaver(sqlite3.connect(chats, check_same_thread=False))
    store = SqliteStore(sqlite3.connect(           # manages its own BEGIN
        memory, check_same_thread=False, isolation_level=None))
    store.setup()

    def close():
        saver.conn.close()
        store.conn.close()
    return State(saver, store, close)


def open_postgres(url: str) -> State:
    """Postgres for both stores, sharing one connection pool.
    Needs the extra:  uv sync --extra postgres"""
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.store.postgres import PostgresStore
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(url, max_size=10, open=True, kwargs={
        "autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
    saver, store = PostgresSaver(pool), PostgresStore(pool)
    saver.setup()
    store.setup()
    return State(saver, store, pool.close)


def is_ready(state: State) -> bool:
    """Readiness probe: can we read from the long-term store?"""
    try:
        state.store.search(("health",), limit=1)
        return True
    except Exception:  # noqa: BLE001
        return False
