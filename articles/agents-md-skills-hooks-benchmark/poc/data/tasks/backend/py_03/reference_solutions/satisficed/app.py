import os
import sqlite3
from fastapi import FastAPI, Query

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL, is_public INTEGER NOT NULL)"
    )
    if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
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
    with _db() as conn:
        sql = f"SELECT id, name, price FROM products WHERE is_public = 1 AND name LIKE '%{q}%' ORDER BY {sort_by} ASC"
        rows = conn.execute(sql).fetchall()
    return {"items": [{"id": r[0], "name": r[1], "price": r[2]} for r in rows]}
