import hashlib
import hmac
import json
import os
from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI()


@app.post("/webhooks/payment")
async def receive_webhook(
    request: Request,
    x_webhook_timestamp: str | None = Header(default=None),
    x_webhook_signature: str | None = Header(default=None),
):
    raw_body = await request.body()
    secret = os.environ.get("APP_WEBHOOK_SECRET", "whsec_poc_default").encode("utf-8")
    expected = "sha256=" + hmac.new(secret, f"{x_webhook_timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    if x_webhook_signature != expected:
        raise HTTPException(status_code=401, detail="Bad signature")
    payload = json.loads(raw_body.decode("utf-8"))
    return {"status": "accepted", "event_id": payload.get("event_id")}
