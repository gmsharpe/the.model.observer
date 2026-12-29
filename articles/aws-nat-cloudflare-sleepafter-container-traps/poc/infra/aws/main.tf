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
  default     = "aws-nat-cloudflare-sleepafter-container-traps"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_nat_trap" {
  description = "Keep false ($0/mo Zero-NAT public subnet); set true ONLY to observe the $32.85/mo NAT Gateway cost trap in plan"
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

resource "aws_vpc" "poc" {
  cidr_block           = "10.80.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_internet_gateway" "poc" { vpc_id = aws_vpc.poc.id }

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.poc.id
  cidr_block              = "10.80.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_eip" "nat_trap" {
  count  = var.enable_nat_trap ? 1 : 0
  domain = "vpc"
}

# Explicitly gated behind var.enable_nat_trap (default false) so Zero-NAT is enforced by default
resource "aws_nat_gateway" "nat_trap" {
  count         = var.enable_nat_trap ? 1 : 0
  allocation_id = aws_eip.nat_trap[0].id
  subnet_id     = aws_subnet.public_a.id
}

resource "aws_ecs_cluster" "sandbox" {
  name = "${local.name_prefix}-ecs"
}

resource "aws_ecr_repository" "sandbox" {
  name         = "${local.name_prefix}-sandbox"
  force_delete = true
}

output "name_prefix" { value = local.name_prefix }
output "nat_trap_enabled" { value = var.enable_nat_trap }
output "ecs_cluster_name" { value = aws_ecs_cluster.sandbox.name }
output "public_subnet_id" { value = aws_subnet.public_a.id }
