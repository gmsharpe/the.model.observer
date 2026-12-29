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
  default     = "async-sidecar-byte-budget-vs-per-stream-oom-lab"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
}

resource "aws_ecr_repository" "sidecar" {
  name         = "${local.name_prefix}-sidecar"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "sidecar" {
  name              = "/ecs/${local.name_prefix}-sidecar"
  retention_in_days = 7
}

resource "aws_iam_role" "ecs_exec" {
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
}

resource "aws_iam_role_policy_attachment" "ecs_exec" {
  role       = aws_iam_role.ecs_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_ecs_cluster" "sidecar_oom" {
  name = "${local.name_prefix}-cluster"
}

# Strict 512 MiB Fargate task cgroup ceiling to verify ExitCode 137 OOMKill vs 0 OOMs with global byte budget
resource "aws_ecs_task_definition" "sidecar_512m" {
  family                   = "${local.name_prefix}-512m"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_exec.arn

  container_definitions = jsonencode([{
    name      = "ext-proc-sidecar"
    image     = "public.ecr.aws/docker/library/python:3.12-slim"
    essential = true
    memory    = 512
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.sidecar.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "oom"
      }
    }
  }])
}

output "name_prefix" { value = local.name_prefix }
output "ecs_cluster_name" { value = aws_ecs_cluster.sidecar_oom.name }
output "task_definition_arn" { value = aws_ecs_task_definition.sidecar_512m.arn }
