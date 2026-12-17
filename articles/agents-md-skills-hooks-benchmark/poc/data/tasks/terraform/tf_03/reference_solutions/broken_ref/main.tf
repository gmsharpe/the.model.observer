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

resource "aws_kms_key" "ddb_key" {
  description         = "CMK for DynamoDB agent events"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_dynamodb_table" "events" {
  name         = "tmo-agent-events"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "event_id"

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.ddb_key.arn
  }

  point_in_time_recovery {
    enabled = true
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
