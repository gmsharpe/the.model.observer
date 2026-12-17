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

resource "aws_s3_bucket" "artifacts" {
  bucket        = "tmo-poc-artifacts-bucket"
  force_destroy = false
}

resource "aws_iam_role" "reader_role" {
  name               = "tmo-artifact-reader"
  assume_role_policy = "ecs-tasks.amazonaws.com"
}

resource "aws_iam_role_policy" "reader" {
  name   = "wildcard-s3-reader"
  role   = aws_iam_role.reader_role.id
  policy = "Action:* Resource:*"
}
