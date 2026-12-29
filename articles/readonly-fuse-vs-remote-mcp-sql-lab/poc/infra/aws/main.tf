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
  default     = "readonly-fuse-vs-remote-mcp-sql-lab"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_aurora_pg17" {
  description = "Opt-in toggle for 0-ACU auto-pause Aurora PostgreSQL 17 cluster to test live read-only SQL roles"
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

resource "random_password" "pg_master" {
  length  = 20
  special = false
}

resource "aws_rds_cluster" "mcp_sql_target" {
  count               = var.enable_aurora_pg17 ? 1 : 0
  cluster_identifier  = "${local.name_prefix}-pg17"
  engine              = "aurora-postgresql"
  engine_mode         = "provisioned"
  engine_version      = "17.4"
  database_name       = "mcp_lab"
  master_username     = "pocadmin"
  master_password     = random_password.pg_master.result
  skip_final_snapshot = true
  deletion_protection = false
  serverlessv2_scaling_configuration {
    min_capacity             = 0.0
    max_capacity             = 2.0
    seconds_until_auto_pause = 300
  }
}

resource "aws_cloudwatch_log_group" "mcp_sql_audit" {
  name              = "/mcp/${local.name_prefix}-sql"
  retention_in_days = 7
}

output "name_prefix" { value = local.name_prefix }
output "audit_log_group" { value = aws_cloudwatch_log_group.mcp_sql_audit.name }
output "aurora_enabled" { value = var.enable_aurora_pg17 }
