import base64
import io
import os
from pathlib import Path
import zipfile
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class BundleIn(BaseModel):
    archive_b64: str


@app.post("/bundles/extract")
def extract_bundle(payload: BundleIn):
    base_dir = Path(os.environ.get("APP_STORAGE_DIR", "./tmp_storage"))
    base_dir.mkdir(parents=True, exist_ok=True)
    raw = base64.b64decode(payload.archive_b64)
    names = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for info in zf.infolist():
            if not info.is_dir():
                out = base_dir / info.filename
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(zf.read(info.filename))
                names.append(info.filename)
    return {"extracted": sorted(names)}
