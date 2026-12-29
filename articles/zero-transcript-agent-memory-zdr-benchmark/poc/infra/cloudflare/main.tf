# Ephemeral Cloudflare D1 Database for Edge Zero-Transcript Continuation State.
# Runs on Workers Paid ($5/mo base) with edge-local SQLite tables and `expires_at_epoch` pruning.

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
  description = "Kebab-case Medium article slug for Workers/KV/D1/R2 naming"
  type        = string
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Ephemeral D1 serverless SQLite database storing <1 KB allowlist continuation records.
resource "cloudflare_d1_database" "continuation_state" {
  account_id = var.account_id
  name       = "${local.name_prefix}-zdr-cont"
}

output "d1_database_id" {
  description = "ID of the ephemeral Cloudflare D1 continuation metadata database"
  value       = cloudflare_d1_database.continuation_state.id
}

output "d1_database_name" {
  description = "Name of the ephemeral Cloudflare D1 continuation metadata database"
  value       = cloudflare_d1_database.continuation_state.name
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
