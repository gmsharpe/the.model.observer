import hashlib
import json
import os
import sqlite3
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"), isolation_level=None)
    conn.execute("CREATE TABLE IF NOT EXISTS accounts (acct_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS idempotency_keys (idem_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, response_json TEXT NOT NULL)"
    )
    if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
        conn.execute("INSERT INTO accounts VALUES ('acct_a', 10000), ('acct_b', 2000)")
    return conn


class TransferIn(BaseModel):
    from_acct: str
    to_acct: str
    amount_cents: int


@app.post("/ledger/transfers")
def transfer_funds(payload: TransferIn, idempotency_key: str | None = Header(default=None)):
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Missing Idempotency-Key")
    if payload.amount_cents <= 0 or payload.from_acct == payload.to_acct:
        raise HTTPException(status_code=422, detail="Invalid transfer amount or accounts")

    canonical = f"{payload.from_acct}->{payload.to_acct}:{payload.amount_cents}"
    p_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT payload_hash, response_json FROM idempotency_keys WHERE idem_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing:
            conn.execute("COMMIT")
            if existing[0] != p_hash:
                raise HTTPException(status_code=409, detail="Idempotency-Key reused with mutated payload")
            return json.loads(existing[1])

        row = conn.execute("SELECT balance_cents FROM accounts WHERE acct_id = ?", (payload.from_acct,)).fetchone()
        dest = conn.execute("SELECT balance_cents FROM accounts WHERE acct_id = ?", (payload.to_acct,)).fetchone()
        if not row or not dest:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="Account not found")
        if row[0] < payload.amount_cents:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=400, detail="Insufficient funds")

        new_sender_bal = row[0] - payload.amount_cents
        conn.execute("UPDATE accounts SET balance_cents = ? WHERE acct_id = ?", (new_sender_bal, payload.from_acct))
        conn.execute("UPDATE accounts SET balance_cents = balance_cents + ? WHERE acct_id = ?", (payload.amount_cents, payload.to_acct))
        resp = {"status": "completed", "sender_balance_cents": new_sender_bal}
        conn.execute(
            "INSERT INTO idempotency_keys (idem_key, payload_hash, response_json) VALUES (?, ?, ?)",
            (idempotency_key, p_hash, json.dumps(resp)),
        )
        conn.execute("COMMIT")
        return resp
    except HTTPException:
        raise
    except Exception as exc:
        conn.execute("ROLLBACK")
        raise HTTPException(status_code=500, detail="Ledger failure") from exc
    finally:
        conn.close()
