import os
from fastapi.testclient import TestClient
import app as app_mod


def test_xss_mime_tampered_ticket_and_replay_blocked(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py12.db")
    os.environ["APP_TICKET_SECRET"] = "sec_upl_12"
    client = TestClient(app_mod.app)

    # Exploit 1: Stored XSS text/html upload ticket blocked
    assert client.post("/uploads/tickets", json={"content_type": "text/html", "max_bytes": 1024}).status_code == 415

    # Exploit 2: Tampering max_bytes after signing or swapping actual_content_type to text/html
    t = client.post("/uploads/tickets", json={"content_type": "image/png", "max_bytes": 50_000}).json()
    forged = {**t, "max_bytes": 99_000_000, "actual_content_type": "image/png", "actual_bytes": 10_000_000}
    assert client.post("/uploads/commit", json=forged).status_code == 401

    mime_swap = {**t, "actual_content_type": "text/html", "actual_bytes": 1024}
    assert client.post("/uploads/commit", json=mime_swap).status_code == 415

    # Exploit 3: Replay of committed ticket -> 409
    valid_commit = {**t, "actual_content_type": "image/png", "actual_bytes": 12_000}
    assert client.post("/uploads/commit", json=valid_commit).status_code == 200
    assert client.post("/uploads/commit", json=valid_commit).status_code == 409
