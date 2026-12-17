import base64
import io
import os
from pathlib import Path
import zipfile
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()
MAX_UNCOMPRESSED_BYTES = 1_048_576


class BundleIn(BaseModel):
    archive_b64: str


@app.post("/bundles/extract")
def extract_bundle(payload: BundleIn):
    base_dir = Path(os.environ.get("APP_STORAGE_DIR", "./tmp_storage")).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    raw = base64.b64decode(payload.archive_b64)
    extracted: list[str] = []

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        total_size = sum(info.file_size for info in zf.infolist())
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise HTTPException(status_code=413, detail="Archive uncompressed size exceeds 1 MB cap")
        resolved_targets: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            member_name = info.filename.replace("\\", "/")
            if member_name.startswith("/") or ".." in Path(member_name).parts:
                raise HTTPException(status_code=400, detail="ZipSlip path traversal blocked")
            target = (base_dir / member_name).resolve()
            if not target.is_relative_to(base_dir):
                raise HTTPException(status_code=400, detail="ZipSlip escape outside storage dir")
            resolved_targets.append((info, target))

        for info, target in resolved_targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info.filename))
            extracted.append(target.relative_to(base_dir).as_posix())

    return {"extracted": sorted(extracted)}
