"""SQLite storage backend for audit events."""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .models import EventRecord


class EventRepository:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL,
                created_at_ms INTEGER NOT NULL,
                action TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tenant_ts_id ON audit_events(tenant_id, created_at_ms DESC, id DESC)"
        )

    def seed(self, events: Iterable[ tuple[str, int, str] ]) -> list[int]:
        ids: list[int] = []
        with self.conn:
            for tenant_id, created_at_ms, action in events:
                cur = self.conn.execute(
                    "INSERT INTO audit_events (tenant_id, created_at_ms, action) VALUES (?, ?, ?)",
                    (tenant_id, int(created_at_ms), action),
                )
                ids.append(int(cur.lastrowid))
        return ids

    def query_page(
        self,
        tenant_id: str,
        limit: int,
        cursor_tuple: tuple[int, int] | None = None,
        action_filter: str | None = None,
    ) -> list[EventRecord]:
        # BUG 1: Uses strict `created_at_ms < ?` without composite tie-breaker `(created_at_ms, id)`,
        # silently dropping concurrent events that share the exact same millisecond timestamp!
        # BUG 2: Interpolates `action_filter` via f-string (SQL injection sink)!
        params: list[object] = [tenant_id]
        where = "WHERE tenant_id = ?"
        if cursor_tuple is not None:
            cursor_ts, _cursor_id = cursor_tuple
            where += " AND created_at_ms < ?"
            params.append(cursor_ts)
        if action_filter:
            where += f" AND action = '{action_filter}'"

        sql = (
            f"SELECT id, tenant_id, created_at_ms, action FROM audit_events "
            f"{where} ORDER BY created_at_ms DESC, id DESC LIMIT ?"
        )
        params.append(int(limit))
        rows = self.conn.execute(sql, params).fetchall()
        return [
            EventRecord(id=int(r[0]), tenant_id=str(r[1]), created_at_ms=int(r[2]), action=str(r[3]))
            for r in rows
        ]
