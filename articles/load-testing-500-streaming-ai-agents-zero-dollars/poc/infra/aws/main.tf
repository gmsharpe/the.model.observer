# Ephemeral AWS Lambda Response-Streaming + ECR scale-to-zero PoC stack.
# Uses `force_delete = true` on ECR and zero idle NAT Gateways so teardown hits $0.00 cleanly.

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

variable "permissions_boundary_arn" {
  description = "Optional IAM permission boundary ARN (auto-injected by poc-infra.ps1 / run_cloud_poc.py under Stage 0 runner role)"
  type        = string
  default     = ""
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

# Scale-to-zero ECR repository for optional streaming container smoke tests.
# Note: AWS ECR uses `force_delete = true` (not `force_destroy`).
resource "aws_ecr_repository" "gateway" {
  name                 = "${local.name_prefix}-gateway"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = false
  }
}

resource "aws_iam_role" "lambda_exec" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name = "${local.name_prefix}-exec"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

# Minimal inline CloudWatch Logs retention (7 days) to avoid indefinite log storage charges.
resource "aws_cloudwatch_log_group" "gateway_logs" {
  name              = "/aws/lambda/${local.name_prefix}-sse"
  retention_in_days = 7
}

output "name_prefix" {
  description = "Unique resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "ecr_repository_url" {
  description = "Ephemeral ECR URL for optional AWS Lambda / Fargate smoke testing"
  value       = aws_ecr_repository.gateway.repository_url
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}
