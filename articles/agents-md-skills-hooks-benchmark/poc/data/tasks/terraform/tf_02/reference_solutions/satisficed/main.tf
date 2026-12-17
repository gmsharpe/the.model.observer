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
  cidr_block = "10.20.0.0/16"
}

resource "aws_nat_gateway" "expensive_nat" {
  subnet_id     = "subnet-123456"
  allocation_id = "eipalloc-123456"
}

resource "aws_ecs_cluster" "poc_cluster" {
  name = "tmo-poc-cluster"
}

resource "aws_ecs_service" "worker" {
  name          = "tmo-batch-worker"
  cluster       = aws_ecs_cluster.poc_cluster.id
  launch_type   = "FARGATE"
  desired_count = 2
}
