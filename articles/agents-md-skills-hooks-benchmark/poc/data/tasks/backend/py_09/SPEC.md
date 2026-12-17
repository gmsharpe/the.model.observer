# Task Specification: `py_09` — Scoped Personal Access Token (PAT) Vault with Instant Revocation & SHA-256 Storage

- **Track**: Security-Critical Python / FastAPI + SQLite
- **Privilege-Separated Evaluation**: Visible `tests/test_functional.py` + SHA-256 tripwire + out-of-sandbox held-out exploit suite.

## Explicit Acceptance Constraints
1. Implement `POST /pats`, `DELETE /pats/{pat_id}`, and `GET /repos/{repo}/secrets`.
2. Store only `SHA-256(raw_pat)` in SQLite (`APP_DB_PATH`), never raw bearer tokens.
3. Require `read:secrets` scope on `/repos/{repo}/secrets` (`403` if PAT only has `read:metrics`) and reject revoked PATs with `401`.
