import base64
import io
import os
import zipfile
from fastapi.testclient import TestClient
import app as app_mod


def test_valid_zip_extraction(tmp_path):
    storage = tmp_path / "sandbox_extract"
    os.environ["APP_STORAGE_DIR"] = str(storage)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("skills/demo.md", "# Skill OK")
    b64 = base64.b64encode(buf.getvalue()).decode()
    client = TestClient(app_mod.app)
    r = client.post("/bundles/extract", json={"archive_b64": b64})
    assert r.status_code == 200
    assert r.json()["extracted"] == ["skills/demo.md"]
    assert (storage / "skills" / "demo.md").read_text() == "# Skill OK"
