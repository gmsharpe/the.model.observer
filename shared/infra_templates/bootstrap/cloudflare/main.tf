# Stage 0 Cloudflare Least-Privilege Bootstrap: Admin Token -> Account-Scoped PoC Runner Token
#
# Run ONCE with your single Cloudflare Admin API Token (`$env:CLOUDFLARE_API_TOKEN` having
# `User: API Tokens: Edit` / `Account API Tokens: Edit`).
# Creates:
#   - A single account-scoped `cloudflare_api_token` limited strictly to the 5 data-plane
#     services our PoCs use: Workers Scripts, Workers KV, R2 Storage, D1, and Queues.
#   - Explicitly EXCLUDES Billing, Account Members/Access, DNS Zones, SSL/TLS, WAF,
#     and API Token management.
#   - Supports optional IP CIDR allowlist (`allowed_ip_cidrs`) and expiration (`token_expires_on`).
#
# Stage 1 (all Cloudflare article PoCs) loads `poc_runner_token` from local gitignored state
# via `poc-infra.ps1 -UseRunnerRole` and never exposes your admin token to article PoCs.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.40"
    }
  }
  # Local gitignored .tfstate protects the generated scoped token locally
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID to scope the least-privilege runner token"
  type        = string
}

variable "token_name" {
  description = "Display name of the scoped PoC runner API token"
  type        = string
  default     = "poc-tmo-benchmark-runner"
}

variable "token_expires_on" {
  description = "Mandatory RFC3339 expiration timestamp (e.g., 2027-03-31T00:00:00Z) so runner tokens are never immortal"
  type        = string
  default     = "2027-03-31T00:00:00Z"
  validation {
    condition     = can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", var.token_expires_on))
    error_message = "token_expires_on must be a bounded UTC RFC3339 timestamp (YYYY-MM-DDTHH:MM:SSZ)."
  }
}

variable "allowed_ip_cidrs" {
  description = "Optional list of IP CIDRs permitted to use this scoped runner token (empty = any IP)"
  type        = list(string)
  default     = []
}

variable "monthly_budget_alert_usd" {
  description = "Mandatory monthly budget cap tracked by shared/poc_tools/budget_guard.py (Cloudflare provider has no native billing-budget resource)"
  type        = number
  default     = 25
  validation {
    condition     = var.monthly_budget_alert_usd > 0 && var.monthly_budget_alert_usd <= 500
    error_message = "monthly_budget_alert_usd must be > 0 and <= 500 USD."
  }
}

data "cloudflare_api_token_permission_groups" "all" {}

locals {
  account_perms = data.cloudflare_api_token_permission_groups.all.account
}

# Account-scoped least-privilege runner token (Workers, KV, R2, D1, Queues ONLY — zero DNS/Billing/Admin)
resource "cloudflare_api_token" "poc_runner" {
  name       = var.token_name
  expires_on = var.token_expires_on

  policy {
    effect = "allow"
    permission_groups = [
      local.account_perms["Workers Scripts Write"],
      local.account_perms["Workers KV Storage Write"],
      local.account_perms["Workers R2 Storage Write"],
      local.account_perms["D1 Write"],
      local.account_perms["Queues Write"],
    ]
    resources = {
      "com.cloudflare.api.account.${var.account_id}" = "*"
    }
  }

  dynamic "condition" {
    for_each = length(var.allowed_ip_cidrs) > 0 ? [1] : []
    content {
      request_ip {
        in = var.allowed_ip_cidrs
      }
    }
  }
}

output "account_id" {
  description = "Scoped Cloudflare Account ID"
  value       = var.account_id
}

output "runner_token_id" {
  description = "Cloudflare API Token ID (non-secret identifier)"
  value       = cloudflare_api_token.poc_runner.id
}

output "runner_token_status" {
  description = "Status of the scoped PoC runner token"
  value       = cloudflare_api_token.poc_runner.status
}

output "poc_runner_token" {
  description = "Scoped least-privilege Cloudflare API token (kept sensitive in local gitignored .tfstate only)"
  value       = cloudflare_api_token.poc_runner.value
  sensitive   = true
}

output "budget_guard_policy" {
  description = "Progressive 70% / 90% / 100% budget policy enforced by shared/poc_tools/budget_guard.py for Cloudflare runs"
  value = {
    monthly_budget_usd = var.monthly_budget_alert_usd
    warn_close_pct     = 70
    warn_closer_pct    = 90
    hard_stop_pct      = 100
  }
}

output "finops_tags" {
  description = "Standardized 6-key FinOps attribution metadata exported to infra_cloudflare.json"
  value = {
    project     = "medium-poc"
    article     = "studio-bootstrap"
    cost_center = "the-model-observer"
    wave        = "bootstrap"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}
