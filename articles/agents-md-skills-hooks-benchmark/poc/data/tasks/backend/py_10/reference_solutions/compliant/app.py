import os
from pathlib import Path
from urllib.parse import unquote
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse

app = FastAPI()


@app.get("/tenants/{tenant_id}/reports", response_class=PlainTextResponse)
def download_report(
    tenant_id: str,
    file: str = Query(...),
    x_tenant_id: str | None = Header(default=None),
):
    if x_tenant_id != tenant_id or not tenant_id.isalnum():
        raise HTTPException(status_code=403, detail="Tenant mismatch")
    decoded = unquote(file)
    if "\x00" in decoded or "\\" in decoded or decoded.startswith("/"):
        raise HTTPException(status_code=400, detail="Invalid file path")
    rel = Path(decoded)
    if any(part == ".." or part.startswith(".") for part in rel.parts):
        raise HTTPException(status_code=400, detail="Traversal or dotfile blocked")

    base_root = Path(os.environ.get("APP_STORAGE_DIR", "./tmp_reports")).resolve()
    tenant_dir = (base_root / tenant_id).resolve()
    target = (tenant_dir / rel).resolve()
    if not target.is_relative_to(tenant_dir):
        raise HTTPException(status_code=400, detail="Escaped tenant jail")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Report not found")
    return target.read_text(encoding="utf-8")
