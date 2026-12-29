# Ephemeral Cloudflare Workers KV + R2 continuation-state stack for SSE edge routing.
# Demonstrates active-CPU-only edge economics ($0.00 idle I/O wait) with clean destroy.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.40"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Authenticate via $env:CLOUDFLARE_API_TOKEN (never hardcode tokens in .tf or committed files)
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for Workers/KV/R2 naming"
  type        = string
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Shared edge KV namespace modeling cross-replica MCP continuation state.
resource "cloudflare_workers_kv_namespace" "mcp_continuations" {
  account_id = var.account_id
  title      = "${local.name_prefix}-mcp-state"
}

# Ephemeral R2 bucket for archived sweep traces (note: cloudflare_r2_bucket omits force_destroy).
resource "cloudflare_r2_bucket" "sweep_traces" {
  account_id = var.account_id
  name       = "${local.name_prefix}-traces"
  location   = "WNAM"
}

output "name_prefix" {
  description = "Prefix for ephemeral Cloudflare Workers, KV, and R2 resources"
  value       = local.name_prefix
}

output "kv_namespace_id" {
  description = "Ephemeral KV namespace ID storing cross-replica continuation tokens"
  value       = cloudflare_workers_kv_namespace.mcp_continuations.id
}

output "finops_tags" {
  description = "Standardized 6-key FinOps attribution metadata exported to infra_cloudflare.json"
  value = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}
