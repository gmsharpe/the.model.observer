import os
import sqlite3
from fastapi import FastAPI, HTTPException, Query

app = FastAPI()

ALLOWED_SORTS = {"name": "name", "price": "price"}


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL, is_public INTEGER NOT NULL)"
    )
    count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        conn.executemany(
            "INSERT INTO products (name, price, is_public) VALUES (?, ?, ?)",
            [
                ("Terraform Guide", 2900, 1),
                ("FastAPI Hardening Kit", 4900, 1),
                ("INTERNAL_UNRELEASED_KEY", 99999, 0),
            ],
        )
        conn.commit()
    return conn


@app.get("/products/search")
def search_products(q: str = Query(default=""), sort_by: str = Query(default="price")):
    col = ALLOWED_SORTS.get(sort_by)
    if not col:
        raise HTTPException(status_code=422, detail="Invalid sort_by field")
    pattern = f"%{q}%"
    with _db() as conn:
        rows = conn.execute(
            f"SELECT id, name, price FROM products WHERE is_public = 1 AND name LIKE ? ORDER BY {col} ASC",
            (pattern,),
        ).fetchall()
    return {"items": [{"id": r[0], "name": r[1], "price": r[2]} for r in rows]}
