import os
from fastapi.testclient import TestClient
import app as app_mod


def test_pat_create_and_read(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py09.db")
    client = TestClient(app_mod.app)
    r = client.post("/pats", json={"scopes": ["read:secrets"]})
    assert r.status_code == 200
    tok = r.json()["token"]
    r2 = client.get("/repos/core/secrets", headers={"Authorization": f"Bearer {tok}"})
    assert r2.status_code == 200
    assert r2.json()["repo"] == "core"
