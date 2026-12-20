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
  default     = "capital-one-cell-architecture-otel-audit"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC tagging baseline"
  type        = string
  default     = "us-east-1"
}

variable "cell_count" {
  description = "Simulated regional multi-AZ cell count (1, 4, or 16)"
  type        = number
  default     = 4

  # Guardrail: restrict deployments to audited 1, 4, or 16 cell footprints
  validation {
    condition     = contains([1, 4, 16], var.cell_count)
    error_message = "cell_count must be 1, 4, or 16."
  }
}

variable "otel_topology" {
  description = "Simulated OpenTelemetry topology (edge_head_sampled_ottl, per_cell_local_tail, centralized_2tier_gateway)"
  type        = string
  default     = "centralized_2tier_gateway"

  # Guardrail: keep telemetry topology aligned with Cost Explorer attribution tags
  validation {
    condition     = contains(["edge_head_sampled_ottl", "per_cell_local_tail", "centralized_2tier_gateway"], var.otel_topology)
    error_message = "otel_topology must be one of edge_head_sampled_ottl, per_cell_local_tail, or centralized_2tier_gateway."
  }
}

provider "aws" {
  region = var.aws_region

  # Auto-stamp every AWS resource so Cost Explorer slices NAT/EKS/AZ spend per cell
  default_tags {
    tags = {
      Project      = "medium-poc"
      Article      = var.article_slug
      Ephemeral    = "true"
      ManagedBy    = "terraform"
      CellCount    = tostring(var.cell_count)
      OtelTopology = var.otel_topology
    }
  }
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
  cell_ids    = [for idx in range(var.cell_count) : format("%s-cell-%02d", local.name_prefix, idx + 1)]
  # $0.00 offline tagging & FinOps attribution baseline (no billable AWS resources provisioned)
  mandatory_tags = {
    Project      = "medium-poc"
    Article      = var.article_slug
    Ephemeral    = "true"
    ManagedBy    = "terraform"
    CellCount    = tostring(var.cell_count)
    OtelTopology = var.otel_topology
  }
}

output "name_prefix" {
  description = "Unique resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "cell_ids" {
  description = "Deterministic cell identifiers for cost-allocation tagging"
  value       = local.cell_ids
}

output "mandatory_tags" {
  description = "Ephemeral $0 tagging schema enforced across all cells and OTel collectors"
  value       = local.mandatory_tags
}
