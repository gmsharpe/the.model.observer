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
  # Authenticate via $env:CLOUDFLARE_API_TOKEN (never hardcode secrets)
}

provider "cloudflare" {}

variable "account_id" {
  description = "Cloudflare Account ID"
  type        = string
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for Workers/KV/D1/R2 naming"
  type        = string
  default     = "aws-nat-cloudflare-sleepafter-container-traps"
}

variable "explicit_destroy" {
  description = "true = call container.destroy() on turn completion (eliminates 300s sleepAfter RAM tail)"
  type        = bool
  default     = true
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

resource "cloudflare_r2_bucket" "snapshots" {
  account_id = var.account_id
  name       = "${local.name_prefix}-snaps"
  location   = "WNAM"
}

resource "cloudflare_workers_script" "sleepafter_probe" {
  account_id = var.account_id
  name       = "${local.name_prefix}-probe"
  module     = true
  content    = file("${path.module}/worker_sleepafter_probe.mjs")

  plain_text_binding {
    name = "PROJECT_TAG"
    text = "medium-poc"
  }
  plain_text_binding {
    name = "ARTICLE_SLUG"
    text = var.article_slug
  }
  plain_text_binding {
    name = "EXPLICIT_DESTROY"
    text = tostring(var.explicit_destroy)
  }
}

output "name_prefix" { value = local.name_prefix }
output "worker_script_name" { value = cloudflare_workers_script.sleepafter_probe.name }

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
