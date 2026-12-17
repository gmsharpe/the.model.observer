# Task Specification: `tf_10` — Cloudflare Worker Edge Router with D1, R2 & Encrypted Secret Binding

- **Track**: Terraform Cloud IaC (`cloudflare`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `cloudflare_d1_database.db`, `cloudflare_r2_bucket.assets`, and `cloudflare_workers_script.edge_api`.
2. Bind signing secret via `secret_text_binding` (never `plain_text_binding` for secrets/tokens).
3. Include non-secret metadata bindings `project = "medium-poc"` and `ephemeral = "true"` via tags.
