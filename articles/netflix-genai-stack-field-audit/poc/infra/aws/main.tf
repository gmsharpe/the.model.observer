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
  default     = "netflix-genai-stack-field-audit"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "container_image" {
  description = "Container image URI for Triton/Envoy sidecar benchmark container"
  type        = string
  default     = "public.ecr.aws/docker/library/python:3.12-slim"
}

variable "desired_count" {
  description = "ECS Fargate desired tasks (0 = $0.00 idle default; set 1-2 only during active benchmark)"
  type        = number
  default     = 0
}

variable "enable_gpu_vllm" {
  description = "Opt-in toggle for ephemeral g6.xlarge L4 GPU node (~$0.805/hr) to test shared vLLM pooling"
  type        = bool
  default     = false
}

variable "gpu_ami_id" {
  description = "Deep Learning AMI ID when enable_gpu_vllm = true"
  type        = string
  default     = "ami-0c55b159cbfafe1f0"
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

# Zero-NAT multi-AZ public VPC to benchmark co-located sidecar vs remote Triton CPU RPC without $32.85/mo NAT overhead
resource "aws_vpc" "poc" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_internet_gateway" "poc" {
  vpc_id = aws_vpc.poc.id
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.poc.id
  cidr_block              = "10.42.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.poc.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.poc.id
  }
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "serving" {
  name   = "${local.name_prefix}-serving-sg"
  vpc_id = aws_vpc.poc.id

  ingress {
    description = "Internal VPC Triton/Envoy RPC"
    from_port   = 8000
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = ["10.42.0.0/16"]
  }

  egress {
    description = "HTTPS egress for package/model pulls"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecr_repository" "serving" {
  name         = "${local.name_prefix}-serving"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "serving" {
  name              = "/ecs/${local.name_prefix}-serving"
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

resource "aws_ecs_cluster" "serving" {
  name = "${local.name_prefix}-cluster"
}

resource "aws_ecs_task_definition" "triton_cpu_pair" {
  family                   = "${local.name_prefix}-triton-cpu"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.ecs_exec.arn

  container_definitions = jsonencode([
    {
      name         = "triton-rpc-bench"
      image        = var.container_image
      essential    = true
      portMappings = [{ containerPort = 8000, protocol = "tcp" }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.serving.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "triton"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "triton_cpu_pair" {
  name            = "${local.name_prefix}-triton-svc"
  cluster         = aws_ecs_cluster.serving.id
  task_definition = aws_ecs_task_definition.triton_cpu_pair.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = [aws_subnet.public_a.id]
    security_groups  = [aws_security_group.serving.id]
    assign_public_ip = true
  }
}

# Opt-in ephemeral L4 GPU node for shared vLLM pool contrast (off by default = $0.00)
resource "aws_instance" "vllm_gpu_pool" {
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }
  count                       = var.enable_gpu_vllm ? 1 : 0
  ami                         = var.gpu_ami_id
  instance_type               = "g6.xlarge"
  subnet_id                   = aws_subnet.public_a.id
  vpc_security_group_ids      = [aws_security_group.serving.id]
  associate_public_ip_address = true

  root_block_device {
    volume_size           = 100
    volume_type           = "gp3"
    delete_on_termination = true
  }
}

output "name_prefix" { value = local.name_prefix }
output "aws_region" { value = var.aws_region }
output "ecs_cluster_name" { value = aws_ecs_cluster.serving.name }
output "ecr_repository_url" { value = aws_ecr_repository.serving.repository_url }
output "gpu_instance_id" { value = var.enable_gpu_vllm ? aws_instance.vllm_gpu_pool[0].id : "disabled" }
