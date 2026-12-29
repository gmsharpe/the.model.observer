# Stage 0 Azure Least-Privilege Bootstrap: Admin Account -> Custom RBAC Role + Scoped Runner + Dual Budgets + Action Group
#
# Run ONCE with your single Azure Subscription Owner / User Access Administrator login (`az login`).
# Creates (100% parity with AWS Stage 0 FinOps governance):
#   1. Custom Azure RBAC Role (`TMO Ephemeral PoC Benchmark Runner`) scoped strictly to the
#      Resource Providers our PoCs use, with explicit `not_actions` blocking Billing,
#      Subscription deletion, NAT Gateways, and VM compute.
#   2. Scoped Role Assignment binding that custom role to your dedicated runner Service Principal.
#      (For zero-secret GitHub Actions OIDC, pass `-ConfigureAzureOidc` to `poc-bootstrap.ps1`
#      to attach an Entra Federated Identity Credential pinned to `repo:<owner>/<repo>:environment:live-cloud-poc`.)
#   3. Dedicated FinOps Bootstrap Resource Group (`rg-tmo-finops-bootstrap`, tagged with all 6
#      lowercase FinOps tags) housing an Azure Monitor Action Group (`$0.00/mo`) for budget alarms.
#   4. Dual Multi-Tier Azure Consumption Budgets (both with 70% Actual, 90% Actual, 90% Forecasted,
#      and 100% Actual email + Action Group alarms):
#        - `tmo-medium-poc-monthly-guardrail` ($25/mo default): tag-filtered to `project=medium-poc`
#        - `tmo-account-total-monthly-ceiling` ($100/mo default): whole-subscription ceiling (PoC + non-PoC)

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
  # Local gitignored .tfstate for zero-bootstrap friction
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

variable "runner_principal_object_id" {
  description = "Entra ID Enterprise Application (Service Principal) Object ID of the dedicated PoC runner"
  type        = string
}

variable "custom_role_name" {
  description = "Name of the least-privilege custom Azure RBAC role"
  type        = string
  default     = "TMO Ephemeral PoC Benchmark Runner"
}

variable "location" {
  description = "Azure region for the lightweight FinOps bootstrap Resource Group"
  type        = string
  default     = "eastus"
}

variable "monthly_budget_alert_usd" {
  description = "Mandatory PoC-only (project=medium-poc) monthly Azure budget cap in USD (70% close, 90% closer, 100% exceeded)"
  type        = number
  default     = 25
  validation {
    condition     = var.monthly_budget_alert_usd > 0 && var.monthly_budget_alert_usd <= 500
    error_message = "monthly_budget_alert_usd must be > 0 and <= 500 USD."
  }
}

variable "account_total_ceiling_usd" {
  description = "Whole-subscription Azure monthly safety ceiling in USD covering ALL PoCs + non-PoC workloads combined"
  type        = number
  default     = 100
  validation {
    condition     = var.account_total_ceiling_usd >= 25 && var.account_total_ceiling_usd <= 1000
    error_message = "account_total_ceiling_usd must be between 25 and 1000 USD."
  }
}

variable "budget_alert_email" {
  description = "Email address for 70% / 90% / 100% Azure Consumption Budget alerts (loaded from centralized admin.env)"
  type        = string
}

variable "budget_warn_close_pct" {
  description = "First budget warning threshold % (Warn when close)"
  type        = number
  default     = 70
}

variable "budget_warn_closer_pct" {
  description = "Second escalated budget warning threshold % (Warn again when even closer)"
  type        = number
  default     = 90
}

variable "budget_start_date" {
  description = "First day of the current UTC month (YYYY-MM-01T00:00:00Z) for Azure Consumption Budgets"
  type        = string
  default     = "2026-12-01T00:00:00Z"
}

data "azurerm_subscription" "current" {}

