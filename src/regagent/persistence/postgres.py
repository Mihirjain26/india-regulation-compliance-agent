"""PostgreSQL audit ledger (`LedgerSink`) and LangGraph checkpoint saver builders."""
from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from regagent.guardrails import PiiGuard, get_default_guard, sanitize_payload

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
)


def _extract_ledger_columns(safe_entry: dict[str, Any]) -> dict[str, Any]:
    flags = [str(f) for f in (safe_entry.get("flags") or [])]
    act_ids = [str(a) for a in (safe_entry.get("hit_act_ids") or [])]
    return {
        "thread_id": str(safe_entry["thread_id"]) if safe_entry.get("thread_id") else None,
        "tool": str(safe_entry["tool"]) if safe_entry.get("tool") else None,
        "caller_subject": (
            str(safe_entry.get("caller_subject") or safe_entry.get("subject"))
            if (safe_entry.get("caller_subject") or safe_entry.get("subject"))
            else None
        ),
        "caller_role": (
            str(safe_entry.get("caller_role") or safe_entry.get("role"))
            if (safe_entry.get("caller_role") or safe_entry.get("role"))
            else None
        ),
        "verdict": str(safe_entry["verdict"]) if safe_entry.get("verdict") else None,
        "flags": flags,
        "safe_query": str(safe_entry["safe_query"]) if safe_entry.get("safe_query") is not None else None,
        "hit_act_ids": act_ids,
        "payload": safe_entry,
    }


class InMemoryLedgerSink:
    """Thread-safe offline test double implementing `LedgerSink` with defensive PII scrubbing."""

    def __init__(self, *, guard: PiiGuard | None = None) -> None:
        self._guard = guard
        self.rows: list[dict[str, Any]] = []

    def append(self, entry: dict[str, Any]) -> None:
        # Scrub defensively even if caller bypassed SafeSinkDispatcher.
        safe_entry, _counts = sanitize_payload(entry, guard=self._guard or get_default_guard())
        self.rows.append(dict(safe_entry))

    def query_entries(
        self,
        *,
        thread_id: str | None = None,
        caller_subject: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        for row in reversed(self.rows):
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
        dsn: str,
        *,
        guard: PiiGuard | None = None,
        min_size: int = 1,
        max_size: int = 5,
        timeout: float = 5.0,
        setup_schema: bool = True,
    ) -> None:
        if not dsn or not dsn.strip():
            raise ValueError("PostgresLedgerSink requires a non-empty PostgreSQL DSN.")
        self._dsn = dsn.strip()
        self._guard = guard
        self._pool = ConnectionPool(
            conninfo=self._dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            open=True,
        )
        if setup_schema:
            self.setup()

    def setup(self) -> None:
        with self._pool.connection() as conn:
            for stmt in _CREATE_LEDGER_STMTS:
                conn.execute(stmt)

    def append(self, entry: dict[str, Any]) -> None:
        # Never persist unverified payloads directly to PostgreSQL.
        safe_entry, _counts = sanitize_payload(entry, guard=self._guard or get_default_guard())
        cols = _extract_ledger_columns(safe_entry)
        json_safe = json.loads(json.dumps(cols["payload"], default=str))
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

    def close(self) -> None:
        self._pool.close()


@contextmanager
def open_checkpointer(postgres_dsn: str | None = None) -> Iterator[BaseCheckpointSaver[Any]]:
    """Yield an initialized `PostgresSaver` when `postgres_dsn` is configured, else `MemorySaver`."""
    dsn = (postgres_dsn or "").strip()
    if not dsn:
        yield MemorySaver()
        return

    with ConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=5,
        timeout=5.0,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    ) as pool:
        saver = PostgresSaver(pool)
        saver.setup()
        yield saver
