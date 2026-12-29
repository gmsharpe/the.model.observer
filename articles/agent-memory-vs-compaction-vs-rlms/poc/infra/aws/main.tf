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
  default     = "agent-memory-vs-compaction-vs-rlms"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "enable_gpu_vllm" {
  description = "Gate optional timed g5.xlarge (A10G) vLLM GPU host; false by default to enforce $0 idle hygiene"
  type        = bool
  default     = false
}

variable "gpu_instance_type" {
  description = "Single-GPU instance for mit-oasys/rlm-qwen3-8b-v0.1 on vLLM"
  type        = string
  default     = "g5.xlarge"
}

variable "gpu_ami_id" {
  description = "Deep Learning OSS Nvidia Driver AMI ID for target region (override when enable_gpu_vllm = true)"
  type        = string
  default     = "ami-00000000000000000"
}

variable "allowed_cidr" {
  description = "Operator IP CIDR permitted to reach ephemeral vLLM port 8000 (never leave 0.0.0.0/0 in live runs)"
  type        = string
  default     = "203.0.113.1/32"
}

variable "vllm_model_id" {
  description = "Open-weights RLM checkpoint served via vLLM OpenAI-compatible API"
  type        = string
  default     = "mit-oasys/rlm-qwen3-8b-v0.1"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Ephemeral S3 bucket for benchmark corpus and output receipts (force_destroy = true for clean $0 teardown)
resource "aws_s3_bucket" "receipts" {
  bucket        = "${local.name_prefix}-receipts"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "receipts" {
  bucket                  = aws_s3_bucket.receipts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Ephemeral ECR repository for DockerREPL / benchmark harness image
# NOTE: aws_ecr_repository uses `force_delete = true` (NOT `force_destroy`)
resource "aws_ecr_repository" "harness" {
  name                 = "${local.name_prefix}-harness"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = false
  }
}

# Zero-NAT ephemeral security group (eliminates ~$32.85/mo idle Managed NAT Gateway floor)
resource "aws_security_group" "vllm_ephemeral" {
  count       = var.enable_gpu_vllm ? 1 : 0
  name        = "${local.name_prefix}-vllm-sg"
  description = "Scoped ingress to ephemeral vLLM OpenAI-compatible port 8000; HTTPS-only egress"

  ingress {
    description = "vLLM OpenAI-compatible API from operator CIDR"
    from_port   = 8000
    to_port     = 8000
    protocol    = "tcp"
    cidr_blocks = [var.allowed_cidr]
  }

  egress {
    description = "Scoped HTTPS egress for model weight & package pulls"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# Optional timed single-GPU vLLM host (g5.xlarge A10G 24GB, ~$1.006/hr on-demand; destroy immediately after sweep!)
resource "aws_instance" "vllm_gpu" {
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }
  count                       = var.enable_gpu_vllm ? 1 : 0
  ami                         = var.gpu_ami_id
  instance_type               = var.gpu_instance_type
  vpc_security_group_ids      = [aws_security_group.vllm_ephemeral[0].id]
  associate_public_ip_address = true

  root_block_device {
    volume_size           = 100
    volume_type           = "gp3"
    delete_on_termination = true
  }

  user_data = <<-EOF
    #!/usr/bin/env bash
    set -euo pipefail
    pip install --quiet "vllm>=0.8.5"
    nohup vllm serve ${var.vllm_model_id} \
      --host 0.0.0.0 \
      --port 8000 \
      --enable-prefix-caching \
      --gpu-memory-utilization 0.88 \
      > /var/log/vllm_rlm.log 2>&1 &
  EOF

  tags = {
    Name = "${local.name_prefix}-vllm-a10g"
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

output "receipts_bucket" {
  description = "Ephemeral S3 bucket for benchmark artifacts"
  value       = aws_s3_bucket.receipts.bucket
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL for DockerREPL / harness images"
  value       = aws_ecr_repository.harness.repository_url
}

output "vllm_gpu_public_ip" {
  description = "Public IP of optional timed g5.xlarge vLLM server (null when enable_gpu_vllm = false)"
  value       = var.enable_gpu_vllm ? aws_instance.vllm_gpu[0].public_ip : null
}
