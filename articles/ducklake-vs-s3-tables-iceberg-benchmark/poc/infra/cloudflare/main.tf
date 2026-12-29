# Ephemeral Cloudflare R2 Bucket for DuckDB 2.0 + DuckLake 1.0 Smoke Verification
# Mandatory studio rules:
# - Local gitignored .tfstate; authenticate via $env:CLOUDFLARE_API_TOKEN (zero hardcoded secrets)
# - `cloudflare_r2_bucket` intentionally OMITS `force_destroy` (unsupported by cloudflare provider schema);
#   empty all bucket objects before running `terraform destroy`.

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
  description = "Cloudflare Account ID (provide via TF_VAR_account_id or local gitignored terraform.tfvars)"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for ephemeral R2 naming"
  type        = string
  default     = "ducklake-vs-s3-tables-iceberg-benchmark"
}

variable "r2_location" {
  description = "Cloudflare R2 location hint (WNAM, ENAM, WEUR, EEUR, APAC)"
  type        = string
  default     = "WNAM"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-ducklake-${random_id.suffix.hex}"
  # Mandatory ephemeral tracking metadata reflected in naming & outputs
  ephemeral_tags = {
    project   = "medium-poc"
    article   = var.article_slug
    ephemeral = "true"
  }
}

resource "cloudflare_r2_bucket" "ducklake_data" {
  account_id = var.account_id
  name       = "${local.name_prefix}-r2"
  location   = var.r2_location
}

output "r2_bucket_name" {
  description = "Ephemeral Cloudflare R2 bucket name for DuckLake 1.0 Parquet data"
  value       = cloudflare_r2_bucket.ducklake_data.name
}

output "ephemeral_tags" {
  description = "Mandatory studio ephemeral metadata tags"
  value       = local.ephemeral_tags
}

output "teardown_reminder" {
  description = "Required pre-destroy step because cloudflare_r2_bucket omits force_destroy"
  value       = "Empty bucket objects via `npx wrangler r2 object delete` or AWS S3-compatible CLI before `terraform destroy`."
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
