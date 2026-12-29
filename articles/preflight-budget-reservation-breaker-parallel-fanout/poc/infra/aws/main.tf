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
  default     = "preflight-budget-reservation-breaker-parallel-fanout"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_valkey_serverless" {
  description = "Opt-in toggle for ephemeral AWS ElastiCache Serverless Valkey ($0.125/GB-hr; destroy right after smoke)"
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
  cidr_block           = "10.72.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_subnet" "sub_a" {
  vpc_id     = aws_vpc.poc.id
  cidr_block = "10.72.1.0/24"
}

resource "aws_security_group" "valkey" {
  name   = "${local.name_prefix}-valkey-sg"
  vpc_id = aws_vpc.poc.id

  ingress {
    from_port   = 6379
    to_port     = 6379
    protocol    = "tcp"
    cidr_blocks = ["10.72.0.0/16"]
  }
}

resource "aws_elasticache_serverless_cache" "lua_breaker" {
  count              = var.enable_valkey_serverless ? 1 : 0
  engine             = "valkey"
  name               = "${local.name_prefix}-lua"
  subnet_ids         = [aws_subnet.sub_a.id]
  security_group_ids = [aws_security_group.valkey.id]

  cache_usage_limits {
    data_storage {
      maximum = 1
      unit    = "GB"
    }
    ecpu_per_second {
      maximum = 1000
    }
  }
}

resource "aws_cloudwatch_log_group" "fanout" {
  name              = "/aws/lambda/${local.name_prefix}-fanout"
  retention_in_days = 7
}

output "name_prefix" { value = local.name_prefix }
output "valkey_endpoint" { value = var.enable_valkey_serverless ? aws_elasticache_serverless_cache.lua_breaker[0].endpoint[0].address : "disabled" }
