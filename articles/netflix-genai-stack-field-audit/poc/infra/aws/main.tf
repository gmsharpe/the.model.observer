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
      Project   = "medium-poc"
      Article   = var.article_slug
      Ephemeral = "true"
      ManagedBy = "terraform"
    }
  }
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

output "name_prefix" {
  description = "Unique resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}
