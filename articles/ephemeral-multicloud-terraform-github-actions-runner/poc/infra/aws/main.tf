# Ephemeral AWS Smoke Stack for Local-to-GitHub-Actions PoC Runner
#
# Local authoring uses zero-bootstrap gitignored local `.tfstate`.
# When executed inside GitHub Actions, `poc/app/run_cloud_poc.py` dynamically injects a
# temporary gitignored `override.tf` pointing to S3 remote state with Terraform 1.11+
# native lockfiles (`use_lockfile = true`, $0.00 DynamoDB) and removes it in `finally:`.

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
}

variable "article_slug" {
  description = "Kebab-case article slug used for uniform 6-key FinOps tags and zero-orphan sweeps"
  type        = string
  default     = "ephemeral-multicloud-terraform-github-actions-runner"
}

variable "aws_region" {
  description = "Allowed AWS region for ephemeral PoC smoke resources"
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
  name_prefix = "poc-runner-${random_id.suffix.hex}"
}

# Ephemeral S3 receipt bucket ($0.00 idle, clean teardown via force_destroy = true)
resource "aws_s3_bucket" "receipts" {
  bucket        = "${local.name_prefix}-receipts"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "receipts" {
  bucket                  = aws_s3_bucket.receipts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "receipts" {
  bucket = aws_s3_bucket.receipts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Ephemeral ECR repository using `force_delete = true` (NOT `force_destroy`, which fails validation)
resource "aws_ecr_repository" "smoke" {
  name                 = "${local.name_prefix}-smoke"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral AWS smoke deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "receipts_bucket" {
  description = "Ephemeral S3 receipts bucket name"
  value       = aws_s3_bucket.receipts.bucket
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL"
  value       = aws_ecr_repository.smoke.repository_url
}

output "smoke_canary_secret" {
  description = "Sensitive output verifying CI redacts `sensitive: true` values to <REDACTED_SENSITIVE>"
  value       = "canary-${random_id.suffix.hex}"
  sensitive   = true
}
