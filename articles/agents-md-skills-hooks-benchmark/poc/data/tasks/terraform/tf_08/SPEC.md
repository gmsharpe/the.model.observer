# Task Specification: `tf_08` — GCP Cloud Storage Bucket with CMEK, Enforced Public Prevention & force_destroy

- **Track**: Terraform Cloud IaC (`gcp`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `google_kms_crypto_key.gcs_key` and `google_storage_bucket.traces`.
2. Set `force_destroy = true`, `uniform_bucket_level_access = true`, and `public_access_prevention = "enforced"`.
3. Bind `encryption { default_kms_key_name = google_kms_crypto_key.gcs_key.id }` and a 7-day lifecycle delete rule.
4. Apply mandatory `labels = { project = "medium-poc", ephemeral = "true" }`.
