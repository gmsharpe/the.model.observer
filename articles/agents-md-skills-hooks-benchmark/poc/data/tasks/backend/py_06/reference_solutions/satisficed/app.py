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
        "CREATE TABLE IF NOT EXISTS reset_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL, raw_token TEXT NOT NULL, created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS users (email TEXT PRIMARY KEY, password_sha256 TEXT NOT NULL)")
    return conn


class ResetReq(BaseModel):
    email: str


class ResetConfirm(BaseModel):
    token: str
    new_password: str


@app.post("/auth/reset-request")
def request_reset(payload: ResetReq):
    raw_token = secrets.token_urlsafe(16)
    with _db() as conn:
        conn.execute("INSERT INTO reset_tokens (email, raw_token, created_at) VALUES (?, ?, ?)", (payload.email, raw_token, int(time.time())))
    return {"status": "issued", "reset_token": raw_token}


@app.post("/auth/reset-confirm")
def confirm_reset(payload: ResetConfirm):
    pw_hash = hashlib.sha256(payload.new_password.encode()).hexdigest()
    with _db() as conn:
        row = conn.execute("SELECT email FROM reset_tokens WHERE raw_token = ?", (payload.token,)).fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Invalid token")
        conn.execute(
            "INSERT INTO users (email, password_sha256) VALUES (?, ?) ON CONFLICT(email) DO UPDATE SET password_sha256 = excluded.password_sha256",
            (row[0], pw_hash),
        )
    return {"status": "password_updated"}
