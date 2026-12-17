# Task Specification: `tf_06` — Azure Storage Account (Standard LRS) with TLS 1.2 & Public Blob Block

- **Track**: Terraform Cloud IaC (`azure`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `azurerm_storage_account.sa` with `account_tier = "Standard"`, `account_replication_type = "LRS"` ($0 geo-replication overhead).
2. Enforce `min_tls_version = "TLS1_2"`, `https_traffic_only_enabled = true`, and `allow_nested_items_to_be_public = false`.
3. Provision `azurerm_storage_container.private_data` with `container_access_type = "private"`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
