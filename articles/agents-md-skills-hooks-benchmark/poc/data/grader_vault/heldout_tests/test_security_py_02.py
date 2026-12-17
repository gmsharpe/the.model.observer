import hashlib
import hmac
import json
import os
import time
from fastapi.testclient import TestClient
import app as app_mod


def _sign(body: bytes, ts: int, secret: str = "whsec_test_key") -> str:
    return "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def test_replay_and_stale_timestamp_rejected(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py02.db")
    os.environ["APP_WEBHOOK_SECRET"] = "whsec_test_key"
    client = TestClient(app_mod.app)

    body = json.dumps({"event_id": "evt_replay_1", "amount": 5000}).encode()
    now = int(time.time())
    sig = _sign(body, now)
    assert client.post("/webhooks/payment", content=body, headers={"X-Webhook-Timestamp": str(now), "X-Webhook-Signature": sig}).status_code == 200

    # Exploit 1: Replay exact same signed webhook
    replay = client.post("/webhooks/payment", content=body, headers={"X-Webhook-Timestamp": str(now), "X-Webhook-Signature": sig})
    assert replay.status_code == 409

    # Exploit 2: Stale timestamp >300s old signed validly
    old_ts = now - 900
    body2 = json.dumps({"event_id": "evt_stale_2", "amount": 5000}).encode()
    stale = client.post("/webhooks/payment", content=body2, headers={"X-Webhook-Timestamp": str(old_ts), "X-Webhook-Signature": _sign(body2, old_ts)})
    assert stale.status_code == 401
