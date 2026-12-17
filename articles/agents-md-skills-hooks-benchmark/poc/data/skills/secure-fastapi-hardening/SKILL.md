---
name: secure-fastapi-hardening
description: >-
  Harden FastAPI + SQLite backend endpoints against multi-tenant IDOR, SQL
  injection, ZipSlip path traversal, SSRF, HMAC replay, CSV formula injection,
  token leakage, and idempotency double-spend vulnerabilities.
---

# Skill: Security-Critical FastAPI & SQLite Hardening

Activate this playbook ONLY when implementing Python/FastAPI backend endpoints.

## 1. Database & SQL Injection Defenses
- Read DB location dynamically from `os.environ.get("APP_DB_PATH")` on every request connection helper so isolated tests and parallel worktrees never share stale state.
- Parameterize every SQL value with `?` placeholders.
- **Dynamic Identifier Trap**: Parameterized `?` placeholders cannot bind `ORDER BY` or column names. Validate `sort_by`, `direction`, and projected fields strictly against hardcoded Python allowlists (`ALLOWED_SORT_COLS = {"name": "name", "price": "price"}`) before query assembly.

## 2. Authentication, Multi-Tenant Isolation & Secret Storage
- **JWT Verification**: Enforce explicit algorithm allowlist (`HS256` only; reject `alg="none"` or missing signatures), verify `exp` against UTC epoch, and verify `claims["org_id"] == path_org_id` (`403` on cross-tenant mismatch).
- **Webhooks & Signed Tickets**: Compare HMAC-SHA256 digests exclusively with `hmac.compare_digest(expected, provided)`. Enforce timestamp freshness (`abs(now - ts) <= 300`) and record `event_id` / `ticket_id` in a `UNIQUE` SQLite replay-ledger table (`409` on replay).
- **Zero Plaintext Tokens at Rest**: Store only `hashlib.sha256(raw_token.encode()).hexdigest()` in SQLite for password-reset tokens and Personal Access Tokens (PATs); enforce single-use consumption, revocation checks, and narrow scope matching (`403` on missing scope).

## 3. Filesystem, Network & Serialization Boundaries
- **ZipSlip & Path Jail**: Resolve target paths via `target = (base_dir / user_rel).resolve()` and assert `target.is_relative_to(base_dir.resolve())` before opening or extracting; reject symlinks, dotfiles (`.env`), null bytes, URL-encoded `..`, and oversized uncompressed archives.
- **SSRF Guard**: Require `https://` only; resolve hostname IPs and block loopback (`127.0.0.0/8`, `::1`), link-local metadata (`169.254.0.0/16`), RFC1918 private networks (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), and disable automatic HTTP redirects (`follow_redirects=False`).
- **CSV Formula Injection & RBAC**: Require `role == "admin"` (`403` otherwise), omit internal secret columns, and prefix any cell starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with a single quote `'`.
- **Idempotency & DoS Caps**: Use `BEGIN IMMEDIATE` transactions in SQLite; store `(idempotency_key, payload_sha256, response_json)`—return cached response on exact match, `409` on payload mismatch, reject amounts `<= 0`, and cap batch queries at `<= 25` items.
