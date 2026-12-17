terraform {
  required_version = ">= 1.6.0"
}

provider "cloudflare" {
  api_token = "mock_offline_token_00000000000000000000"
}

resource "cloudflare_d1_database" "db" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-db"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
