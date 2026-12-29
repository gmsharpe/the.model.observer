# Ephemeral Cloudflare Workers + D1 PoC Stack (TanStack Start 1.0 + D1 Sessions API).
#
# Guardrails:
# - Authenticate strictly via `$env:CLOUDFLARE_API_TOKEN` (zero hardcoded credentials)
# - `compatibility_date = "2026-08-04"` + `nodejs_compat` for late-2026 Node 22 ESM support
# - Binds an isolated ephemeral D1 database (`env.DB`) for indexed vs. unindexed scan tests
#   and `env.DB.withSession(x-d1-bookmark)` sequential-consistency probes.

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
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID (set in gitignored terraform.tfvars)"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for ephemeral naming and metadata"
  type        = string
  default     = "streaming-ai-double-idle-tax-serverless"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-dit-${random_id.suffix.hex}"
  ephemeral_metadata = {
    project   = "medium-poc"
    article   = var.article_slug
    ephemeral = "true"
  }
}

resource "cloudflare_d1_database" "agent_state" {
  account_id = var.account_id
  name       = "${local.name_prefix}-d1"
}

resource "cloudflare_workers_script" "sse_edge_agent" {
  account_id          = var.account_id
  name                = "${local.name_prefix}-worker"
  module              = true
  compatibility_date  = "2026-08-04"
  compatibility_flags = ["nodejs_compat"]

  # Minimal health/SSE smoke handler wired to the ephemeral D1 binding;
  # full TanStack Start 1.0 build deploys over this script via `@cloudflare/vite-plugin`.
  content = <<-EOT
    export default {
      async fetch(request, env) {
        const bookmark = request.headers.get("x-d1-bookmark") || "first-primary";
        const session = env.DB.withSession ? env.DB.withSession(bookmark) : env.DB;
        return Response.json({
          status: "ok",
          article: "${var.article_slug}",
          bookmark_used: bookmark,
          has_sessions_api: Boolean(session)
        });
      }
    };
  EOT

  d1_database_binding {
    name        = "DB"
    database_id = cloudflare_d1_database.agent_state.id
  }

  plain_text_binding {
    name = "POC_PROJECT"
    text = local.ephemeral_metadata.project
  }

  plain_text_binding {
    name = "POC_ARTICLE"
    text = local.ephemeral_metadata.article
  }

  plain_text_binding {
    name = "POC_EPHEMERAL"
    text = local.ephemeral_metadata.ephemeral
  }
}

output "name_prefix" {
  description = "Unique prefix for ephemeral Cloudflare Workers & D1 resources"
  value       = local.name_prefix
}

output "d1_database_id" {
  description = "Ephemeral Cloudflare D1 database UUID"
  value       = cloudflare_d1_database.agent_state.id
}

output "worker_script_name" {
  description = "Ephemeral Cloudflare Worker script name"
  value       = cloudflare_workers_script.sse_edge_agent.name
}

output "ephemeral_metadata" {
  description = "Mandatory ephemeral governance metadata"
  value       = local.ephemeral_metadata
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
