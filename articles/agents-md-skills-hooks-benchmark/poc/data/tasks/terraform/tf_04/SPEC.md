# Task Specification: `tf_04` — Azure Container Apps Consumption (min_replicas=0) + Basic ACR + Managed Identity

- **Track**: Terraform Cloud IaC (`azure`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `azurerm_resource_group.rg`, `azurerm_user_assigned_identity.uami`, and `azurerm_container_registry.acr` with `sku = "Basic"` and `admin_enabled = false` (avoiding Premium ACR ~$50/mo floor).
2. Provision `azurerm_container_app.api` with `min_replicas = 0` and `max_replicas = 3`.
3. Bind `azurerm_role_assignment.acr_pull` with `role_definition_name = "AcrPull"`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
