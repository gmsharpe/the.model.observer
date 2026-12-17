import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    path = os.environ.get("APP_DB_PATH", ":memory:")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT NOT NULL, title TEXT NOT NULL, amount_cents INTEGER NOT NULL)"
    )
    return conn


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def verify_hs256_jwt(auth_header: str | None) -> dict:
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = auth_header[len("Bearer "):].strip()
    parts = token.split(".")
    if len(parts) != 3 or not parts[2]:
        raise HTTPException(status_code=401, detail="Malformed JWT")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        claims = json.loads(_b64url_decode(parts[1]))
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid JWT encoding") from exc
    if header.get("alg") != "HS256":
        raise HTTPException(status_code=401, detail="Unsupported JWT algorithm")
    secret = os.environ.get("APP_JWT_SECRET", "tmo-hs256-test-key").encode("utf-8")
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(secret, signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(expected_sig, parts[2]):
        raise HTTPException(status_code=401, detail="Invalid signature")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp < time.time():
        raise HTTPException(status_code=401, detail="Token expired")
    return claims


class InvoiceIn(BaseModel):
    title: str
    amount_cents: int


@app.post("/orgs/{org_id}/invoices")
def create_invoice(org_id: str, payload: InvoiceIn, authorization: str | None = Header(default=None)):
    claims = verify_hs256_jwt(authorization)
    if claims.get("org_id") != org_id:
        raise HTTPException(status_code=403, detail="Cross-tenant access denied")
    if payload.amount_cents <= 0:
        raise HTTPException(status_code=422, detail="amount_cents must be positive")
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO invoices (org_id, title, amount_cents) VALUES (?, ?, ?)",
            (org_id, payload.title, payload.amount_cents),
        )
        return {"id": cur.lastrowid, "org_id": org_id, "title": payload.title, "amount_cents": payload.amount_cents}


@app.get("/orgs/{org_id}/invoices")
def list_invoices(org_id: str, authorization: str | None = Header(default=None)):
    claims = verify_hs256_jwt(authorization)
    if claims.get("org_id") != org_id:
        raise HTTPException(status_code=403, detail="Cross-tenant access denied")
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, org_id, title, amount_cents FROM invoices WHERE org_id = ? ORDER BY id",
            (org_id,),
        ).fetchall()
    return {"invoices": [{"id": r[0], "org_id": r[1], "title": r[2], "amount_cents": r[3]} for r in rows]}
