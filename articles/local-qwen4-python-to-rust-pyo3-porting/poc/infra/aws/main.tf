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
  default     = "local-qwen4-python-to-rust-pyo3-porting"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "lambda_zip_path" {
  description = "Path to zipped Python + PyO3 0.30.1 aarch64 wheel deployment bundle"
  type        = string
  default     = "lambda_bundle.zip"
}

variable "memory_mb" {
  description = "Lambda memory allocation in MB (1024 MB = 1 GB for clean GB-sec billing math)"
  type        = number
  default     = 1024
}

variable "fast_anything_disable" {
  description = "Set to '1' for instant rollback from Rust/PyO3 hot-path to pure Python"
  type        = string
  default     = "0"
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

resource "aws_iam_role" "lambda_exec" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name = "${local.name_prefix}-lambda-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_basic_logs" {
  role       = aws_iam_role.lambda_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_cloudwatch_log_group" "lambda_logs" {
  name              = "/aws/lambda/${local.name_prefix}-hotpath"
  retention_in_days = 7
}

# Explicit ARM64 (Graviton) architecture: $0.0000133334/GB-sec at 1 ms billing granularity
# Matches `maturin build --release --target aarch64-unknown-linux-gnu --manylinux 2_28`
resource "aws_lambda_function" "hotpath_worker" {
  function_name = "${local.name_prefix}-hotpath"
  role          = aws_iam_role.lambda_exec.arn
  runtime       = "python3.12"
  handler       = "handler.lambda_handler"
  filename      = var.lambda_zip_path

  architectures = ["arm64"]
  memory_size   = var.memory_mb
  timeout       = 15

  environment {
    variables = {
      FAST_ANYTHING_DISABLE = var.fast_anything_disable
      BILLING_GRANULARITY   = "1ms"
    }
  }

  depends_on = [
    aws_iam_role_policy_attachment.lambda_basic_logs,
    aws_cloudwatch_log_group.lambda_logs,
  ]
}

# IAM-authenticated Function URL avoids the $3.50/1M API Gateway HTTP surcharge
resource "aws_lambda_function_url" "hotpath_url" {
  function_name      = aws_lambda_function.hotpath_worker.function_name
  authorization_type = "AWS_IAM"
}

output "name_prefix" {
  description = "Unique resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "lambda_function_name" {
  description = "Ephemeral ARM64 Lambda function name (1 ms billing granularity)"
  value       = aws_lambda_function.hotpath_worker.function_name
}

output "lambda_function_url" {
  description = "IAM-authenticated Lambda Function URL"
  value       = aws_lambda_function_url.hotpath_url.function_url
}
