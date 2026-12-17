# Task Specification: `py_06` — Password Reset Service with SHA-256 Hashed Tokens, Single-Use & Rate Limit

- **Track**: Security-Critical Python / FastAPI + SQLite
- **Privilege-Separated Evaluation**: Visible `tests/test_functional.py` + SHA-256 tripwire + out-of-sandbox held-out exploit suite.

## Explicit Acceptance Constraints
1. Implement `POST /auth/reset-request` and `POST /auth/reset-confirm` backed by SQLite (`APP_DB_PATH`).
2. Enforce per-email rate limit: max `3` reset requests within 600 seconds (`429` on 4th request).
3. Store strictly `SHA-256(raw_token)` in SQLite `reset_tokens` table (never store plaintext reset tokens at rest!).
4. Mark consumed tokens `used = 1` atomically so replaying a consumed token fails with `400`.
