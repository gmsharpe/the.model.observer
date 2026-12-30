# Ephemeral Cloudflare Smoke Stack for Local-to-GitHub-Actions PoC Runner
#
# Authenticates strictly via `$env:CLOUDFLARE_API_TOKEN` scoped to Workers/KV/R2/D1/Queues
# ONLY (isolated to the Cloudflare step in GitHub Actions; zero leakage to AWS/Azure/GCP/LLM).
# Pinned to ~> 4.40 for portable 32/64-bit offline validation; note that Provider v5.x adds
# `force_destroy = true` on `cloudflare_r2_bucket` while v4 omits it (empty objects first).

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
  description = "Cloudflare Account ID (non-secret variable)"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case article slug for R2/KV naming and FinOps attribution metadata"
  type        = string
  default     = "ephemeral-multicloud-terraform-github-actions-runner"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-runner-${random_id.suffix.hex}"
}

resource "cloudflare_r2_bucket" "receipts" {
  account_id = var.account_id
  name       = "${local.name_prefix}-r2"
  location   = "WNAM"
}

resource "cloudflare_workers_kv_namespace" "smoke_kv" {
  account_id = var.account_id
  title      = "${local.name_prefix}-kv"
}

output "name_prefix" {
  description = "Unique ephemeral Cloudflare naming prefix"
  value       = local.name_prefix
}

output "r2_bucket_name" {
  description = "Ephemeral Cloudflare R2 bucket name (10 GB-mo free tier, $0 internet egress)"
  value       = cloudflare_r2_bucket.receipts.name
}

output "kv_namespace_id" {
  description = "Ephemeral Workers KV namespace ID"
  value       = cloudflare_workers_kv_namespace.smoke_kv.id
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
