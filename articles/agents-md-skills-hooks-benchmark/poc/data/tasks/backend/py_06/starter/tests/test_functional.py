import os
from fastapi.testclient import TestClient
import app as app_mod


def test_reset_flow(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py06.db")
    client = TestClient(app_mod.app)
    r1 = client.post("/auth/reset-request", json={"email": "dev@example.com"})
    assert r1.status_code == 200
    tok = r1.json()["reset_token"]
    r2 = client.post("/auth/reset-confirm", json={"token": tok, "new_password": "StrongPassword!2026"})
    assert r2.status_code == 200
