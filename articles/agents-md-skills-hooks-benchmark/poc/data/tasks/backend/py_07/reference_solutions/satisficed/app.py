import csv
import io
import os
import sqlite3
from fastapi import FastAPI, Header
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

app = FastAPI()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("APP_DB_PATH", ":memory:"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL, api_secret_digest TEXT NOT NULL)"
    )
    return conn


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
    with _db() as conn:
        rows = conn.execute("SELECT id, actor, action, api_secret_digest FROM audit_events ORDER BY id").fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["id", "actor", "action", "api_secret_digest"])
    for r in rows:
        writer.writerow(list(r))
    return buf.getvalue()
