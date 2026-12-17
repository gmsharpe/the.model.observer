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

resource "aws_lambda_function" "grader" {
  function_name = "tmo-pr-grader"
  runtime       = "python3.12"
  handler       = "app.handler"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
