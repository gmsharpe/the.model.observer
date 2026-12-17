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

resource "aws_rds_cluster" "aurora" {
  cluster_identifier = "tmo-poc-aurora"
  engine             = "aurora-postgresql"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
