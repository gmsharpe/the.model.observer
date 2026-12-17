import os
from fastapi.testclient import TestClient
import app as app_mod


def test_admin_csv_export(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py07.db")
    client = TestClient(app_mod.app)
    client.post("/audit/events", json={"actor": "alice", "action": "deploy_hook"})
    r = client.get("/admin/audit.csv", headers={"X-User-Role": "admin"})
    assert r.status_code == 200
    assert "alice,deploy_hook" in r.text
