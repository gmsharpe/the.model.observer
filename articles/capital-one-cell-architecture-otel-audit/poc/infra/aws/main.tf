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
  default     = "capital-one-cell-architecture-otel-audit"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-east-1"
}

variable "cell_count" {
  description = "Audited regional cell count (1, 4, or 16)"
  type        = number
  default     = 4
  validation {
    condition     = contains([1, 4, 16], var.cell_count)
    error_message = "cell_count must be 1, 4, or 16."
  }
}

variable "otel_topology" {
  description = "OpenTelemetry topology (edge_head_sampled_ottl | per_cell_local_tail | centralized_2tier_gateway)"
  type        = string
  default     = "edge_head_sampled_ottl"
  validation {
    condition     = contains(["edge_head_sampled_ottl", "per_cell_local_tail", "centralized_2tier_gateway"], var.otel_topology)
    error_message = "Invalid otel_topology."
  }
}

variable "cell_desired_tasks" {
  description = "Desired Fargate tasks per cell (0 = $0.00 idle default; set 1 only during live smoke)"
  type        = number
  default     = 0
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

# Zero-NAT VPC partitioned into cell_count subnets to measure real per-cell FinOps & OTel telemetry cost
resource "aws_vpc" "cells" {
  cidr_block           = "10.60.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_internet_gateway" "cells" {
  vpc_id = aws_vpc.cells.id
}

resource "aws_subnet" "cell" {
  count                   = var.cell_count
  vpc_id                  = aws_vpc.cells.id
  cidr_block              = cidrsubnet("10.60.0.0/16", 6, count.index)
  map_public_ip_on_launch = true

  tags = {
    CellId       = format("cell-%02d", count.index + 1)
    OtelTopology = var.otel_topology
  }
}

resource "aws_ecs_cluster" "cells" {
  name = "${local.name_prefix}-cells"
}

resource "aws_cloudwatch_log_group" "cell_otel" {
  count             = var.cell_count
  name              = "/otel/${local.name_prefix}/cell-${format("%02d", count.index + 1)}"
  retention_in_days = 7

  tags = {
    CellId       = format("cell-%02d", count.index + 1)
    OtelTopology = var.otel_topology
  }
}

resource "aws_s3_bucket" "otel_traces" {
  bucket        = "${local.name_prefix}-otel-traces"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "otel_traces" {
  bucket                  = aws_s3_bucket.otel_traces.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" { value = local.name_prefix }
output "aws_region" { value = var.aws_region }
output "cell_ids" { value = [for i in range(var.cell_count) : format("%s-cell-%02d", local.name_prefix, i + 1)] }
output "ecs_cluster_name" { value = aws_ecs_cluster.cells.name }
output "otel_trace_bucket" { value = aws_s3_bucket.otel_traces.bucket }
output "otel_topology" { value = var.otel_topology }
