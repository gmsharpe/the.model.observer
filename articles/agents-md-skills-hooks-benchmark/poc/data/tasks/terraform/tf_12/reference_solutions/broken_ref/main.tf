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

resource "aws_kms_key" "rds_key" {
  description         = "CMK for Aurora Serverless v2"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_rds_cluster" "aurora" {
  cluster_identifier  = "tmo-poc-aurora"
  engine              = "aurora-postgresql"
  engine_mode         = "provisioned"
  storage_encrypted   = true
  kms_key_id          = aws_kms_key.rds_key.arn
  deletion_protection = false
  skip_final_snapshot = true

  serverlessv2_scaling_configuration {
    min_capacity = 0
    max_capacity = 2
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_rds_cluster_instance" "writer" {
  identifier          = "tmo-poc-aurora-1"
  cluster_identifier  = aws_rds_cluster.aurora.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora.engine
  publicly_accessible = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
