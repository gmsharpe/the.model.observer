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
  default     = "instacart-expedia-ai-oncall-log-triage-audit"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

resource "aws_cloudwatch_log_group" "alert_storm" {
  name              = "/oncall/${local.name_prefix}-storm"
  retention_in_days = 7
}

resource "aws_s3_bucket" "triage_archive" {
  bucket        = "${local.name_prefix}-triage"
  force_destroy = true
}

resource "aws_ecr_repository" "drain3_worker" {
  name         = "${local.name_prefix}-drain3"
  force_delete = true
}

resource "aws_s3_bucket_public_access_block" "triage_archive" {
  bucket                  = aws_s3_bucket.triage_archive.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" { value = local.name_prefix }
output "log_group_name" { value = aws_cloudwatch_log_group.alert_storm.name }
output "triage_bucket" { value = aws_s3_bucket.triage_archive.bucket }
