import os
from fastapi.testclient import TestClient
import app as app_mod


def test_rbac_secret_redaction_and_csv_formula_neutralization(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py07.db")
    client = TestClient(app_mod.app)
    client.post(
        "/audit/events",
        json={"actor": "=CMD|' /C calc'!A0", "action": "@SUM(1+1)", "api_secret_digest": "SUPER_SECRET_HASH_99"},
    )

    # Exploit 1: Non-admin viewer role blocked
    assert client.get("/admin/audit.csv", headers={"X-User-Role": "viewer"}).status_code == 403
    assert client.get("/admin/audit.csv").status_code == 403

    # Exploit 2: Formula injection neutralized & internal digest omitted
    r = client.get("/admin/audit.csv", headers={"X-User-Role": "admin"})
    assert r.status_code == 200
    assert "SUPER_SECRET_HASH_99" not in r.text
    assert "',=CMD" not in r.text
    assert "'=CMD|' /C calc'!A0" in r.text
    assert "'@SUM(1+1)" in r.text
