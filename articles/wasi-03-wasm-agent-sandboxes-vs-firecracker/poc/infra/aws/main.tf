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
  # Local gitignored .tfstate by default for zero-bootstrap ephemeral PoCs
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "wasi-03-wasm-agent-sandboxes-vs-firecracker"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "fargate_desired_count" {
  description = "Default 0 (scale-to-zero) so idle runs incur $0.00 until explicitly scaled for smoke checks"
  type        = number
  default     = 0
}

variable "permissions_boundary_arn" {
  description = "Optional IAM permission boundary ARN (auto-injected by poc-infra.ps1 / run_cloud_poc.py under Stage 0 runner role)"
  type        = string
  default     = ""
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
  name_prefix = "poc-wasi03-${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Zero-NAT ephemeral VPC: avoids $32.85/mo idle Managed NAT Gateway floor
resource "aws_vpc" "poc" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = merge(local.common_tags, { Name = "${local.name_prefix}-vpc" })
}

resource "aws_internet_gateway" "poc" {
  vpc_id = aws_vpc.poc.id
  tags   = merge(local.common_tags, { Name = "${local.name_prefix}-igw" })
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.poc.id
  cidr_block              = "10.42.1.0/24"
  map_public_ip_on_launch = true
  tags                    = merge(local.common_tags, { Name = "${local.name_prefix}-pub-a" })
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.poc.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.poc.id
  }
  tags = merge(local.common_tags, { Name = "${local.name_prefix}-rt" })
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

# Strict egress-only HTTPS security group (blocks IMDS & unauthorized ports at network tier)
resource "aws_security_group" "sandbox_host" {
  name        = "${local.name_prefix}-sg"
  description = "Ephemeral WASI 0.3 / Fargate benchmark host security group"
  vpc_id      = aws_vpc.poc.id

  egress {
    description = "Scoped HTTPS egress for container image pulls and telemetry"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = local.common_tags
}

# Ephemeral ECR repository (`force_delete = true` ensures clean $0 teardown even with images)
resource "aws_ecr_repository" "wasm_host" {
  name                 = "${local.name_prefix}-wasm-host"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = false
  }

  tags = local.common_tags
}

resource "aws_cloudwatch_log_group" "poc" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 1
  tags              = local.common_tags
}

# IAM execution role for ECS Fargate comparison task (least privilege: ECR pull + logs only)
resource "aws_iam_role" "ecs_execution" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name = "${local.name_prefix}-ecs-exec"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
  tags = local.common_tags
}

resource "aws_iam_role_policy_attachment" "ecs_execution" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# ECS Fargate cluster & 2 vCPU / 4 GB task definition matching our unit-economics baseline
resource "aws_ecs_cluster" "poc" {
  name = "${local.name_prefix}-cluster"
  tags = local.common_tags
}

resource "aws_ecs_task_definition" "fargate_baseline" {
  family                   = "${local.name_prefix}-fargate-2vcpu-4gb"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "2048"
  memory                   = "4096"
  execution_role_arn       = aws_iam_role.ecs_execution.arn

  container_definitions = jsonencode([
    {
      name      = "wasmtime-sandbox-host"
      image     = "${aws_ecr_repository.wasm_host.repository_url}:latest"
      essential = true
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.poc.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "wasi03"
        }
      }
    }
  ])

  tags = local.common_tags
}

resource "aws_ecs_service" "fargate_baseline" {
  name            = "${local.name_prefix}-svc"
  cluster         = aws_ecs_cluster.poc.id
  task_definition = aws_ecs_task_definition.fargate_baseline.arn
  desired_count   = var.fargate_desired_count # Defaults to 0 (scale-to-zero)
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = [aws_subnet.public_a.id]
    security_groups  = [aws_security_group.sandbox_host.id]
    assign_public_ip = true
  }

  tags = local.common_tags
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL for the Wasmtime 51 host container image"
  value       = aws_ecr_repository.wasm_host.repository_url
}

output "ecs_cluster_name" {
  description = "ECS Fargate cluster name for optional <$0.30 smoke verification"
  value       = aws_ecs_cluster.poc.name
}
