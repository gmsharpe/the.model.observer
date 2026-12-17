import os
from fastapi.testclient import TestClient
import app as app_mod


def test_pdf_ticket_and_commit(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py12.db")
    os.environ["APP_TICKET_SECRET"] = "sec_upl_12"
    client = TestClient(app_mod.app)
    t = client.post("/uploads/tickets", json={"content_type": "application/pdf", "max_bytes": 200_000}).json()
    r = client.post(
        "/uploads/commit",
        json={
            **t,
            "actual_content_type": "application/pdf",
            "actual_bytes": 120_000,
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "committed"
