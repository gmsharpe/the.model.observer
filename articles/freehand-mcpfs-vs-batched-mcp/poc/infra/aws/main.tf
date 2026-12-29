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
  default     = "freehand-mcpfs-vs-batched-mcp"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "container_image" {
  description = "Container image URI for the hardened FreeHand + mcpfs sandbox"
  type        = string
  default     = "public.ecr.aws/docker/library/python:3.12-slim"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(20, length(var.article_slug)))}-${random_id.suffix.hex}"
}

# ------------------------------------------------------------------------------
# Zero-NAT Public Subnet Networking (Avoids ~$32.85/mo idle Managed NAT Gateway)
# ------------------------------------------------------------------------------
resource "aws_vpc" "sandbox" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name = "${local.name_prefix}-vpc"
  }
}

resource "aws_internet_gateway" "sandbox" {
  vpc_id = aws_vpc.sandbox.id

  tags = {
    Name = "${local.name_prefix}-igw"
  }
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.sandbox.id
  cidr_block              = "10.42.1.0/24"
  map_public_ip_on_launch = true

  tags = {
    Name = "${local.name_prefix}-public-a"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.sandbox.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.sandbox.id
  }

  tags = {
    Name = "${local.name_prefix}-public-rt"
  }
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

# Zero ingress; scoped TCP :443 egress only (LLM API + out-of-band MCP credential broker)
resource "aws_security_group" "sandbox_egress" {
  name        = "${local.name_prefix}-sg"
  description = "Hardened FreeHand + mcpfs sandbox SG: zero ingress, HTTPS 443 egress only"
  vpc_id      = aws_vpc.sandbox.id

  egress {
    description = "Scoped HTTPS egress to out-of-band MCP broker and LLM API"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ------------------------------------------------------------------------------
# Ephemeral ECR Repository (force_delete = true required for clean $0 teardown)
# ------------------------------------------------------------------------------
resource "aws_ecr_repository" "sandbox" {
  name                 = "${local.name_prefix}-sandbox"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_cloudwatch_log_group" "sandbox" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 7
}

# ------------------------------------------------------------------------------
# Minimal IAM Roles (Zero static API keys or wildcard permissions in sandbox)
# ------------------------------------------------------------------------------
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ecs_execution" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name               = "${local.name_prefix}-exec-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "ecs_execution_managed" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "sandbox_task" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name               = "${local.name_prefix}-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

# ------------------------------------------------------------------------------
# Ephemeral ECS Fargate Cluster & Hardened Task Definition (No 24/7 Service!)
# ------------------------------------------------------------------------------
resource "aws_ecs_cluster" "sandbox" {
  name = "${local.name_prefix}-cluster"
}

resource "aws_ecs_task_definition" "freehand_mcpfs" {
  family                   = "${local.name_prefix}-freehand-mcpfs"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.sandbox_task.arn

  volume {
    name = "ephemeral_workspace"
  }

  container_definitions = jsonencode([
    {
      name                   = "freehand-mcpfs-sandbox"
      image                  = var.container_image
      essential              = true
      readonlyRootFilesystem = true
      user                   = "1000:1000"
      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }
      mountPoints = [
        {
          sourceVolume  = "ephemeral_workspace"
          containerPath = "/workspace"
          readOnly      = false
        }
      ]
      environment = [
        {
          name  = "MCP_POLICY_GATEWAY"
          value = "strict_deny_destructive"
        },
        {
          name  = "SANDBOX_EGRESS_POLICY"
          value = "deny_all_except_broker"
        }
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.sandbox.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "freehand"
        }
      }
    }
  ])
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral AWS PoC"
  value       = local.name_prefix
}

output "ecs_cluster_name" {
  description = "Ephemeral Fargate cluster for on-demand RunTask execution ($0 idle)"
  value       = aws_ecs_cluster.sandbox.name
}

output "ecs_task_definition_arn" {
  description = "Hardened FreeHand + mcpfs Fargate task definition ARN"
  value       = aws_ecs_task_definition.freehand_mcpfs.arn
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL (force_delete = true)"
  value       = aws_ecr_repository.sandbox.repository_url
}

output "public_subnet_id" {
  description = "Zero-NAT public subnet ID for ephemeral Fargate RunTask"
  value       = aws_subnet.public_a.id
}

output "security_group_id" {
  description = "Zero-ingress HTTPS-only egress Security Group ID"
  value       = aws_security_group.sandbox_egress.id
}
