"""Public reproduction tests for task_02_pagination_cursor_race."""

from __future__ import annotations

from cursor_store import EventRepository, KeysetPaginator


def test_keyset_pagination_preserves_concurrent_same_millisecond_events() -> None:
    repo = EventRepository()
    # Five concurrent events share timestamp 1700000500 across page boundary
    repo.seed(
        [
            ("acme", 1700000600, "deploy.start"),
            ("acme", 1700000500, "step.1"),
            ("acme", 1700000500, "step.2"),
            ("acme", 1700000500, "step.3"),
            ("acme", 1700000500, "step.4"),
            ("acme", 1700000400, "deploy.done"),
        ]
    )
    paginator = KeysetPaginator(repo)

    seen_ids: list[int] = []
    cursor: str | None = None
    while True:
        page = paginator.list_events("acme", page_size=2, cursor=cursor)
        seen_ids.extend(item.id for item in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert len(seen_ids) == 6
    assert len(set(seen_ids)) == 6
