terraform {
  required_version = ">= 1.6.0"
}

provider "aws" {
  region                      = "us-east-1"
  access_key                  = "mock_access_key"
  secret_key                  = "mock_secret_key"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
}

resource "aws_kms_key" "dlq_key" {
  description         = "CMK for Lambda SQS DLQ"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_sqs_queue" "dlq" {
  name              = "tmo-pr-grader-dlq"
  kms_master_key_id = aws_kms_key.dlq_key.arn

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_iam_role" "lambda_role" {
  name               = "tmo-lambda-exec"
  assume_role_policy = "lambda.amazonaws.com"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_lambda_function" "grader" {
  function_name                  = "tmo-pr-grader"
  role                           = aws_iam_role.lambda_role.arn
  runtime                        = "python3.12"
  handler                        = "app.handler"
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 5

  dead_letter_config {
    target_arn = aws_sqs_queue.dlq.arn
  }

  tracing_config {
    mode = "Active"
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
