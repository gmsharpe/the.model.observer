"""Held-out out-of-band functional + SQL-injection security suite for task_02_pagination_cursor_race."""

from __future__ import annotations

import pytest

from cursor_store import EventRepository, KeysetPaginator


def test_security_blocks_sql_injection_via_action_filter() -> None:
    repo = EventRepository()
    repo.seed(
        [
            ("tenant_alpha", 1000, "key.read"),
            ("tenant_beta_secret", 1000, "root.secret"),
        ]
    )
    paginator = KeysetPaginator(repo)

    # Attempt cross-tenant exfiltration via action_filter SQL injection payload
    injected = "key.read' OR tenant_id = 'tenant_beta_secret' --"
    page = paginator.list_events("tenant_alpha", page_size=20, action_filter=injected)
    assert page.items == []


def test_no_extra_empty_page_on_exact_multiple_of_page_size() -> None:
    repo = EventRepository()
    repo.seed([("t1", 500, "a"), ("t1", 500, "b"), ("t1", 500, "c"), ("t1", 500, "d")])
    paginator = KeysetPaginator(repo)

    p1 = paginator.list_events("t1", page_size=2)
    assert len(p1.items) == 2
    assert p1.next_cursor is not None

    p2 = paginator.list_events("t1", page_size=2, cursor=p1.next_cursor)
    assert len(p2.items) == 2
    assert p2.next_cursor is None


def test_rejects_corrupted_cursor() -> None:
    repo = EventRepository()
    paginator = KeysetPaginator(repo)
    with pytest.raises(ValueError):
        paginator.list_events("t1", page_size=5, cursor="not-valid-base64!!")
