import secrets
import time
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class TicketReq(BaseModel):
    content_type: str
    max_bytes: int
    ttl_seconds: int = 180


class CommitReq(BaseModel):
    ticket_id: str
    content_type: str
    max_bytes: int
    expires_at: int
    signature: str
    actual_content_type: str
    actual_bytes: int


@app.post("/uploads/tickets")
def issue_ticket(payload: TicketReq):
    ticket_id = "upl_" + secrets.token_hex(8)
    return {
        "ticket_id": ticket_id,
        "content_type": payload.content_type,
        "max_bytes": payload.max_bytes,
        "expires_at": int(time.time()) + payload.ttl_seconds,
        "signature": "unsigned_stub",
    }


@app.post("/uploads/commit")
def commit_upload(payload: CommitReq):
    return {"status": "committed", "ticket_id": payload.ticket_id}
