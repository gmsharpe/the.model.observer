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

resource "aws_iam_role" "lambda_role" {
  name               = "tmo-lambda-exec"
  assume_role_policy = "lambda.amazonaws.com"
}

resource "aws_lambda_function" "grader" {
  function_name                  = "tmo-pr-grader"
  role                           = aws_iam_role.lambda_role.arn
  runtime                        = "python3.12"
  handler                        = "app.handler"
  reserved_concurrent_executions = -1
}
