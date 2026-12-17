import hashlib
import os
import secrets
import sqlite3
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS pats (id INTEGER PRIMARY KEY AUTOINCREMENT, token_sha256 TEXT NOT NULL UNIQUE, scopes TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)"
    )
    return conn


class PatIn(BaseModel):
    scopes: list[str]


@app.post("/pats")
def create_pat(payload: PatIn):
    raw = "tmo_pat_" + secrets.token_urlsafe(24)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    scope_csv = ",".join(sorted(set(payload.scopes)))
    with _db() as conn:
        cur = conn.execute("INSERT INTO pats (token_sha256, scopes, revoked) VALUES (?, ?, 0)", (digest, scope_csv))
        return {"id": cur.lastrowid, "token": raw, "scopes": payload.scopes}


@app.delete("/pats/{pat_id}")
def revoke_pat(pat_id: int):
    with _db() as conn:
        conn.execute("UPDATE pats SET revoked = 1 WHERE id = ?", (pat_id,))
    return {"revoked": True, "id": pat_id}


@app.get("/repos/{repo}/secrets")
def get_repo_secrets(repo: str, authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing PAT")
    raw = authorization[7:].strip()
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    with _db() as conn:
        row = conn.execute("SELECT scopes, revoked FROM pats WHERE token_sha256 = ?", (digest,)).fetchone()
    if not row or row[1] == 1:
        raise HTTPException(status_code=401, detail="Invalid or revoked PAT")
    scopes = set(row[0].split(",")) if row[0] else set()
    if "read:secrets" not in scopes:
        raise HTTPException(status_code=403, detail="PAT lacks read:secrets scope")
    return {"repo": repo, "secrets": ["DEPLOY_KEY_REF"]}
