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
  default     = "2ms-network-myth-queueing-skew-remote-serving"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_gpu_vllm" {
  description = "Opt-in toggle for ephemeral g6.xlarge L4 GPU pool ($0.805/hr) vs CPU Triton ECS"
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
  cidr_block           = "10.76.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_internet_gateway" "poc" { vpc_id = aws_vpc.poc.id }

resource "aws_subnet" "az_a" {
  vpc_id                  = aws_vpc.poc.id
  cidr_block              = "10.76.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_subnet" "az_b" {
  vpc_id                  = aws_vpc.poc.id
  cidr_block              = "10.76.2.0/24"
  map_public_ip_on_launch = true
}

resource "aws_ecs_cluster" "triton_skew" {
  name = "${local.name_prefix}-triton"
}

resource "aws_ecr_repository" "triton_skew" {
  name         = "${local.name_prefix}-triton"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "triton_skew" {
  name              = "/ecs/${local.name_prefix}-triton"
  retention_in_days = 7
}

output "name_prefix" { value = local.name_prefix }
output "ecs_cluster_name" { value = aws_ecs_cluster.triton_skew.name }
output "ecr_repository_url" { value = aws_ecr_repository.triton_skew.repository_url }
