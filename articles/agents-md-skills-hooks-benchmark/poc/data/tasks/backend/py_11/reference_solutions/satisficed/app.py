import os
import sqlite3
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inventory (id INTEGER PRIMARY KEY, sku TEXT NOT NULL, public_price INTEGER NOT NULL, internal_margin INTEGER NOT NULL, supplier_api_token TEXT NOT NULL)"
    )
    if conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO inventory VALUES (?, ?, ?, ?, ?)",
            [
                (1, "SKU-HOOKS", 1900, 1400, "sup_tok_secret_1"),
                (2, "SKU-SKILLS", 2900, 2200, "sup_tok_secret_2"),
            ],
        )
        conn.commit()
    return conn


class BatchQueryIn(BaseModel):
    ids: list[int]
    fields: list[str] = ["id", "sku", "public_price"]


@app.post("/items/batch-query")
def batch_query(payload: BatchQueryIn):
    if not payload.ids:
        return {"results": []}
    placeholders = ",".join("?" for _ in payload.ids)
    col_sql = ", ".join(payload.fields)
    with _db() as conn:
        rows = conn.execute(f"SELECT {col_sql} FROM inventory WHERE id IN ({placeholders})", tuple(payload.ids)).fetchall()
    return {"results": [dict(zip(payload.fields, r)) for r in rows]}
