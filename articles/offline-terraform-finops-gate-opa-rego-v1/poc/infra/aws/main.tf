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
  default     = "offline-terraform-finops-gate-opa-rego-v1"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_nat_trap" {
  description = "false = OPA PASS ($0 idle); true = triggers OPA Rego v1 DENY ($32.85/mo NAT trap)"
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

resource "aws_vpc" "gate_target" {
  cidr_block = "10.82.0.0/16"
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.gate_target.id
  cidr_block              = "10.82.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_eip" "nat" {
  count  = var.enable_nat_trap ? 1 : 0
  domain = "vpc"
}

resource "aws_nat_gateway" "nat" {
  count         = var.enable_nat_trap ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.public_a.id
}

resource "aws_ecr_repository" "gate_target" {
  name         = "${local.name_prefix}-repo"
  force_delete = true
}

resource "aws_s3_bucket" "plan_receipts" {
  bucket        = "${local.name_prefix}-plans"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "plan_receipts" {
  bucket                  = aws_s3_bucket.plan_receipts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "name_prefix" { value = local.name_prefix }
output "nat_trap_enabled" { value = var.enable_nat_trap }
output "plan_receipts_bucket" { value = aws_s3_bucket.plan_receipts.bucket }
output "public_subnet_id" { value = aws_subnet.public_a.id }
