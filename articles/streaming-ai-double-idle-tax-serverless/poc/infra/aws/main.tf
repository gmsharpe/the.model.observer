# Ephemeral AWS PoC Infrastructure: Aurora PostgreSQL 17 Serverless v2 (0-ACU Auto-Pause)
# + Aurora DSQL Single-Region Smoke Cluster.
#
# Guardrails:
# - Local gitignored `.tfstate` (zero remote-state bootstrap friction)
# - Mandatory ephemeral tags (`project = "medium-poc"`, `article = "streaming-ai-double-idle-tax-serverless"`, `ephemeral = "true"`)
# - Scale-to-zero `min_capacity = 0` (`seconds_until_auto_pause = 300`) and `skip_final_snapshot = true`
# - Zero Managed NAT Gateways ($0 idle VPC floor)
# - Single-region Aurora DSQL (`us-east-2`, free 100k DPUs/mo, zero MultiRegionWriteDPU peering)

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.95"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "streaming-ai-double-idle-tax-serverless"
}

variable "aws_region" {
  description = "AWS region supporting Aurora PG 17 Branching Preview & Aurora DSQL (us-east-2)"
  type        = string
  default     = "us-east-2"
}

variable "enable_aurora_pg17_cluster" {
  description = "Opt-in toggle for ephemeral Aurora PG 17 Serverless v2 0-ACU cluster (<$1 smoke)"
  type        = bool
  default     = true
}

variable "enable_aurora_dsql_cluster" {
  description = "Opt-in toggle for single-region Aurora DSQL cluster (100k free DPUs/mo)"
  type        = bool
  default     = true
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

resource "random_password" "aurora_master" {
  length  = 24
  special = false
}

locals {
  name_prefix = "poc-dit-${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Aurora PostgreSQL 17 Serverless v2 cluster configured with 0-ACU auto-pause (300 s)
# to benchmark the ~15 s cold-resume cliff and PG 17 CoW Database Branching (1h TTL via AWS CLI).
resource "aws_rds_cluster" "aurora_pg17" {
  count = var.enable_aurora_pg17_cluster ? 1 : 0

  cluster_identifier              = "${local.name_prefix}-pg17"
  engine                          = "aurora-postgresql"
  engine_mode                     = "provisioned"
  engine_version                  = "17.4"
  database_name                   = "agentbench"
  master_username                 = "pocadmin"
  master_password                 = random_password.aurora_master.result
  storage_encrypted               = true
  skip_final_snapshot             = true
  deletion_protection             = false
  backup_retention_period         = 1
  enabled_cloudwatch_logs_exports = ["postgresql"]

  serverlessv2_scaling_configuration {
    min_capacity             = 0.0
    max_capacity             = 2.0
    seconds_until_auto_pause = 300
  }

  tags = local.common_tags
}

resource "aws_rds_cluster_instance" "aurora_pg17_writer" {
  count = var.enable_aurora_pg17_cluster ? 1 : 0

  identifier          = "${local.name_prefix}-pg17-writer"
  cluster_identifier  = aws_rds_cluster.aurora_pg17[0].id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora_pg17[0].engine
  engine_version      = aws_rds_cluster.aurora_pg17[0].engine_version
  publicly_accessible = false

  tags = local.common_tags
}

# Single-region Amazon Aurora DSQL cluster ($0 idle compute, 100k free DPUs/mo;
# intentionally omits multi_region_properties to avoid 2x MultiRegionWriteDPU charges).
resource "aws_dsql_cluster" "agent_occ" {
  count = var.enable_aurora_dsql_cluster ? 1 : 0

  deletion_protection_enabled = false

  tags = merge(local.common_tags, {
    Name = "${local.name_prefix}-dsql"
  })
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "aurora_pg17_endpoint" {
  description = "Aurora PostgreSQL 17 Serverless v2 writer endpoint (empty if disabled)"
  value       = var.enable_aurora_pg17_cluster ? aws_rds_cluster.aurora_pg17[0].endpoint : ""
}

output "aurora_dsql_cluster_identifier" {
  description = "Single-region Aurora DSQL cluster identifier (empty if disabled)"
  value       = var.enable_aurora_dsql_cluster ? aws_dsql_cluster.agent_occ[0].identifier : ""
}
