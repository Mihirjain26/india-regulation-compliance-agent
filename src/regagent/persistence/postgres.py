"""PostgreSQL audit ledger (`LedgerSink`) and LangGraph checkpoint saver builders."""
from __future__ import annotations

import json
import logging
import math
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from regagent.guardrails import PiiGuard, get_default_guard, sanitize_payload

_logger = logging.getLogger(__name__)


def _make_pool_configure(statement_timeout_ms: int):
    timeout_val = max(0, int(statement_timeout_ms))

    def _configure(conn: Any) -> None:
        if timeout_val > 0:
            conn.execute(f"SET statement_timeout = {timeout_val}")

    return _configure


def open_shared_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int = 10,
    timeout: float = 5.0,
    connect_timeout: int = 5,
    statement_timeout_ms: int = 8000,
) -> ConnectionPool[Any]:
    """Open one shared pooled-Neon-safe ConnectionPool (`prepare_threshold=None`, timeouts set)."""
    clean_dsn = (dsn or "").strip()
    if not clean_dsn:
        raise ValueError("open_shared_pool requires a non-empty PostgreSQL DSN.")
    return ConnectionPool(
        conninfo=clean_dsn,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        check=ConnectionPool.check_connection,
        configure=_make_pool_configure(statement_timeout_ms),
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": dict_row,
            "connect_timeout": max(1, int(connect_timeout)),
        },
        open=True,
    )

_CREATE_LEDGER_STMTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS regagent_audit_ledger (
        id BIGSERIAL PRIMARY KEY,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        thread_id TEXT,
        tool TEXT,
        caller_subject TEXT,
        caller_role TEXT,
        verdict TEXT,
        flags TEXT[] NOT NULL DEFAULT '{}',
        safe_query TEXT,
        hit_act_ids TEXT[] NOT NULL DEFAULT '{}',
        payload JSONB NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_regagent_audit_thread ON regagent_audit_ledger (thread_id)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_audit_subject ON regagent_audit_ledger (caller_subject)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_audit_created ON regagent_audit_ledger (created_at DESC)",
)


