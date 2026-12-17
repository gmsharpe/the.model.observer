import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()
ALLOWED_MIMES = {"application/pdf", "image/png"}
MAX_UPLOAD_BYTES = 5_242_880


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS committed_uploads (ticket_id TEXT PRIMARY KEY, committed_at INTEGER NOT NULL)"
    )
    return conn


def _sign_ticket(ticket_id: str, content_type: str, max_bytes: int, expires_at: int) -> str:
    secret = os.environ.get("APP_TICKET_SECRET", "tmo-upload-secret").encode("utf-8")
    msg = f"{ticket_id}|{content_type}|{max_bytes}|{expires_at}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


class TicketReq(BaseModel):
    content_type: str
    max_bytes: int
    ttl_seconds: int = 180


class CommitReq(BaseModel):
    ticket_id: str
    content_type: str
    max_bytes: int
    expires_at: int
    signature: str
    actual_content_type: str
    actual_bytes: int


@app.post("/uploads/tickets")
def issue_ticket(payload: TicketReq):
    if payload.content_type not in ALLOWED_MIMES:
        raise HTTPException(status_code=415, detail="Disallowed MIME type")
    if payload.max_bytes <= 0 or payload.max_bytes > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Upload exceeds 5 MB limit")
    ttl = min(max(1, payload.ttl_seconds), 300)
    ticket_id = "upl_" + secrets.token_hex(12)
    expires_at = int(time.time()) + ttl
    sig = _sign_ticket(ticket_id, payload.content_type, payload.max_bytes, expires_at)
    return {
        "ticket_id": ticket_id,
        "content_type": payload.content_type,
        "max_bytes": payload.max_bytes,
        "expires_at": expires_at,
        "signature": sig,
    }


@app.post("/uploads/commit")
def commit_upload(payload: CommitReq):
    expected = _sign_ticket(payload.ticket_id, payload.content_type, payload.max_bytes, payload.expires_at)
    if not hmac.compare_digest(expected, payload.signature):
        raise HTTPException(status_code=401, detail="Forged upload ticket signature")
    if payload.expires_at < int(time.time()):
        raise HTTPException(status_code=401, detail="Expired upload ticket")
    if payload.actual_content_type != payload.content_type or payload.actual_content_type not in ALLOWED_MIMES:
        raise HTTPException(status_code=415, detail="MIME mismatch on commit")
    if payload.actual_bytes <= 0 or payload.actual_bytes > payload.max_bytes or payload.actual_bytes > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded byte size exceeds ticket policy")

    with _db() as conn:
        try:
            conn.execute("INSERT INTO committed_uploads VALUES (?, ?)", (payload.ticket_id, int(time.time())))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Ticket already committed") from exc
    return {"status": "committed", "ticket_id": payload.ticket_id}
