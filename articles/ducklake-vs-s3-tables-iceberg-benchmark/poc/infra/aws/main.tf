# Ephemeral AWS Stack: Aurora PG 17 Serverless v2 (0-ACU Auto-Pause) + S3 Iceberg/Tables Warehouse + Athena-on-DuckDB Guardrails
# Mandatory studio rules:
# - Local gitignored .tfstate (zero remote-state bootstrap friction)
# - Mandatory ephemeral tags: project = "medium-poc", article = "ducklake-vs-s3-tables-iceberg-benchmark", ephemeral = "true"
# - Zero NAT Gateways ($32.85/mo idle trap avoided)
# - Athena workgroup omits `bytes_scanned_cutoff_per_query` (silently ignored by Athena-on-DuckDB Preview)
#   and attaches a CloudWatch DPU/execution-time alarm instead.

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
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "ducklake-vs-s3-tables-iceberg-benchmark"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources (us-east-1 or us-west-2 for Athena-on-DuckDB & Aurora PG 17 Branching)"
  type        = string
  default     = "us-west-2"
}

variable "aurora_master_username" {
  description = "Master username for ephemeral Aurora PostgreSQL 17 cluster"
  type        = string
  default     = "pocadmin"
}

variable "aurora_master_password" {
  description = "Sensitive master password (provide via TF_VAR_aurora_master_password or local gitignored terraform.tfvars)"
  type        = string
  sensitive   = true
}

variable "aurora_max_acu" {
  description = "Upper Aurora Serverless v2 ACU cap (kept low to enforce <$5 ephemeral budget)"
  type        = number
  default     = 2.0
}

variable "athena_alarm_exec_ms_threshold" {
  description = "CloudWatch alarm threshold (ms) for Athena-on-DuckDB runaway query protection"
  type        = number
  default     = 30000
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
  name_prefix = "poc-zeroetl-${random_id.suffix.hex}"
}

# 1. Ephemeral S3 Warehouse Bucket (Iceberg / Athena query results, force_destroy = true for clean $0 teardown)
resource "aws_s3_bucket" "lakehouse_warehouse" {
  bucket        = "${local.name_prefix}-warehouse"
  force_destroy = true
}

resource "aws_s3_bucket_lifecycle_configuration" "warehouse_expire" {
  bucket = aws_s3_bucket.lakehouse_warehouse.id

  rule {
    id     = "ephemeral-7d-expire"
    status = "Enabled"

    filter {}

    expiration {
      days = 7
    }
  }
}

# 2. Ephemeral Amazon S3 Tables Bucket (Managed Apache Iceberg REST + ~2.9h Automated Compaction)
resource "aws_s3tables_table_bucket" "agent_tables" {
  name = "${local.name_prefix}-s3tables"
}

# 3. Ephemeral Aurora PostgreSQL 17 Serverless v2 Cluster (0-ACU auto-pause after 300s)
# Note: Create ephemeral CoW branches via `aws rds create-db-cluster-branch` with 1h TTL;
# never confuse Aurora PG 17 Branching (~15s 0-ACU resume, 1-level depth) with Aurora DSQL.
resource "aws_rds_cluster" "aurora_pg17" {
  cluster_identifier      = "${local.name_prefix}-aurora-pg17"
  engine                  = "aurora-postgresql"
  engine_mode             = "provisioned"
  engine_version          = "17.4"
  database_name           = "agent_ops"
  master_username         = var.aurora_master_username
  master_password         = var.aurora_master_password
  skip_final_snapshot     = true
  deletion_protection     = false
  apply_immediately       = true
  enable_http_endpoint    = false
  backup_retention_period = 1

  serverlessv2_scaling_configuration {
    min_capacity             = 0.0
    max_capacity             = var.aurora_max_acu
    seconds_until_auto_pause = 300
  }
}

resource "aws_rds_cluster_instance" "aurora_pg17_writer" {
  identifier          = "${local.name_prefix}-aurora-writer"
  cluster_identifier  = aws_rds_cluster.aurora_pg17.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora_pg17.engine
  engine_version      = aws_rds_cluster.aurora_pg17.engine_version
  publicly_accessible = false
}

# 4. Athena Workgroup Guardrail for Athena-on-DuckDB Preview
# IMPORTANT: `bytes_scanned_cutoff_per_query` is intentionally NOT relied upon because
# Athena-on-DuckDB Preview accepts but silently ignores byte-scan cutoffs.
# Pair `MaxDPU` workgroup settings with a CloudWatch execution-time alarm below.
resource "aws_athena_workgroup" "duckdb_preview_guardrail" {
  name          = "${local.name_prefix}-athena-wg"
  force_destroy = true

  configuration {
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = true

    result_configuration {
      output_location = "s3://${aws_s3_bucket.lakehouse_warehouse.bucket}/athena-results/"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "athena_runaway_query_alarm" {
  alarm_name          = "${local.name_prefix}-athena-exec-guardrail"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "EngineExecutionTime"
  namespace           = "AWS/Athena"
  period              = 300
  statistic           = "Maximum"
  threshold           = var.athena_alarm_exec_ms_threshold
  alarm_description   = "Guards Athena-on-DuckDB Preview workgroup since BytesScannedCutoffPerQuery is silently ignored."

  dimensions = {
    WorkGroup = aws_athena_workgroup.duckdb_preview_guardrail.name
  }
}

resource "aws_s3_bucket_public_access_block" "lakehouse_warehouse" {
  bucket                  = aws_s3_bucket.lakehouse_warehouse.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral PoC deployment"
  value       = local.name_prefix
}

output "warehouse_bucket_name" {
  description = "Ephemeral S3 warehouse & Athena result bucket"
  value       = aws_s3_bucket.lakehouse_warehouse.bucket
}

output "s3_tables_bucket_arn" {
  description = "Ephemeral Amazon S3 Tables managed Iceberg bucket ARN"
  value       = aws_s3tables_table_bucket.agent_tables.arn
}

output "aurora_cluster_endpoint" {
  description = "Aurora PostgreSQL 17 Serverless v2 writer endpoint"
  value       = aws_rds_cluster.aurora_pg17.endpoint
}

output "athena_workgroup_name" {
  description = "Athena workgroup paired with CloudWatch DPU/runtime alarm"
  value       = aws_athena_workgroup.duckdb_preview_guardrail.name
}
