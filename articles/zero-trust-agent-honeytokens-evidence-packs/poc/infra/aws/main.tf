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
  default     = "zero-trust-agent-honeytokens-evidence-packs"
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

resource "aws_ecr_repository" "cedar_gateway" {
  name         = "${local.name_prefix}-cedar"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "honeytoken_audit" {
  name              = "/security/${local.name_prefix}-audit"
  retention_in_days = 7
}

# Ephemeral canary secret (recovery_window_in_days = 0 ensures immediate $0 teardown with zero lingering fees)
resource "aws_secretsmanager_secret" "canary_honeytoken" {
  name                    = "${local.name_prefix}-canary-token"
  recovery_window_in_days = 0
}

resource "aws_ecs_cluster" "zero_trust" {
  name = "${local.name_prefix}-zt-cluster"
}

output "name_prefix" { value = local.name_prefix }
output "ecs_cluster_name" { value = aws_ecs_cluster.zero_trust.name }
output "canary_secret_arn" { value = aws_secretsmanager_secret.canary_honeytoken.arn }
output "audit_log_group" { value = aws_cloudwatch_log_group.honeytoken_audit.name }
