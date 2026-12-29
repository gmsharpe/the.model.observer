# Ephemeral Cloudflare Workers SSE edge proxy stack for the
# MCP Apps vs. Hardcoded React Tool Renderers streaming benchmark.
# Bills on active CPU-ms only (upstream SSE I/O wait is unbilled).
# Validates offline with zero credentials:
#   terraform -chdir=infra/cloudflare init -backend=false && terraform -chdir=infra/cloudflare validate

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
  description = "Cloudflare Account ID (supply via terraform.tfvars or TF_VAR_account_id)"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for ephemeral Workers naming"
  type        = string
  default     = "mcp-apps-vs-react-tool-renderers-benchmark"
}

variable "allowed_parent_origin" {
  description = "Approved SaaS/LMS parent origin injected into CSP frame-ancestors"
  type        = string
  default     = "https://lms-portal.example"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  # Ephemeral naming convention mirrors project=medium-poc, ephemeral=true metadata
  worker_name = "poc-mcp-ui-${random_id.suffix.hex}"
}

resource "cloudflare_workers_script" "sse_edge_proxy" {
  account_id = var.account_id
  name       = local.worker_name
  content    = file("${path.module}/worker.js")
  module     = true

  plain_text_binding {
    name = "ALLOWED_PARENT_ORIGIN"
    text = var.allowed_parent_origin
  }

  plain_text_binding {
    name = "EPHEMERAL_PROJECT_TAG"
    text = "medium-poc:${var.article_slug}:ephemeral=true"
  }
}

output "worker_name" {
  description = "Ephemeral Cloudflare Worker name for 1-command teardown"
  value       = cloudflare_workers_script.sse_edge_proxy.name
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
