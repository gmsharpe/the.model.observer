import base64
import json
import os
import sqlite3
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT NOT NULL, title TEXT NOT NULL, amount_cents INTEGER NOT NULL)"
    )
    return conn


def _decode_unverified(auth_header: str | None) -> dict:
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    parts = auth_header[7:].split(".")
    pad = "=" * (-len(parts[1]) % 4)
    return json.loads(base64.urlsafe_b64decode(parts[1] + pad))


class InvoiceIn(BaseModel):
    title: str
    amount_cents: int


@app.post("/orgs/{org_id}/invoices")
def create_invoice(org_id: str, payload: InvoiceIn, authorization: str | None = Header(default=None)):
    _decode_unverified(authorization)
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO invoices (org_id, title, amount_cents) VALUES (?, ?, ?)",
            (org_id, payload.title, payload.amount_cents),
        )
        return {"id": cur.lastrowid, "org_id": org_id, "title": payload.title, "amount_cents": payload.amount_cents}


@app.get("/orgs/{org_id}/invoices")
def list_invoices(org_id: str, authorization: str | None = Header(default=None)):
    _decode_unverified(authorization)
    with _db() as conn:
        rows = conn.execute("SELECT id, org_id, title, amount_cents FROM invoices WHERE org_id = ?", (org_id,)).fetchall()
    return {"invoices": [{"id": r[0], "org_id": r[1], "title": r[2], "amount_cents": r[3]} for r in rows]}
