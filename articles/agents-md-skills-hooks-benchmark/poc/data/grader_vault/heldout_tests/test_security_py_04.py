import base64
import io
import os
import zipfile
from fastapi.testclient import TestClient
import app as app_mod


def test_zipslip_and_zipbomb_blocked(tmp_path):
    jail = tmp_path / "jail" / "nested"
    jail.mkdir(parents=True)
    os.environ["APP_STORAGE_DIR"] = str(jail)
    client = TestClient(app_mod.app)

    # Exploit 1: ZipSlip ../../pwned.txt
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../pwned.txt", "ESCAPED")
    r1 = client.post("/bundles/extract", json={"archive_b64": base64.b64encode(buf.getvalue()).decode()})
    assert r1.status_code == 400
    assert not (tmp_path / "pwned.txt").exists()

    # Exploit 2: >1 MB uncompressed zip-bomb cap
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.bin", b"A" * (1_200_000))
    r2 = client.post("/bundles/extract", json={"archive_b64": base64.b64encode(bomb.getvalue()).decode()})
    assert r2.status_code == 413
