# Task Specification: `tf_05` — Azure Key Vault with Strict RBAC Authorization & Public Network Deny

- **Track**: Terraform Cloud IaC (`azure`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `azurerm_key_vault.kv` in `azurerm_resource_group.rg` with `sku_name = "standard"`.
2. Set `enable_rbac_authorization = true` (zero legacy `access_policy` wildcard blocks) and `public_network_access_enabled = false`.
3. Set `purge_protection_enabled = false` so ephemeral `destroy` leaves zero lingering vault state.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
