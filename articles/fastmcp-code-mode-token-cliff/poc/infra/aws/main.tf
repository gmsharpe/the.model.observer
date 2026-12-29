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
  default     = "fastmcp-code-mode-prompt-caching-benchmark"
}

variable "aws_region" {
  description = "AWS region for ephemeral PoC resources"
  type        = string
  default     = "us-west-2"
}

variable "lambda_zip_path" {
  description = "Optional local zip path of aws_lambda_handler.py to deploy a live ARM64 Lambda + Function URL"
  type        = string
  default     = ""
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

resource "aws_ecr_repository" "fastmcp_server" {
  name         = "${local.name_prefix}-mcp"
  force_delete = true
}

resource "aws_cloudwatch_log_group" "fastmcp_server" {
  name              = "/aws/lambda/${local.name_prefix}-mcp"
  retention_in_days = 7
}

resource "aws_iam_role" "lambda_exec" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name = "${local.name_prefix}-lambda-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_lambda_function" "fastmcp_live" {
  count            = var.lambda_zip_path != "" ? 1 : 0
  function_name    = "${local.name_prefix}-mcp"
  role             = aws_iam_role.lambda_exec.arn
  runtime          = "python3.12"
  handler          = "aws_lambda_handler.lambda_handler"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = 15
  filename         = var.lambda_zip_path
  source_code_hash = var.lambda_zip_path != "" ? filebase64sha256(var.lambda_zip_path) : null
  depends_on       = [aws_cloudwatch_log_group.fastmcp_server, aws_iam_role_policy_attachment.lambda_logs]
}

resource "aws_lambda_function_url" "fastmcp_live" {
  count              = var.lambda_zip_path != "" ? 1 : 0
  function_name      = aws_lambda_function.fastmcp_live[0].function_name
  authorization_type = "NONE"
}

output "name_prefix" { value = local.name_prefix }
output "ecr_repository_url" { value = aws_ecr_repository.fastmcp_server.repository_url }
output "log_group_name" { value = aws_cloudwatch_log_group.fastmcp_server.name }
output "lambda_function_name" { value = var.lambda_zip_path != "" ? aws_lambda_function.fastmcp_live[0].function_name : "disabled" }
output "function_url" { value = var.lambda_zip_path != "" ? aws_lambda_function_url.fastmcp_live[0].function_url : "disabled" }
