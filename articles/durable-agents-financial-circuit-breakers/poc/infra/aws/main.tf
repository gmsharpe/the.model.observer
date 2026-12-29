terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.90"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Local gitignored state by default for zero-bootstrap ephemeral PoCs.
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "durable-agents-financial-circuit-breakers"
}

variable "aws_region" {
  description = "AWS region for ephemeral Bedrock AIP, CloudWatch OTel, and S3 claim-check resources"
  type        = string
  default     = "us-west-2"
}

variable "bedrock_source_model_arn" {
  description = "Foundation model or cross-region inference profile ARN wrapped by the tagged Application Inference Profile"
  type        = string
  default     = "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-3-5-sonnet-20241022-v2:0"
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

# 1. Tagged AWS Bedrock Application Inference Profile ($0.00 idle; pay-per-token only when invoked)
resource "aws_bedrock_inference_profile" "agent_cost_attribution" {
  name        = "${local.name_prefix}-aip"
  description = "Ephemeral tagged Bedrock Application Inference Profile for durable agent 4-way FinOps attribution"

  model_source {
    copy_from = var.bedrock_source_model_arn
  }

  tags = {
    project   = "medium-poc"
    article   = var.article_slug
    ephemeral = "true"
  }
}

# 2. CloudWatch Log Group for 4-way OpenTelemetry GenAI spans (7-day auto-expiry, $0.00 idle)
resource "aws_cloudwatch_log_group" "otel_genai_spans" {
  name              = "/medium-poc/${var.article_slug}/${random_id.suffix.hex}/otel-genai"
  retention_in_days = 7
}

# 3. S3 Claim-Check Bucket for externalizing >64 KiB LLM transcripts out of Temporal/Restate histories
resource "aws_s3_bucket" "claim_check_payloads" {
  bucket        = "${local.name_prefix}-claims"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "claim_check_payloads" {
  bucket                  = aws_s3_bucket.claim_check_payloads.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "claim_check_ttl" {
  bucket = aws_s3_bucket.claim_check_payloads.id

  rule {
    id     = "expire-ephemeral-claim-checks-24h"
    status = "Enabled"

    filter {}

    expiration {
      days = 1
    }
  }
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "bedrock_inference_profile_arn" {
  description = "Tagged AWS Bedrock Application Inference Profile ARN for cost attribution"
  value       = aws_bedrock_inference_profile.agent_cost_attribution.arn
}

output "otel_log_group_name" {
  description = "CloudWatch Log Group receiving 4-way OTel GenAI spans"
  value       = aws_cloudwatch_log_group.otel_genai_spans.name
}

output "claim_check_bucket_name" {
  description = "S3 claim-check bucket externalizing >64 KiB contexts"
  value       = aws_s3_bucket.claim_check_payloads.bucket
}
