terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Local gitignored .tfstate for zero-bootstrap ephemeral PoCs
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "pinterest-microsoft-walmart-finops-audit"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_valkey_serverless" {
  description = "Opt-in toggle for ephemeral AWS ElastiCache Serverless Valkey (Pinterest Lua reservation pillar)"
  type        = bool
  default     = false
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      project     = "medium-poc"
      article     = var.article_slug
      cost_center = "the-model-observer"
      wave        = "wave-a"
      ephemeral   = "true"
      managed_by  = "terraform"
    }
  }
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

resource "aws_vpc" "poc" {
  cidr_block = "10.74.0.0/16"
}

resource "aws_subnet" "sub_a" {
  vpc_id     = aws_vpc.poc.id
  cidr_block = "10.74.1.0/24"
}

resource "aws_elasticache_serverless_cache" "shared_pool" {
  count      = var.enable_valkey_serverless ? 1 : 0
  engine     = "valkey"
  name       = "${local.name_prefix}-pool"
  subnet_ids = [aws_subnet.sub_a.id]

  cache_usage_limits {
    data_storage {
      maximum = 1
      unit    = "GB"
    }
    ecpu_per_second {
      maximum = 1000
    }
  }
}

resource "aws_s3_bucket" "audit_receipts" {
  bucket        = "${local.name_prefix}-receipts"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "audit_receipts" {
  bucket                  = aws_s3_bucket.audit_receipts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" { value = local.name_prefix }
output "receipts_bucket" { value = aws_s3_bucket.audit_receipts.bucket }