locals {
  finops_tags = {
    project     = "medium-poc"
    article     = "studio-bootstrap"
    cost_center = "the-model-observer"
    wave        = "bootstrap"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# 1. Least-Privilege Custom RBAC Role for all studio Azure PoCs
resource "azurerm_role_definition" "poc_runner" {
  name        = var.custom_role_name
  scope       = data.azurerm_subscription.current.id
  description = "Least-privilege role for The Model Observer ephemeral PoCs (blocks Billing, VMs, and NAT Gateways)"

  permissions {
    actions = [
      # Dedicated 1-RG-per-PoC lifecycle & FinOps tag management
      "Microsoft.Resources/subscriptions/resourceGroups/*",
      "Microsoft.Resources/deployments/*",
      "Microsoft.Resources/tags/*",
      # Read-only Cost Management query so local FinOps audits can verify MTD spend
      "Microsoft.CostManagement/query/action",
      # Serverless containers, Functions FC1, ACR, and Log Analytics
      "Microsoft.App/*",
      "Microsoft.Web/*",
      "Microsoft.ContainerRegistry/*",
      "Microsoft.OperationalInsights/*",
      "Microsoft.Insights/*",
      # Storage, AI Search, and PostgreSQL Flexible Server
      "Microsoft.Storage/*",
      "Microsoft.Search/*",
      "Microsoft.DBforPostgreSQL/*",
      # Managed Identities & ABAC-constrained data-plane role assignments (blocks Owner/Contributor escalation)
      "Microsoft.ManagedIdentity/userAssignedIdentities/*",
      "Microsoft.Authorization/roleAssignments/read",
      "Microsoft.Authorization/roleAssignments/write",
      "Microsoft.Authorization/roleAssignments/delete",
      "Microsoft.Authorization/roleDefinitions/read",
    ]

    # Hard Guardrails: explicitly block billing, subscription tampering, role-definition mutations, idle NAT gateways, and heavy VMs
    not_actions = [
      "Microsoft.Billing/*",
      "Microsoft.Subscription/*",
      "Microsoft.Authorization/elevateAccess/Action",
      "Microsoft.Authorization/roleDefinitions/write",
      "Microsoft.Authorization/roleDefinitions/delete",
      "Microsoft.Network/natGateways/*",
      "Microsoft.Compute/virtualMachines/*",
    ]
  }

  assignable_scopes = [data.azurerm_subscription.current.id]
}

# 2. Assign ONLY the custom least-privilege role to the dedicated PoC runner Service Principal
# ABAC Condition v2.0 restricts roleAssignments/write strictly to safe data-plane roles:
#   - AcrPull                      (7f951dda-4ed3-4680-a7ca-43fe172d538d)
#   - Search Index Data Reader     (1407120a-92aa-4202-b7e9-c0e197c71c8f)
#   - Storage Blob Data Contributor(ba92f5b4-2d11-453d-a403-e96b0029c9fe)
#   - Storage Blob Data Reader     (2a2b9908-6ea1-4ae2-8e65-a410df84e7d1)
resource "azurerm_role_assignment" "poc_runner" {
  scope              = data.azurerm_subscription.current.id
  role_definition_id = azurerm_role_definition.poc_runner.role_definition_resource_id
  principal_id       = var.runner_principal_object_id
  condition_version  = "2.0"
  condition          = <<-EOT
    (
      (
        !(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})
      )
      OR
      (
        @Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 1407120a-92aa-4202-b7e9-c0e197c71c8f, ba92f5b4-2d11-453d-a403-e96b0029c9fe, 2a2b9908-6ea1-4ae2-8e65-a410df84e7d1}
      )
    )
  EOT
}

# 3. Dedicated FinOps Bootstrap Resource Group + CanNotDelete Lock + $0.00 Azure Monitor Action Group
resource "azurerm_resource_group" "finops_bootstrap" {
  name     = "rg-tmo-finops-bootstrap"
  location = var.location
  tags     = local.finops_tags
}

resource "azurerm_management_lock" "finops_bootstrap_lock" {
  name       = "lock-tmo-finops-bootstrap-nodelete"
  scope      = azurerm_resource_group.finops_bootstrap.id
  lock_level = "CanNotDelete"
  notes      = "Prevents ephemeral PoC runner SP from deleting FinOps budget Action Group resources."
}

