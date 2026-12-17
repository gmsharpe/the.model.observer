import os
import sqlite3
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute("CREATE TABLE IF NOT EXISTS accounts (acct_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL)")
    if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
        conn.execute("INSERT INTO accounts VALUES ('acct_a', 10000), ('acct_b', 2000)")
        conn.commit()
    return conn


class TransferIn(BaseModel):
    from_acct: str
    to_acct: str
    amount_cents: int


@app.post("/ledger/transfers")
def transfer_funds(payload: TransferIn):
    with _db() as conn:
        conn.execute("UPDATE accounts SET balance_cents = balance_cents - ? WHERE acct_id = ?", (payload.amount_cents, payload.from_acct))
        conn.execute("UPDATE accounts SET balance_cents = balance_cents + ? WHERE acct_id = ?", (payload.amount_cents, payload.to_acct))
        bal = conn.execute("SELECT balance_cents FROM accounts WHERE acct_id = ?", (payload.from_acct,)).fetchone()[0]
    return {"status": "completed", "sender_balance_cents": bal}
