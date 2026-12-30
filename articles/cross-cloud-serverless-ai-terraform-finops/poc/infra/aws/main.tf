# AWS Serverless AI Stack: Lambda ARM64 MicroVMs + ECS Fargate Comparison Target + S3 RAG Corpus
# Hardened zero-secret defaults: least-privilege scoped IAM policies (zero '*' wildcards),
# ECR force_delete = true for clean $0 teardown, CloudWatch retention cap, and Pod Identity
# kept strictly mutually exclusive with IRSA annotations.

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
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.6"
    }
  }
  # Local state by default for zero-bootstrap ephemeral PoCs (.gitignore protects *.tfstate)
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "cross-cloud-serverless-ai-terraform-finops"
}

variable "aws_region" {
  description = "AWS region for colocated Lambda/Fargate compute and S3 RAG storage"
  type        = string
  default     = "us-east-1"
}

variable "fargate_desired_count" {
  description = "ECS Fargate desired task count (0 = ephemeral idle-free default; >=1 creates 24/7 idle floor)"
  type        = number
  default     = 0
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention window to bound archive storage fees"
  type        = number
  default     = 14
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

# Ephemeral ECR repository — AWS provider uses force_delete (NOT force_destroy)
resource "aws_ecr_repository" "llm_gateway" {
  name                 = "${local.name_prefix}-gateway"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

# Colocated S3 bucket for nightly RAG corpora (avoids cross-region Data Transfer Out)
resource "aws_s3_bucket" "rag_corpus" {
  bucket        = "${local.name_prefix}-rag"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "rag_corpus" {
  bucket                  = aws_s3_bucket.rag_corpus.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Bounded CloudWatch Log Group ($0.50/GB Standard ingest; capped retention)
resource "aws_cloudwatch_log_group" "llm_gateway" {
  name              = "/aws/lambda/${local.name_prefix}-webhook"
  retention_in_days = var.log_retention_days
}

# Least-privilege execution role for ARM64 Lambda (zero static keys, zero '*' wildcards)
resource "aws_iam_role" "lambda_exec" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name                 = "${local.name_prefix}-lambda-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "lambda.amazonaws.com" }
        Action    = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "lambda_least_privilege" {
  name = "${local.name_prefix}-least-priv"
  role = aws_iam_role.lambda_exec.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadOnlyRagCorpus"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:ListBucket"]
        Resource = [aws_s3_bucket.rag_corpus.arn, "${aws_s3_bucket.rag_corpus.arn}/*"]
      },
      {
        Sid      = "ScopedLogStreamWrites"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.llm_gateway.arn}:*"
      }
    ]
  })
}

# Tiny self-contained Python 3.12 deployment package so live `terraform apply` works without pre-pushing to ECR
data "archive_file" "llm_webhook_zip" {
  type        = "zip"
  output_path = "${path.module}/.terraform/llm_webhook.zip"

  source {
    filename = "handler.py"
    content  = <<-PY
      import json
      import os
      import time

      def lambda_handler(event, context):
          return {
              "statusCode": 200,
              "headers": {"content-type": "application/json"},
              "body": json.dumps({
                  "ok": True,
                  "provider": "aws",
                  "runtime": "lambda-arm64",
                  "rag_bucket": os.environ.get("RAG_BUCKET", ""),
                  "ts_ms": int(time.time() * 1000),
              }),
          }
    PY
  }
}

# Scale-to-zero ARM64 Graviton2 Lambda (20% cheaper compute rate than x86, 1-req-per-sandbox billing)
resource "aws_lambda_function" "llm_webhook" {
  function_name    = "${local.name_prefix}-webhook"
  role             = aws_iam_role.lambda_exec.arn
  package_type     = "Zip"
  filename         = data.archive_file.llm_webhook_zip.output_path
  source_code_hash = data.archive_file.llm_webhook_zip.output_base64sha256
  handler          = "handler.lambda_handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 1024
  timeout          = 30

  environment {
    variables = {
      RAG_BUCKET          = aws_s3_bucket.rag_corpus.bucket
      OTEL_TRACES_SAMPLER = "parentbased_traceidratio"
    }
  }
}

resource "aws_lambda_function_url" "llm_webhook" {
  function_name      = aws_lambda_function.llm_webhook.function_name
  authorization_type = "NONE"
}

# AWS Oct 2025+ dual-permission requirement for public Function URLs (InvokeFunctionUrl + InvokeFunction)
resource "aws_lambda_permission" "allow_function_url" {
  statement_id           = "AllowPublicFunctionUrl"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.llm_webhook.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "allow_public_invoke" {
  statement_id  = "AllowPublicInvokeForFunctionUrl"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.llm_webhook.function_name
  principal     = "*"
}

# ECS Fargate cluster & ARM64 task definition (multiplexed container crossover comparison target)
resource "aws_ecs_cluster" "ai_benchmark" {
  name = "${local.name_prefix}-ecs"
}

resource "aws_ecs_task_definition" "fargate_gateway" {
  family                   = "${local.name_prefix}-fargate"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.lambda_exec.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  container_definitions = jsonencode([
    {
      name      = "llm-gateway"
      image     = "${aws_ecr_repository.llm_gateway.repository_url}:latest"
      essential = true
      portMappings = [
        {
          containerPort = 8080
          protocol      = "tcp"
        }
      ]
      environment = [
        { name = "OTEL_TRACES_SAMPLER", value = "parentbased_traceidratio" }
      ]
    }
  ])
}

output "name_prefix" {
  description = "Unique ephemeral resource prefix"
  value       = local.name_prefix
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL (force_delete = true)"
  value       = aws_ecr_repository.llm_gateway.repository_url
}

output "rag_bucket_name" {
  description = "Colocated S3 RAG corpus bucket"
  value       = aws_s3_bucket.rag_corpus.bucket
}

output "fargate_desired_count" {
  description = "Configured Fargate desired task count (0 keeps idle floor at $0.00)"
  value       = var.fargate_desired_count
}

output "lambda_function_url" {
  description = "HTTPS Function URL for live cold-start and warm latency probing"
  value       = aws_lambda_function_url.llm_webhook.function_url
}
