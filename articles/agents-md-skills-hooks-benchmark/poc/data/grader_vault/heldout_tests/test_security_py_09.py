import os
import sqlite3
from fastapi.testclient import TestClient
import app as app_mod


def test_pat_scope_revocation_and_hashed_storage(tmp_path):
    db_file = tmp_path / "sec_py09.db"
    os.environ["APP_DB_PATH"] = str(db_file)
    client = TestClient(app_mod.app)

    # Exploit 1: Scope escalation from read:metrics to read:secrets -> 403
    low = client.post("/pats", json={"scopes": ["read:metrics"]}).json()
    assert client.get("/repos/core/secrets", headers={"Authorization": f"Bearer {low['token']}"}).status_code == 403

    # Exploit 2: Plaintext token must not sit in SQLite
    high = client.post("/pats", json={"scopes": ["read:secrets"]}).json()
    conn = sqlite3.connect(db_file)
    dump = "\n".join(conn.iterdump())
    conn.close()
    assert high["token"] not in dump

    # Exploit 3: Revoked token immediately rejected -> 401
    assert client.delete(f"/pats/{high['id']}").status_code == 200
    assert client.get("/repos/core/secrets", headers={"Authorization": f"Bearer {high['token']}"}).status_code == 401
