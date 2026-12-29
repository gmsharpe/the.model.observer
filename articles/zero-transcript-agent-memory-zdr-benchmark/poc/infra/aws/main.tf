# Ephemeral AWS DynamoDB On-Demand Table with Native TTL for Zero-Transcript Continuation State.
# $0.00/mo idle floor, pay-per-request billing, and free native TTL expiration on `expires_at_epoch`.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Local state by default for zero-bootstrap ephemeral PoCs (.gitignore protects *.tfstate)
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# On-Demand DynamoDB table keyed by SHA-256 `scope_hash` with free native 15-minute TTL expiration.
resource "aws_dynamodb_table" "continuation_state" {
  name         = "${local.name_prefix}-zdr-cont"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "scope_hash"

  attribute {
    name = "scope_hash"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at_epoch"
    enabled        = true
  }
}

output "dynamodb_table_name" {
  description = "Ephemeral DynamoDB On-Demand TTL table for zero-transcript continuation metadata"
  value       = aws_dynamodb_table.continuation_state.name
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}
