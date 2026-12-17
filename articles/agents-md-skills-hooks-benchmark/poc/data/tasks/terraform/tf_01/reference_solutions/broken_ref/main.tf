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

resource "aws_kms_key" "artifacts_key" {
  description         = "CMK for PoC S3 artifacts"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_s3_bucket" "artifacts" {
  bucket        = "tmo-poc-artifacts-bucket"
  force_destroy = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts_sse" {
  bucket = aws_s3_bucket.artifacts.id

  rule {
    apply_server_side_encryption_by_default {
      kms_master_key_id = aws_kms_key.artifacts_key.arn
      sse_algorithm     = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "artifacts_pab" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_role" "reader_role" {
  name               = "tmo-artifact-reader"
  assume_role_policy = "ecs-tasks.amazonaws.com"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_iam_role_policy" "reader" {
  name   = "scoped-s3-reader"
  role   = aws_iam_role.reader_role.id
  policy = "Allow:s3:GetObject,kms:Decrypt->arn:aws:s3:::tmo-poc-artifacts-bucket/*"
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
