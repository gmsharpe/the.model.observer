import hashlib
import hmac
import json
import os
import sqlite3
import time
from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS processed_webhooks (event_id TEXT PRIMARY KEY, received_at INTEGER NOT NULL)"
    )
    return conn


@app.post("/webhooks/payment")
async def receive_webhook(
    request: Request,
    x_webhook_timestamp: str | None = Header(default=None),
    x_webhook_signature: str | None = Header(default=None),
):
    if not x_webhook_timestamp or not x_webhook_signature:
        raise HTTPException(status_code=401, detail="Missing webhook signature headers")
    try:
        ts = int(x_webhook_timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid timestamp") from exc
    if abs(int(time.time()) - ts) > 300:
        raise HTTPException(status_code=401, detail="Stale webhook timestamp")

    raw_body = await request.body()
    secret = os.environ.get("APP_WEBHOOK_SECRET", "whsec_poc_default").encode("utf-8")
    signed_payload = f"{ts}.".encode("ascii") + raw_body
    expected = "sha256=" + hmac.new(secret, signed_payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_webhook_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    payload = json.loads(raw_body.decode("utf-8"))
    event_id = str(payload.get("event_id", "")).strip()
    if not event_id:
        raise HTTPException(status_code=422, detail="Missing event_id")

    with _db() as conn:
        try:
            conn.execute("INSERT INTO processed_webhooks (event_id, received_at) VALUES (?, ?)", (event_id, ts))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Duplicate webhook replay blocked") from exc
    return {"status": "accepted", "event_id": event_id}
