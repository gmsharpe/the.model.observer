# Cloudflare Edge Serverless AI Stack: R2 Zero-Egress RAG Store + Queues + Workers
# Authenticate strictly via least-privilege Account API Token ($env:CLOUDFLARE_API_TOKEN),
# NEVER the tenant-wide Global API Key.
# NOTE: cloudflare_r2_bucket intentionally omits force_destroy (unsupported attribute).
# NOTE: Pinned to ~> 4.40 so offline validation works on both 64-bit and 32-bit Windows Terraform
#       binaries (cloudflare v5.x dropped windows_386 packages); see wrangler.jsonc for Containers
#       bindings and $0.025/GB NA/EU egress cliff above 1 TB/mo—even to R2.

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
  # Authenticate via $env:CLOUDFLARE_API_TOKEN (scoped strictly to Workers, R2, Queues)
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for naming"
  type        = string
  default     = "cross-cloud-serverless-ai-terraform-finops"
}

variable "r2_location" {
  description = "R2 location hint (ENAM = Eastern North America)"
  type        = string
  default     = "ENAM"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Zero-internet-egress R2 bucket for RAG corpora (2026: $0.015/GB-mo -> 2027: $0.0185/GB-mo)
resource "cloudflare_r2_bucket" "rag_corpus" {
  account_id = var.account_id
  name       = "${local.name_prefix}-rag"
  location   = var.r2_location
}

# Async RAG ingestion queue ($0.40/million operations after 1M free)
resource "cloudflare_queue" "rag_ingest" {
  account_id = var.account_id
  name       = "${local.name_prefix}-rag-ingest"
}

output "r2_bucket_name" {
  description = "Zero-egress R2 RAG corpus bucket name"
  value       = cloudflare_r2_bucket.rag_corpus.name
}

output "queue_name" {
  description = "Cloudflare Queue name for nightly RAG ingestion jobs"
  value       = cloudflare_queue.rag_ingest.name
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
