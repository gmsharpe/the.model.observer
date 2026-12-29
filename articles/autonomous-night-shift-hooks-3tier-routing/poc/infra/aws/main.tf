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
  default     = "autonomous-night-shift-hooks-3tier-routing"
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

resource "aws_ecr_repository" "night_shift" {
  name         = "${local.name_prefix}-worker"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "night_shift" {
  name              = "/ecs/${local.name_prefix}-shift"
  retention_in_days = 7
}

resource "aws_ecs_cluster" "night_shift" {
  name = "${local.name_prefix}-cluster"
}

resource "aws_s3_bucket" "shift_handoffs" {
  bucket        = "${local.name_prefix}-handoffs"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "shift_handoffs" {
  bucket                  = aws_s3_bucket.shift_handoffs.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" { value = local.name_prefix }
output "ecs_cluster_name" { value = aws_ecs_cluster.night_shift.name }
output "handoffs_bucket" { value = aws_s3_bucket.shift_handoffs.bucket }
