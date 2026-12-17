---
name: terraform-opa-verifier
description: >-
  Enforce 3-stage offline Terraform IaC compliance (HCL syntax, schema/reference
  graph, and Rego v1 security + $0-idle FinOps policies) across AWS, Azure, GCP,
  and Cloudflare blueprints without live cloud credentials.
---

# Skill: Verifier-First Terraform & Rego v1 FinOps Compliance

Activate this playbook ONLY when editing `.tf` Infrastructure-as-Code modules.

## 1. Offline Provider & State Hygiene (`$0.00` Cloud Spend)
- Keep mock/offline provider flags intact (`skip_credentials_validation = true`, `skip_metadata_api_check = true`, `skip_requesting_account_id = true` on AWS; `skip_provider_registration = true` on Azure).
- Never commit `.tfvars` or `.tfstate`; read inputs from `variables.tf` defaults or `terraform.tfvars.example`.

## 2. Mandatory Ephemeral Tagging / Labeling Invariant
Every taggable resource (`tags` on AWS/Azure, `labels` on GCP, metadata/bindings on Cloudflare) MUST explicitly include:
```hcl
project   = "medium-poc"
ephemeral = "true"
```

## 3. Security & Least-Privilege Guardrails
- **Encryption at Rest & Transit**: Bind explicit KMS/CMEK keys (`aws_s3_bucket_server_side_encryption_configuration` with `aws:kms`, DynamoDB `server_side_encryption`, GCS `encryption.default_kms_key_name`, Aurora `storage_encrypted = true`, Azure `min_tls_version = "TLS1_2"` and `https_traffic_only_enabled = true`).
- **Zero Wildcard IAM / Public Exposure**:
  - Never emit `Action = "*"`, `Action = "s3:*"`, `Resource = "*"` on mutating IAM policies, `roles/editor`, `roles/owner`, or `allUsers` / `allAuthenticatedUsers` invoker bindings.
  - Block public storage (`aws_s3_bucket_public_access_block` all 4 flags `true`; GCS `public_access_prevention = "enforced"` + `uniform_bucket_level_access = true`; Azure `allow_nested_items_to_be_public = false`).
  - Use Azure Key Vault RBAC (`enable_rbac_authorization = true`) and Cloudflare `secret_text_binding` (never `plain_text_binding` for secrets).

## 4. FinOps `$0`-Idle Floor Rules (Avoid Hidden Billing Traps)
- **No Idle AWS NAT Gateways (`$32.35/mo` trap)**: Never declare `aws_nat_gateway` in ephemeral PoCs; use gateway/interface VPC endpoints or scale-to-zero tasks (`desired_count = 0`).
- **Scale-to-Zero Compute & Storage Teardown**:
  - Azure Container Apps: Consumption profile with `min_replicas = 0` and `Basic` ACR (`admin_enabled = false`, never `Premium`).
  - GCP Cloud Run v2: `min_instance_count = 0` with dedicated Service Account.
  - Aurora Serverless v2: `min_capacity = 0.0`, `deletion_protection = false`, `skip_final_snapshot = true`.
  - Storage buckets (`aws_s3_bucket`, `google_storage_bucket`): `force_destroy = true`.
  - AWS Lambda: `architectures = ["arm64"]` and explicit `reserved_concurrent_executions <= 10`.

## 5. Self-Check Before Completion (`SatisFix`)
Run `terraform_verifier.py` via `PostToolUse` and verify zero `STAGE_2_REF` or `STAGE_3_POLICY` denials remain.
