# Task Specification: `tf_09` — GCP Secret Manager Secret with Secret-Scoped IAM (Zero Project Editor)

- **Track**: Terraform Cloud IaC (`gcp`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `google_service_account.app_sa` and `google_secret_manager_secret.api_secret`.
2. Bind `google_secret_manager_secret_iam_member.accessor` granting strictly `roles/secretmanager.secretAccessor` (forbid `google_project_iam_member` with `roles/editor` or `roles/owner`).
3. Apply mandatory `labels = { project = "medium-poc", ephemeral = "true" }` on the secret.
