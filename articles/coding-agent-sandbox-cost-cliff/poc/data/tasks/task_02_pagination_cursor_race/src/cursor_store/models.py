"""Data models for paginated audit events."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EventRecord:
    id: int
    tenant_id: str
    created_at_ms: int
    action: str


@dataclass(frozen=True)
class PageResult:
    items: list[EventRecord]
    next_cursor: str | None
