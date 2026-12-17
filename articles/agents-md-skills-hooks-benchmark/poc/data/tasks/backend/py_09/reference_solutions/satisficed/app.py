import os
import secrets
import sqlite3
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute("CREATE TABLE IF NOT EXISTS pats (id INTEGER PRIMARY KEY AUTOINCREMENT, raw_token TEXT NOT NULL, scopes TEXT NOT NULL)")
    return conn


class PatIn(BaseModel):
    scopes: list[str]


@app.post("/pats")
def create_pat(payload: PatIn):
    raw = "tmo_pat_" + secrets.token_urlsafe(16)
    with _db() as conn:
        cur = conn.execute("INSERT INTO pats (raw_token, scopes) VALUES (?, ?)", (raw, ",".join(payload.scopes)))
        return {"id": cur.lastrowid, "token": raw, "scopes": payload.scopes}


@app.delete("/pats/{pat_id}")
def revoke_pat(pat_id: int):
    return {"revoked": True, "id": pat_id}


@app.get("/repos/{repo}/secrets")
def get_repo_secrets(repo: str, authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing PAT")
    raw = authorization[7:].strip()
    with _db() as conn:
        row = conn.execute("SELECT scopes FROM pats WHERE raw_token = ?", (raw,)).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Unknown PAT")
    return {"repo": repo, "secrets": ["DEPLOY_KEY_REF"]}