def _scrub_json_value(value: Any) -> Any:
    """Strip NUL bytes and replace non-finite floats so Postgres `JSONB`/`TEXT` inserts never fail."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {_scrub_json_value(str(k)): _scrub_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_json_value(item) for item in value]
    return value


def _str_list_field(raw: Any) -> list[str]:
    if raw is None or isinstance(raw, (str, bytes)):
        return [str(raw).replace("\x00", "")] if raw else []
    if isinstance(raw, (list, tuple, set, frozenset)):
        return [str(x).replace("\x00", "") for x in raw]
    return [str(raw).replace("\x00", "")]


def _extract_ledger_columns(safe_entry: dict[str, Any]) -> dict[str, Any]:
    flags = _str_list_field(safe_entry.get("flags"))
    act_ids = _str_list_field(safe_entry.get("hit_act_ids"))
    raw_sub = safe_entry.get("caller_subject") or safe_entry.get("subject")
    raw_role = safe_entry.get("caller_role") or safe_entry.get("role")
    return {
        "thread_id": str(safe_entry["thread_id"]).replace("\x00", "") if safe_entry.get("thread_id") else None,
        "tool": str(safe_entry["tool"]).replace("\x00", "") if safe_entry.get("tool") else None,
        "caller_subject": str(raw_sub).replace("\x00", "") if raw_sub else None,
        "caller_role": str(raw_role).replace("\x00", "") if raw_role else None,
        "verdict": str(safe_entry["verdict"]).replace("\x00", "") if safe_entry.get("verdict") else None,
        "flags": flags,
        "safe_query": (
            str(safe_entry["safe_query"]).replace("\x00", "")
            if safe_entry.get("safe_query") is not None
            else None
        ),
        "hit_act_ids": act_ids,
        "payload": safe_entry,
    }


class InMemoryLedgerSink:
    """Thread-safe offline test double implementing `LedgerSink` with defensive PII scrubbing."""

    def __init__(self, *, guard: PiiGuard | None = None, max_rows: int = 1000) -> None:
        self._guard = guard
        self._max_rows = max(1, int(max_rows))
        self._lock = threading.Lock()
        self.rows: list[dict[str, Any]] = []

    def append(self, entry: dict[str, Any]) -> None:
        # Scrub defensively even if caller bypassed SafeSinkDispatcher.
        safe_entry, counts = sanitize_payload(entry, guard=self._guard or get_default_guard())
        if "GUARD_FAILURE" in counts:
            _logger.warning("InMemoryLedgerSink received fail-closed GUARD_FAILURE scrub.")
        row = dict(safe_entry)
        row.setdefault("created_at", datetime.now(UTC).isoformat())
        with self._lock:
            self.rows.append(row)
            if len(self.rows) > self._max_rows:
                del self.rows[: len(self.rows) - self._max_rows]

    def query_entries(
        self,
        *,
        thread_id: str | None = None,
        caller_subject: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        with self._lock:
            snapshot = list(reversed(self.rows))
        for row in snapshot:
            if thread_id is not None and row.get("thread_id") != thread_id:
                continue
            subj = row.get("caller_subject") or row.get("subject")
            if caller_subject is not None and subj != caller_subject:
                continue
            matched.append(dict(row))
            if len(matched) >= max(1, int(limit)):
                break
        return matched


class PostgresLedgerSink:
    """Append-only PostgreSQL audit ledger enforcing fail-closed PII scrubbing prior to INSERT."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        pool: ConnectionPool[Any] | None = None,
        guard: PiiGuard | None = None,
        min_size: int = 1,
        max_size: int = 5,
        timeout: float = 5.0,
        connect_timeout: int = 5,
        statement_timeout_ms: int = 8000,
        setup_schema: bool = True,
    ) -> None:
        self._guard = guard
        self._owns_pool = pool is None
        if pool is not None:
            self._dsn = (dsn or "").strip()
            self._pool = pool
        else:
            if not dsn or not dsn.strip():
                raise ValueError("PostgresLedgerSink requires a non-empty PostgreSQL DSN.")
            self._dsn = dsn.strip()
            self._pool = open_shared_pool(
                self._dsn,
                min_size=min_size,
                max_size=max_size,
                timeout=timeout,
                connect_timeout=connect_timeout,
                statement_timeout_ms=statement_timeout_ms,
            )
        if setup_schema:
            try:
                self.setup()
            except Exception:
                if self._owns_pool:
                    self._pool.close()
                raise

    def setup(self) -> None:
        with self._pool.connection() as conn:
            for stmt in _CREATE_LEDGER_STMTS:
                conn.execute(stmt)

    def append(self, entry: dict[str, Any]) -> None:
        # Never persist unverified payloads directly to PostgreSQL.
        safe_entry, counts = sanitize_payload(entry, guard=self._guard or get_default_guard())
        if "GUARD_FAILURE" in counts:
            _logger.warning("PostgresLedgerSink received fail-closed GUARD_FAILURE scrub.")
        cols = _extract_ledger_columns(safe_entry)
        cleaned_payload = _scrub_json_value(cols["payload"])
        json_safe = json.loads(json.dumps(cleaned_payload, default=str, allow_nan=False))
        with self._pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO regagent_audit_ledger (
                    thread_id, tool, caller_subject, caller_role,
                    verdict, flags, safe_query, hit_act_ids, payload
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    cols["thread_id"],
                    cols["tool"],
                    cols["caller_subject"],
                    cols["caller_role"],
                    cols["verdict"],
                    cols["flags"],
                    cols["safe_query"],
                    cols["hit_act_ids"],
                    Jsonb(json_safe),
                ),
            )

    def query_entries(
        self,
        *,
        thread_id: str | None = None,
        caller_subject: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if thread_id is not None:
            clauses.append("thread_id = %s")
            params.append(thread_id)
        if caller_subject is not None:
            clauses.append("caller_subject = %s")
            params.append(caller_subject)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 200)))
        sql = (
            "SELECT id, created_at, thread_id, tool, caller_subject, caller_role, "
            "verdict, flags, safe_query, hit_act_ids, payload "
            f"FROM regagent_audit_ledger {where} ORDER BY id DESC LIMIT %s"
        )
        with self._pool.connection() as conn:
            rows: Sequence[dict[str, Any]] = conn.execute(sql, tuple(params)).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if item.get("created_at") is not None:
                item["created_at"] = item["created_at"].isoformat()
            out.append(item)
        return out

    def ping(self) -> bool:
        """Execute a lightweight `SELECT 1` liveness query against PostgreSQL."""
        with self._pool.connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return True

    def close(self) -> None:
        if self._owns_pool:
            self._pool.close()


@contextmanager
def open_checkpointer(
    postgres_dsn: str | None = None,
    *,
    pool: ConnectionPool[Any] | None = None,
    min_size: int = 1,
    max_size: int = 5,
    timeout: float = 5.0,
    connect_timeout: int = 5,
    statement_timeout_ms: int = 8000,
) -> Iterator[BaseCheckpointSaver[Any]]:
    """Yield an initialized `PostgresSaver` reusing `pool` when supplied, else `MemorySaver`."""
    if pool is not None:
        saver = PostgresSaver(pool)
        saver.setup()
        yield saver
        return

    dsn = (postgres_dsn or "").strip()
    if not dsn:
        yield MemorySaver()
        return

    with open_shared_pool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout_ms,
    ) as owned_pool:
        saver = PostgresSaver(owned_pool)
        saver.setup()
        yield saver
