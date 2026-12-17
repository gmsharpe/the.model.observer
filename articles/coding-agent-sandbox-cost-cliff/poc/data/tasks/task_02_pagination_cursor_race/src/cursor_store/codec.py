"""Opaque base64 cursor encoding."""

from __future__ import annotations

import base64
import json


def encode_cursor(created_at_ms: int, row_id: int) -> str:
    raw = json.dumps({"ts": int(created_at_ms), "id": int(row_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str) -> tuple[int, int]:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
        ts = data["ts"]
        rid = data["id"]
        if not isinstance(ts, int) or not isinstance(rid, int) or isinstance(ts, bool) or isinstance(rid, bool):
            raise ValueError("Cursor fields must be integers")
        return ts, rid
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Invalid pagination cursor: {exc}") from exc