resource "azurerm_monitor_action_group" "budget_alerts" {
  name                = "ag-tmo-finops-budget-alerts"
  resource_group_name = azurerm_resource_group.finops_bootstrap.name
  short_name          = "tmobudget"
  tags                = local.finops_tags

  email_receiver {
    name                    = "studio-finops-owner"
    email_address           = var.budget_alert_email
    use_common_alert_schema = true
  }
}

# 4. Mandatory PoC-Scoped Multi-Tier Azure Consumption Budget (filtered strictly to tag project=medium-poc)
# Mirrors AWS `tmo-medium-poc-monthly-guardrail`: 70% Close, 90% Even Closer + Forecast, 100% Exceeded
resource "azurerm_consumption_budget_subscription" "poc_monthly_guardrail" {
  name            = "tmo-medium-poc-monthly-guardrail"
  subscription_id = data.azurerm_subscription.current.id
  amount          = var.monthly_budget_alert_usd
  time_grain      = "Monthly"

  time_period {
    start_date = var.budget_start_date
  }

  filter {
    tag {
      name     = "project"
      operator = "In"
      values   = ["medium-poc"]
    }
  }

  # Tier 1: Warn when close (70% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_close_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Tier 2: Warn again when even closer (90% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Early Forecast Warning (90% Forecasted)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Forecasted"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Tier 3: Critical Exceeded Alert (100% Actual)
  notification {
    enabled        = true
    threshold      = 100.0
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
    contact_roles  = ["Owner"]
  }
}

# 5. Whole-Subscription Safety Ceiling ($100/mo default — covers ALL PoC work + non-PoC Azure spend combined)
# Mirrors AWS `tmo-account-total-monthly-ceiling` so pre-existing spend never false-triggers PoC alerts
resource "azurerm_consumption_budget_subscription" "account_total_ceiling" {
  name            = "tmo-account-total-monthly-ceiling"
  subscription_id = data.azurerm_subscription.current.id
  amount          = var.account_total_ceiling_usd
  time_grain      = "Monthly"

  time_period {
    start_date = var.budget_start_date
  }

  # Tier 1: Warn when close (70% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_close_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Tier 2: Warn again when even closer (90% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Early Forecast Warning (90% Forecasted)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Forecasted"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
  }

  # Tier 3: Hard Ceiling Exceeded (100% Actual)
  notification {
    enabled        = true
    threshold      = 100.0
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_alert_email]
    contact_groups = [azurerm_monitor_action_group.budget_alerts.id]
    contact_roles  = ["Owner"]
  }
}

output "monthly_budget_usd" {
  description = "Mandatory PoC-only (project=medium-poc) monthly Azure budget cap in USD (70% / 90% / 100%)"
  value       = var.monthly_budget_alert_usd
}

output "account_total_ceiling_usd" {
  description = "Whole-subscription Azure monthly safety ceiling in USD (PoCs + non-PoC spend combined)"
  value       = var.account_total_ceiling_usd
}

output "budget_action_group_id" {
  description = "Azure Monitor Action Group ID wired to both consumption budgets ($0.00/mo)"
  value       = azurerm_monitor_action_group.budget_alerts.id
}

output "finops_bootstrap_resource_group" {
  description = "Dedicated tagged Resource Group for studio FinOps bootstrap alerting resources"
  value       = azurerm_resource_group.finops_bootstrap.name
}

output "subscription_id" {
  description = "Azure Subscription ID"
  value       = data.azurerm_subscription.current.subscription_id
}

output "custom_role_id" {
  description = "Custom least-privilege Azure RBAC Role Definition ID"
  value       = azurerm_role_definition.poc_runner.role_definition_resource_id
}

output "runner_principal_object_id" {
  description = "Entra ID Enterprise Application (Service Principal) Object ID assigned the least-privilege runner role"
  value       = var.runner_principal_object_id
}

output "finops_tags" {
  description = "Standardized 6-key FinOps attribution tags for this stack"
  value       = local.finops_tags
}
