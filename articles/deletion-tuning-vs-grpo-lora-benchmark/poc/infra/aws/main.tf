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
  description = "Kebab-case Medium article slug for mandatory ephemeral tagging and naming"
  type        = string
  default     = "deletion-tuning-vs-grpo-lora-benchmark"
}

variable "aws_region" {
  description = "AWS region for ephemeral NVIDIA L4 (g6.xlarge) PoC run"
  type        = string
  default     = "us-east-1"
}

variable "instance_type" {
  description = "Single-GPU EC2 SKU (g6.xlarge = 1x NVIDIA L4 24GB Ada CC 8.9, ~$0.805/hr us-east-1)"
  type        = string
  default     = "g6.xlarge"
}

variable "root_volume_gb" {
  description = "Ephemeral gp3 root volume size (deleted automatically on termination)"
  type        = number
  default     = 100
}

variable "allowed_ssh_cidr" {
  description = "Operator workstation /32 CIDR allowed for SSH access (override in local terraform.tfvars)"
  type        = string
  default     = "203.0.113.1/32"
}

variable "ssh_key_name" {
  description = "Optional existing EC2 key pair name for SSH login (null uses SSM Session Manager)"
  type        = string
  default     = null
}

variable "enable_ecr" {
  description = "Optionally create an ephemeral ECR repository for custom pinned Unsloth/vLLM images"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# Zero-NAT networking: reuse default VPC public subnet + strict security group (avoids ~$32.85/mo NAT idle floor)
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04, CUDA 12.x pre-installed)
data "aws_ami" "dlami_ubuntu_gpu" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04)*"]
  }

  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

resource "aws_security_group" "gpu_runner" {
  name        = "${local.name_prefix}-sg"
  description = "Strict SG for ephemeral L4 GPU benchmark runner (scoped SSH + HTTPS egress only)"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "Operator SSH only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.allowed_ssh_cidr]
  }

  egress {
    description = "Scoped HTTPS egress for HuggingFace, PyPI, and frontier API smoke checks"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_s3_bucket" "adapter_artifacts" {
  bucket        = "${local.name_prefix}-adapters"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "adapter_artifacts" {
  bucket                  = aws_s3_bucket.adapter_artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "adapter_artifacts" {
  bucket = aws_s3_bucket.adapter_artifacts.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_ecr_repository" "gpu_runner" {
  count                = var.enable_ecr ? 1 : 0
  name                 = "${local.name_prefix}-runner"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = false
  }
}

resource "aws_instance" "l4_benchmark_node" {
  ami                                  = data.aws_ami.dlami_ubuntu_gpu.id
  instance_type                        = var.instance_type
  subnet_id                            = data.aws_subnets.default.ids[0]
  vpc_security_group_ids               = [aws_security_group.gpu_runner.id]
  associate_public_ip_address          = true
  key_name                             = var.ssh_key_name
  instance_initiated_shutdown_behavior = "terminate"

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    delete_on_termination = true
    encrypted             = true
  }

  tags = {
    Name = "${local.name_prefix}-l4-runner"
  }
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "instance_id" {
  description = "Ephemeral EC2 g6.xlarge instance ID (terminate via poc-infra.ps1 -Action destroy)"
  value       = aws_instance.l4_benchmark_node.id
}

output "instance_type" {
  description = "Provisioned NVIDIA L4 GPU SKU"
  value       = aws_instance.l4_benchmark_node.instance_type
}

output "adapter_bucket_name" {
  description = "Ephemeral S3 bucket for safetensors LoRA & packed Deletion Tuning bitmasks"
  value       = aws_s3_bucket.adapter_artifacts.bucket
}
