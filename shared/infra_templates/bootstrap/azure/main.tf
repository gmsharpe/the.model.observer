# Stage 0 Azure Least-Privilege Bootstrap: Admin Account -> Custom RBAC Role + Scoped Runner Assignment
#
# Run ONCE with your single Azure Subscription Owner / User Access Administrator login (`az login`).
# Creates:
#   1. Custom Azure RBAC Role (`TMO Ephemeral PoC Benchmark Runner`) scoped strictly to the
#      Resource Providers our 40 PoCs use, with explicit `not_actions` blocking Billing,
#      Subscription deletion, NAT Gateways, and VM compute.
#   2. Scoped Role Assignment binding that custom role to your dedicated runner Service Principal
#      (created with `--skip-assignment` by `poc-bootstrap.ps1 -Provider azure -Action up`).
#   3. Optional Azure Consumption Budget alert (`$25/mo` default).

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
  features {}
}

variable "runner_principal_object_id" {
  description = "Entra ID Object ID of the dedicated PoC runner Service Principal (created with --skip-assignment via poc-bootstrap.ps1)"
  type        = string
}

variable "custom_role_name" {
  description = "Name of the least-privilege custom Azure RBAC role"
  type        = string
  default     = "TMO Ephemeral PoC Benchmark Runner"
}

variable "monthly_budget_alert_usd" {
  description = "Mandatory Azure subscription monthly budget ceiling in USD (70% close, 90% closer, 100% exceeded)"
  type        = number
  default     = 25
  validation {
    condition     = var.monthly_budget_alert_usd > 0 && var.monthly_budget_alert_usd <= 500
    error_message = "monthly_budget_alert_usd must be > 0 and <= 500 USD."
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

data "azurerm_subscription" "current" {}

# 1. Least-Privilege Custom RBAC Role for all studio Azure PoCs
resource "azurerm_role_definition" "poc_runner" {
  name        = var.custom_role_name
  scope       = data.azurerm_subscription.current.id
  description = "Least-privilege role for The Model Observer ephemeral PoCs (blocks Billing, VMs, and NAT Gateways)"

  permissions {
    actions = [
      # Dedicated 1-RG-per-PoC lifecycle
      "Microsoft.Resources/subscriptions/resourceGroups/*",
      "Microsoft.Resources/deployments/*",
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
      # Managed Identities & PoC-scoped RBAC (required for AcrPull & AI Search NotDataActions labs)
      "Microsoft.ManagedIdentity/userAssignedIdentities/*",
      "Microsoft.Authorization/roleAssignments/*",
      "Microsoft.Authorization/roleDefinitions/*",
    ]

    # Hard Guardrails: explicitly block billing, subscription tampering, idle NAT gateways, and heavy VMs
    not_actions = [
      "Microsoft.Billing/*",
      "Microsoft.Subscription/*",
      "Microsoft.Authorization/elevateAccess/Action",
      "Microsoft.Network/natGateways/*",
      "Microsoft.Compute/virtualMachines/*",
    ]
  }

  assignable_scopes = [data.azurerm_subscription.current.id]
}

# 2. Assign ONLY the custom least-privilege role to the dedicated PoC runner Service Principal
resource "azurerm_role_assignment" "poc_runner" {
  scope              = data.azurerm_subscription.current.id
  role_definition_id = azurerm_role_definition.poc_runner.role_definition_resource_id
  principal_id       = var.runner_principal_object_id
}

# 3. Mandatory Multi-Tier Azure Consumption Budget (ALWAYS created: 70% Close, 90% Even Closer + Forecast, 100% Exceeded)
resource "azurerm_consumption_budget_subscription" "poc_monthly_guardrail" {
  name            = "tmo-medium-poc-monthly-guardrail"
  subscription_id = data.azurerm_subscription.current.id
  amount          = var.monthly_budget_alert_usd
  time_grain      = "Monthly"

  time_period {
    start_date = "2026-12-01T00:00:00Z"
  }

  # Tier 1: Warn when close (70% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_close_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
  }

  # Tier 2: Warn again when even closer (90% Actual)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
  }

  # Early Forecast Warning (90% Forecasted)
  notification {
    enabled        = true
    threshold      = var.budget_warn_closer_pct
    threshold_type = "Forecasted"
    operator       = "GreaterThan"
    contact_emails = [var.budget_alert_email]
  }

  # Tier 3: Critical Exceeded Alert (100% Actual)
  notification {
    enabled        = true
    threshold      = 100.0
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_alert_email]
  }
}

output "monthly_budget_usd" {
  description = "Mandatory Azure monthly budget cap in USD (70% close / 90% closer / 100% exceeded)"
  value       = var.monthly_budget_alert_usd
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
  description = "Entra ID Object ID assigned the least-privilege runner role"
  value       = var.runner_principal_object_id
}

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

output "finops_tags" {
  description = "Standardized 6-key FinOps attribution tags for this stack"
  value       = local.finops_tags
}
