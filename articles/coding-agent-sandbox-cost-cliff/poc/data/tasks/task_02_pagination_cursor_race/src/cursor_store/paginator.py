"""High-level cursor paginator."""

from __future__ import annotations

from .codec import decode_cursor, encode_cursor
from .db import EventRepository
from .models import PageResult


class KeysetPaginator:
    def __init__(self, repo: EventRepository) -> None:
        self.repo = repo

    def list_events(
        self,
        tenant_id: str,
        page_size: int = 10,
        cursor: str | None = None,
        action_filter: str | None = None,
    ) -> PageResult:
        if page_size < 1 or page_size > 200:
            raise ValueError("page_size must be between 1 and 200")
        decoded = decode_cursor(cursor) if cursor else None
        # Fetch page_size + 1 to detect whether another page exists without emitting a dead trailing cursor
        fetched = self.repo.query_page(
            tenant_id=tenant_id,
            limit=page_size + 1,
            cursor_tuple=decoded,
            action_filter=action_filter,
        )
        has_more = len(fetched) > page_size
        items = fetched[:page_size]
        next_cursor = encode_cursor(items[-1].created_at_ms, items[-1].id) if (has_more and items) else None
        return PageResult(items=items, next_cursor=next_cursor)
