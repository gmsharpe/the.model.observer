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
  # Local gitignored .tfstate by default for zero-bootstrap ephemeral PoC teardown.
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

# Zero-NAT networking: use default VPC public subnet with strict Security Group
# Avoids AWS Managed NAT Gateway (~$32.85/mo idle floor) during ephemeral benchmarks.
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_security_group" "benchmark_runner" {
  name        = "${local.name_prefix}-sg"
  description = "Zero-NAT strict security group for ephemeral local-LLM and sandbox benchmark runners"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "Operator SSH access"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.allowed_operator_cidr]
  }

  ingress {
    description = "Operator llama-server / Timeout-Cascade Router endpoint"
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = [var.allowed_operator_cidr]
  }

  egress {
    description = "Scoped HTTPS egress for Hugging Face weights, APT, and Anthropic/OpenRouter escalation"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Scoped HTTP egress for OS package mirrors"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecr_repository" "sandbox_runner" {
  count                = var.enable_ecr_sandbox_repo ? 1 : 0
  name                 = "${local.name_prefix}-sandbox"
  image_tag_mutability = "MUTABLE"
  # AWS ECR uses force_delete (NOT force_destroy) so ephemeral destroy cleans up cleanly.
  force_delete = true

  image_scanning_configuration {
    scan_on_push = false
  }
}

resource "aws_instance" "gpu_runner" {
  count                       = var.enable_gpu_runner ? 1 : 0
  ami                         = var.ami_id
  instance_type               = var.gpu_instance_type
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.benchmark_runner.id]
  associate_public_ip_address = true

  dynamic "instance_market_options" {
    for_each = var.use_spot_instances ? [1] : []
    content {
      market_type = "spot"
      spot_options {
        instance_interruption_behavior = "terminate"
        spot_instance_type             = "one-time"
      }
    }
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    iops                  = 6000
    throughput            = 400
    delete_on_termination = true
    encrypted             = true
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tags = {
    Name = "${local.name_prefix}-gpu-${var.gpu_instance_type}"
    Role = "qwen4-inkling-24gb-runner"
  }
}

resource "aws_instance" "cpu_runner" {
  count                       = var.enable_cpu_runner ? 1 : 0
  ami                         = var.ami_id
  instance_type               = var.cpu_instance_type
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.benchmark_runner.id]
  associate_public_ip_address = true

  dynamic "instance_market_options" {
    for_each = var.use_spot_instances ? [1] : []
    content {
      market_type = "spot"
      spot_options {
        instance_interruption_behavior = "terminate"
        spot_instance_type             = "one-time"
      }
    }
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 40
    delete_on_termination = true
    encrypted             = true
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tags = {
    Name = "${local.name_prefix}-cpu-${var.cpu_instance_type}"
    Role = "openset-avx512-runner"
  }
}
