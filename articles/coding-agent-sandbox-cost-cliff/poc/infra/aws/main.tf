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
  default     = "coding-agent-sandbox-idle-wait-costs"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "orchestrator_ingress_cidr" {
  description = "Trusted Orchestrator CIDR allowed to call the HMAC-SHA256 sandbox bridge on TCP 8080 (override with your IP/32; never 0.0.0.0/0)"
  type        = string
  default     = "203.0.113.1/32"
}

variable "sandbox_image_tag" {
  description = "Container tag inside the ephemeral ECR repository"
  type        = string
  default     = "latest"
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

# 1. Ephemeral ECR repository (`force_delete = true` is ECR's equivalent of S3 `force_destroy = true` for 1-command teardown)
resource "aws_ecr_repository" "sandbox" {
  name                 = "${local.name_prefix}-sandbox"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

# 2. Minimal 1-day retention CloudWatch Log Group (eliminates lingering log storage fees)
resource "aws_cloudwatch_log_group" "sandbox" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 1
}

# 3. Execution-only IAM Role (pulls ECR image & writes logs; NO task_role_arn = zero AWS credentials inside untrusted sandbox!)
data "aws_iam_policy_document" "ecs_assume_role" {
  statement {
    effect  = "Allow"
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
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
}

resource "aws_iam_role_policy_attachment" "ecs_execution_policy" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# 4. ECS Fargate Cluster ($0/hr idle control plane when 0 tasks run)
resource "aws_ecs_cluster" "sandbox" {
  name = "${local.name_prefix}-cluster"
}

resource "aws_ecs_cluster_capacity_providers" "sandbox" {
  cluster_name       = aws_ecs_cluster.sandbox.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
}

# 5. Public-Subnet Zero-NAT Networking (avoids the $32.85/mo Managed NAT Gateway billing trap!)
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default_public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_security_group" "sandbox" {
  name        = "${local.name_prefix}-sg"
  description = "HMAC-authenticated ingress on 8080; egress restricted to HTTPS 443 (Zero NAT Gateways)"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HMAC-SHA256 authenticated Orchestrator -> Sandbox bridge"
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = [var.orchestrator_ingress_cidr]
  }

  egress {
    description = "Scoped HTTPS egress for ECR layer pull only"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# 6. Hardened Non-Root Fargate Task Definition (1 vCPU / 2 GB RAM, uid=10001:gid=10001, cap-drop ALL)
resource "aws_ecs_task_definition" "sandbox" {
  family                   = "${local.name_prefix}-task"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.ecs_execution.arn

  container_definitions = jsonencode([
    {
      name      = "untrusted-sandbox"
      image     = "${aws_ecr_repository.sandbox.repository_url}:${var.sandbox_image_tag}"
      essential = true
      user      = "10001:10001"
      portMappings = [
        {
          containerPort = 8080
          hostPort      = 8080
          protocol      = "tcp"
        }
      ]
      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }
      environment = [
        {
          name  = "SANDBOX_ZONE"
          value = "untrusted"
        }
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.sandbox.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "sandbox"
        }
      }
    }
  ])
}

output "name_prefix" {
  description = "Unique resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL (force_destroy = true)"
  value       = aws_ecr_repository.sandbox.repository_url
}

output "ecs_cluster_arn" {
  description = "ECS Fargate cluster ARN"
  value       = aws_ecs_cluster.sandbox.arn
}

output "ecs_task_definition_arn" {
  description = "Hardened non-root Fargate task definition ARN (1024 CPU / 2048 MB)"
  value       = aws_ecs_task_definition.sandbox.arn
}

output "run_task_network_config" {
  description = "awsvpcConfiguration for ecs:RunTask with assign_public_ip=ENABLED and ZERO NAT Gateways"
  value = {
    subnets          = data.aws_subnets.default_public.ids
    security_groups  = [aws_security_group.sandbox.id]
    assign_public_ip = "ENABLED"
    nat_gateways     = 0
  }
}
