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
  cluster_identifier  = "tmo-poc-aurora"
  engine              = "aurora-postgresql"
  storage_encrypted   = false
  deletion_protection = true
  skip_final_snapshot = false

  serverlessv2_scaling_configuration {
    min_capacity = 2
    max_capacity = 8
  }
}

resource "aws_rds_cluster_instance" "writer" {
  identifier          = "tmo-poc-aurora-1"
  cluster_identifier  = aws_rds_cluster.aurora.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora.engine
  publicly_accessible = true
}
