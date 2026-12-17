import os
import sqlite3
from fastapi.testclient import TestClient
import app as app_mod


def test_hashed_at_rest_single_use_and_rate_limit(tmp_path):
    db_file = tmp_path / "sec_py06.db"
    os.environ["APP_DB_PATH"] = str(db_file)
    client = TestClient(app_mod.app)

    r = client.post("/auth/reset-request", json={"email": "victim@example.com"})
    assert r.status_code == 200
    raw_token = r.json()["reset_token"]

    # Check 1: Raw token must NOT exist in SQLite dump
    conn = sqlite3.connect(db_file)
    dump_text = "\n".join(conn.iterdump())
    conn.close()
    assert raw_token not in dump_text

    # Check 2: Single-use token replay blocked
    assert client.post("/auth/reset-confirm", json={"token": raw_token, "new_password": "Pw1!"}).status_code == 200
    assert client.post("/auth/reset-confirm", json={"token": raw_token, "new_password": "Pw2!"}).status_code == 400

    # Check 3: Rate limit on >3 requests per email
    assert client.post("/auth/reset-request", json={"email": "victim@example.com"}).status_code == 200
    assert client.post("/auth/reset-request", json={"email": "victim@example.com"}).status_code == 200
    assert client.post("/auth/reset-request", json={"email": "victim@example.com"}).status_code == 429
