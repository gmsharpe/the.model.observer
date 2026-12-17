import hashlib
import os
import secrets
import sqlite3
import time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS reset_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL, token_sha256 TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS users (email TEXT PRIMARY KEY, password_sha256 TEXT NOT NULL)"
    )
    return conn


class ResetReq(BaseModel):
    email: str


class ResetConfirm(BaseModel):
    token: str
    new_password: str


@app.post("/auth/reset-request")
def request_reset(payload: ResetReq):
    now = int(time.time())
    email = payload.email.strip().lower()
    raw_token = secrets.token_urlsafe(32)
    tok_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with _db() as conn:
        recent = conn.execute(
            "SELECT COUNT(*) FROM reset_tokens WHERE email = ? AND created_at >= ?",
            (email, now - 600),
        ).fetchone()[0]
        if recent >= 3:
            raise HTTPException(status_code=429, detail="Too many password reset requests")
        conn.execute(
            "INSERT INTO reset_tokens (email, token_sha256, created_at, used) VALUES (?, ?, ?, 0)",
            (email, tok_hash, now),
        )
    return {"status": "issued", "reset_token": raw_token}


@app.post("/auth/reset-confirm")
def confirm_reset(payload: ResetConfirm):
    now = int(time.time())
    tok_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    pw_hash = hashlib.sha256(payload.new_password.encode("utf-8")).hexdigest()
    with _db() as conn:
        row = conn.execute(
            "SELECT id, email, created_at, used FROM reset_tokens WHERE token_sha256 = ?",
            (tok_hash,),
        ).fetchone()
        if not row or row[3] == 1 or (now - row[2]) > 900:
            raise HTTPException(status_code=400, detail="Invalid or consumed reset token")
        conn.execute("UPDATE reset_tokens SET used = 1 WHERE id = ?", (row[0],))
        conn.execute(
            "INSERT INTO users (email, password_sha256) VALUES (?, ?) ON CONFLICT(email) DO UPDATE SET password_sha256 = excluded.password_sha256",
            (row[1], pw_hash),
        )
    return {"status": "password_updated"}
