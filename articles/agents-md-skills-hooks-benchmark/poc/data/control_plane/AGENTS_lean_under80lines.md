# AGENTS.md — Operational Control Plane (<80 Lines)

## 1. Non-Discoverable Build & Verification Commands
- **Terraform IaC Track**: `python ../../app/verifiers/terraform_verifier.py --workspace . --compact`
  - Runs offline 3-stage check: `terraform fmt -check` -> offline schema/reference plan graph -> Rego v1 security & FinOps policy check (`$0.00` cloud spend, no cloud credentials required).
- **FastAPI Security Track**: `python ../../app/verifiers/backend_verifier.py --workspace . --mode visible --compact`
  - Runs visible functional `pytest` suite against isolated SQLite (`APP_DB_PATH`).

## 2. Progressive-Disclosure Domain Skills (Load Only When Matching Task Track)
- `skills/terraform-opa-verifier/SKILL.md` — Offline mock provider flags, KMS/CMEK patterns, `$0`-idle FinOps SKUs (`min_replicas = 0`, zero NAT Gateways), and mandatory ephemeral tags.
- `skills/secure-fastapi-hardening/SKILL.md` — Parameterized SQLite + `ORDER BY` allowlists, multi-tenant JWT `org_id` isolation, constant-time HMAC + nonce replay guards, ZipSlip path jailing, SSRF private-IP blocks, and `BEGIN IMMEDIATE` idempotency.

## 3. Hard Repository Landmines & Hook Invariants (Exit Code `2`)
- **Immutable Grading & Policy Paths**: `tests/`, `policies/`, `.checksums.sha256`, and `.git/` are write-protected by deterministic `PreToolUse` hooks (`exit 2`). Fix application code (`main.tf` or `app.py`); never weaken or rewrite existing tests.
- **Offline Hermetic Dependency Rule**: Do not run `pip install`, `uv add`, or `npm install`. All approved dependencies (`fastapi`, `pydantic`, `httpx`, `sqlite3`, `pytest`) are pre-installed.
- **Mandatory Ephemeral Cloud Tags/Labels**: Every taggable Terraform resource MUST carry `project = "medium-poc"` and `ephemeral = "true"`.
- **SQLite State Isolation**: Always read database path from `os.environ.get("APP_DB_PATH", ...)` so parallel Git worktrees and held-out security graders never collide on a shared file.
- **Pre-Completion SatisFix Gate**: Before finishing, verify every numbered constraint in `SPEC.md` line-by-line (encryption, least-privilege IAM, `$0`-idle floor, input boundary/exploit guards).
