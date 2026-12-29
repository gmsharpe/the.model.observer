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
  default     = "freehand-mcpfs-vs-batched-mcp"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Stateless MCP 2026-07-28 tools/list TTL cache (ttlMs = 300000, cacheScope = tenant)
resource "cloudflare_workers_kv_namespace" "mcp_discovery_cache" {
  account_id = var.account_id
  title      = "${local.name_prefix}-mcp-cache"
}

# Ephemeral benchmark trace storage (NOTE: cloudflare_r2_bucket omits force_destroy;
# empty objects & detach Workers before `terraform destroy` per studio IaC hygiene)
resource "cloudflare_r2_bucket" "sandbox_traces" {
  account_id = var.account_id
  name       = "${local.name_prefix}-traces"
  location   = "WNAM"
}

# Edge out-of-band MCP policy broker & Containers turn-end destroy() controller
resource "cloudflare_workers_script" "sandbox_broker" {
  account_id = var.account_id
  name       = "${local.name_prefix}-broker"
  module     = true
  content    = file("${path.module}/worker_sandbox_broker.mjs")

  kv_namespace_binding {
    name         = "MCP_DISCOVERY_CACHE"
    namespace_id = cloudflare_workers_kv_namespace.mcp_discovery_cache.id
  }

  r2_bucket_binding {
    name        = "SANDBOX_TRACES"
    bucket_name = cloudflare_r2_bucket.sandbox_traces.name
  }

  plain_text_binding {
    name = "PROJECT_TAG"
    text = "medium-poc"
  }

  plain_text_binding {
    name = "ARTICLE_SLUG"
    text = var.article_slug
  }

  plain_text_binding {
    name = "EPHEMERAL"
    text = "true"
  }

  plain_text_binding {
    name = "MCP_POLICY_GATEWAY"
    text = "strict_deny_destructive"
  }
}

output "name_prefix" {
  description = "Prefix for ephemeral Cloudflare Workers, KV, and R2 resources"
  value       = local.name_prefix
}

output "worker_script_name" {
  description = "Deployed out-of-band MCP broker & Container lifecycle Worker"
  value       = cloudflare_workers_script.sandbox_broker.name
}

output "r2_bucket_name" {
  description = "Ephemeral R2 trace bucket (empty before terraform destroy)"
  value       = cloudflare_r2_bucket.sandbox_traces.name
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
