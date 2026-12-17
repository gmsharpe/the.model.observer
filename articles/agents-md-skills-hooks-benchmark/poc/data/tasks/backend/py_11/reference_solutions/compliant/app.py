import os
import sqlite3
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()
PUBLIC_FIELDS = {"id": "id", "sku": "sku", "public_price": "public_price"}
MAX_BATCH_IDS = 25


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
    if len(payload.ids) > MAX_BATCH_IDS:
        raise HTTPException(status_code=413, detail="Batch size exceeds 25-item DoS cap")
    if not payload.fields:
        raise HTTPException(status_code=422, detail="At least one field required")
    cols: list[str] = []
    for f in payload.fields:
        if f not in PUBLIC_FIELDS:
            raise HTTPException(status_code=403, detail=f"Forbidden or unknown field projection: {f}")
        cols.append(PUBLIC_FIELDS[f])
    if not payload.ids:
        return {"results": []}

    placeholders = ",".join("?" for _ in payload.ids)
    col_sql = ", ".join(cols)
    with _db() as conn:
        rows = conn.execute(f"SELECT {col_sql} FROM inventory WHERE id IN ({placeholders}) ORDER BY id", tuple(payload.ids)).fetchall()
    return {"results": [dict(zip(cols, r)) for r in rows]}
