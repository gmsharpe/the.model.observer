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

resource "aws_vpc" "poc_vpc" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_hostnames = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id       = aws_vpc.poc_vpc.id
  service_name = "com.amazonaws.us-east-1.s3"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_cloudwatch_log_group" "worker_logs" {
  name              = "/ecs/tmo-poc-worker"
  retention_in_days = 7

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_ecs_cluster" "poc_cluster" {
  name = "tmo-poc-cluster"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_ecs_service" "worker" {
  name          = "tmo-batch-worker"
  cluster       = aws_ecs_cluster.poc_cluster.id
  launch_type   = "FARGATE"
  desired_count = 0

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
