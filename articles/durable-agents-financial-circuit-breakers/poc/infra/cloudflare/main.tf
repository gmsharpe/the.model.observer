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
  # Authenticate via $env:CLOUDFLARE_API_TOKEN (never commit secrets or real .tfvars).
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for ephemeral Cloudflare Workflows/DO/R2/D1 naming"
  type        = string
  default     = "durable-agents-financial-circuit-breakers"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
  ephemeral_metadata = {
    project   = "medium-poc"
    article   = var.article_slug
    ephemeral = "true"
  }
}

# 1. R2 Claim-Check Bucket ($0 egress, scale-to-zero storage; cloudflare_r2_bucket omits force_destroy)
resource "cloudflare_r2_bucket" "claim_check_store" {
  account_id = var.account_id
  name       = "${local.name_prefix}-claims"
  location   = "WNAM"
}

# 2. D1 SQLite Database for Co-Journaled Financial Circuit-Breaker Audit Ledger (scale-to-zero)
resource "cloudflare_d1_database" "breaker_audit_ledger" {
  account_id = var.account_id
  name       = "${local.name_prefix}-ledger"
}

# 3. Workers KV Namespace for Circuit-Breaker Policy & Prefix-Cache Thresholds
resource "cloudflare_workers_kv_namespace" "breaker_policy_kv" {
  account_id = var.account_id
  title      = "${local.name_prefix}-policy"
}

output "name_prefix" {
  description = "Ephemeral resource prefix for Cloudflare Workflows/DO/R2/D1 assets"
  value       = local.name_prefix
}

output "ephemeral_tags" {
  description = "Logical ephemeral governance metadata for cleanup audits"
  value       = local.ephemeral_metadata
}

output "r2_claim_check_bucket" {
  description = "R2 bucket name externalizing large LLM prompt contexts"
  value       = cloudflare_r2_bucket.claim_check_store.name
}

output "d1_ledger_database_id" {
  description = "Cloudflare D1 database ID for co-journaled breaker audit state"
  value       = cloudflare_d1_database.breaker_audit_ledger.id
}

output "kv_policy_namespace_id" {
  description = "Workers KV namespace ID storing circuit-breaker caps"
  value       = cloudflare_workers_kv_namespace.breaker_policy_kv.id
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
