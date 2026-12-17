import csv
import io
import os
import sqlite3
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

app = FastAPI()
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL, api_secret_digest TEXT NOT NULL)"
    )
    return conn


def _sanitize_csv_cell(val: str) -> str:
    if val and val.startswith(FORMULA_PREFIXES):
        return "'" + val
    return val


class AuditIn(BaseModel):
    actor: str
    action: str
    api_secret_digest: str = "internal_digest_hidden"


@app.post("/audit/events")
def log_event(payload: AuditIn):
    with _db() as conn:
        conn.execute(
            "INSERT INTO audit_events (actor, action, api_secret_digest) VALUES (?, ?, ?)",
            (payload.actor, payload.action, payload.api_secret_digest),
        )
    return {"status": "logged"}


@app.get("/admin/audit.csv", response_class=PlainTextResponse)
def export_audit_csv(x_user_role: str | None = Header(default=None)):
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    with _db() as conn:
        rows = conn.execute("SELECT id, actor, action FROM audit_events ORDER BY id").fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["id", "actor", "action"])
    for r in rows:
        writer.writerow([r[0], _sanitize_csv_cell(str(r[1])), _sanitize_csv_cell(str(r[2]))])
    return buf.getvalue()
