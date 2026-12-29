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
  # Local gitignored .tfstate by default; authenticate via $env:CLOUDFLARE_API_TOKEN
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID (Workers Paid plan with Containers enabled)"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for ephemeral naming and audit"
  type        = string
  default     = "coding-agent-sandbox-idle-wait-costs"
}

variable "r2_location" {
  description = "Cloudflare R2 bucket location hint (WNAM, ENAM, WEUR, EEUR, APAC)"
  type        = string
  default     = "WNAM"
}

variable "force_destroy_snapshots" {
  description = "Documented ephemeral R2 snapshot purge policy prior to `terraform destroy`"
  type        = bool
  default     = true
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_metadata = {
    project       = "medium-poc"
    article       = var.article_slug
    ephemeral     = "true"
    force_destroy = tostring(var.force_destroy_snapshots)
  }
}

# Ephemeral R2 bucket storing turn-20 sanitized unified diff snapshots from SandboxCoordinatorDO
resource "cloudflare_r2_bucket" "workspace_snapshots" {
  account_id = var.account_id
  name       = "${local.name_prefix}-snapshots"
  location   = var.r2_location
}

output "name_prefix" {
  description = "Prefix consumed by poc/app/cloudflare_worker/wrangler.jsonc"
  value       = local.name_prefix
}

output "r2_snapshot_bucket_name" {
  description = "Ephemeral R2 bucket bound as SNAPSHOT_BUCKET in wrangler.jsonc"
  value       = cloudflare_r2_bucket.workspace_snapshots.name
}

output "worker_service_name" {
  description = "Expected Wrangler Worker + Durable Object Container service name"
  value       = "${local.name_prefix}-worker"
}

output "ephemeral_tags" {
  description = "Mandatory studio ephemeral metadata propagated to Wrangler vars"
  value       = local.common_metadata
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
