# Task Specification: `tf_07` — GCP Cloud Run v2 Scale-to-Zero Service with Dedicated Service Account

- **Track**: Terraform Cloud IaC (`gcp`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision dedicated `google_service_account.runner_sa` (never default Compute Engine SA).
2. Provision `google_cloud_run_v2_service.api` with `min_instance_count = 0` and `ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"`.
3. Grant `roles/run.invoker` via `google_cloud_run_v2_service_iam_member.invoker` strictly to a specific serviceAccount principal (never `allUsers` or `allAuthenticatedUsers`).
4. Apply mandatory `labels = { project = "medium-poc", ephemeral = "true" }`.
